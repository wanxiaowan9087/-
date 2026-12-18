from __future__ import annotations

import asyncio
import csv
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .contracts import ErrorCode, ToolExecution, ToolOutcome, ToolResult
from .tooling import ToolAdapterError, ToolDefinition, ToolExecutor, ToolRegistry


@dataclass(frozen=True)
class ReportIdentityInput:
    subject_id: str


@dataclass(frozen=True)
class ReportMonthInput:
    month: str


@dataclass(frozen=True)
class ReportContextInput:
    user_id: str
    month: str


@dataclass(frozen=True)
class ExternalDataInput:
    user_id: str
    month: str


def get_user_id(arguments: ReportIdentityInput) -> ToolResult:
    user_id = arguments.subject_id.strip()
    if not user_id:
        raise ValueError("authenticated subject id is required")
    return ToolResult(display_content="report user id resolved", internal_content=user_id)


def get_report_month(arguments: ReportMonthInput) -> ToolResult:
    if not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])", arguments.month):
        raise ValueError("report month must use YYYY-MM")
    return ToolResult(display_content=f"report month resolved: {arguments.month}")


def fill_context_for_report(arguments: ReportContextInput) -> ToolResult:
    if not arguments.user_id.strip() or not re.fullmatch(
        r"20\d{2}-(0[1-9]|1[0-2])", arguments.month
    ):
        raise ValueError("report context requires a valid user and month")
    return ToolResult(
        display_content="report context prepared for external usage lookup",
        internal_content={"user_id": arguments.user_id, "month": arguments.month},
    )


class ExternalUsageData:
    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._rows: dict[tuple[str, str], dict[str, str]] | None = None

    def fetch(self, arguments: ExternalDataInput) -> ToolResult:
        rows = self._load()
        row = rows.get((arguments.user_id, arguments.month))
        if row is None:
            raise LookupError("no usage report data for the requested user and month")
        return ToolResult(
            display_content="external usage record loaded",
            internal_content=row,
            metadata={"user_id": arguments.user_id, "month": arguments.month},
        )

    def available_months(self, user_id: str | None = None) -> tuple[str, ...]:
        return tuple(
            sorted({month for owner, month in self._load() if user_id is None or owner == user_id})
        )

    def _load(self) -> dict[tuple[str, str], dict[str, str]]:
        if self._rows is not None:
            return self._rows
        if not self._path.exists():
            raise FileNotFoundError(f"external usage data file not found: {self._path}")
        rows: dict[tuple[str, str], dict[str, str]] = {}
        for source in (self._path, self._path.with_name("records_extension.csv")):
            if not source.exists():
                continue
            with source.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle, skipinitialspace=True)
                for row in reader:
                    user_id = (
                        (row.get("\u7528\u6237ID") or row.get("user_id") or "").strip().strip('"')
                    )
                    month = (row.get("\u65f6\u95f4") or row.get("month") or "").strip().strip('"')
                    if user_id and month:
                        rows[(user_id, month)] = {
                            str(key): str(value or "").strip() for key, value in row.items()
                        }
        self._rows = rows
        return rows


@dataclass(frozen=True)
class ReportPreparation:
    month: str
    context: str
    data: str
    tool_executions: tuple[ToolExecution, ...]


class ReportPreparationError(RuntimeError):
    def __init__(self, executions: list[ToolExecution], reason: str = "unavailable") -> None:
        self.executions = tuple(executions)
        self.reason = reason
        self.stage = executions[-1].tool_name
        super().__init__(f"report preflight failed at {self.stage}: {reason}")


class ReportMappingError(ReportPreparationError, PermissionError):
    pass


class ReportWorkflow:
    """Deterministic report preflight. Model cannot reorder or bypass these steps."""

    def __init__(
        self,
        data_path: str | Path,
        external_user_id_resolver: Callable[[str], Awaitable[str | None]] | None = None,
    ) -> None:
        self._data = ExternalUsageData(data_path)
        self._external_user_id_resolver = external_user_id_resolver

    def is_report_intent(self, text: str) -> bool:
        lowered = text.casefold()
        # A general account summary is handled by the usage snapshot tool.
        # Only route that wording here when a month was actually requested.
        explicit = re.search(r"月报|月度报告|使用报告|\b(?:monthly|report)\b", lowered)
        dated_summary = re.search(
            r"使用情况|习惯总结|使用总结|usage summary|habit summary", lowered
        )
        has_month = re.search(r"本月|这个?月|上个?月|当月|\d+月|\d{4}[-/]\d+", lowered)
        return bool(explicit or (dated_summary and has_month))

    def parse_month(self, text: str, *, user_id: str | None = None) -> str:
        explicit = re.search(r"(?<!\d)(\d{4})\s*[-/年]\s*(\d+)\s*月?", text)
        if explicit:
            year, month = explicit.groups()
            if not year.startswith("20") or len(month) > 2 or not 1 <= int(month) <= 12:
                raise ValueError("invalid report month")
            return f"{year}-{int(month):02d}"
        today = datetime.now(timezone(timedelta(hours=8))).date()
        if re.search("上个?月", text):
            return (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        if re.search("本月|这个?月|当月", text):
            return today.strftime("%Y-%m")
        if re.search(r"\d+\s*月|20\d{2}\s*年|下个?月|去年|前年", text):
            raise ValueError("report needs a specific year and month")
        months = self._data.available_months(user_id)
        if not months:
            raise LookupError("no report months are available")
        return months[-1]

    async def prepare(
        self, *, subject_id: str, user_text: str, cancellation: Any | None = None
    ) -> ReportPreparation:
        reason = "unavailable"

        async def identity(arguments: ReportIdentityInput) -> ToolResult:
            nonlocal reason
            owner = arguments.subject_id
            if self._external_user_id_resolver is not None:
                owner = await self._external_user_id_resolver(owner) or ""
            if not owner.strip():
                reason = "missing_mapping"
                raise ToolAdapterError("no authorized identity mapping")
            return get_user_id(ReportIdentityInput(owner))

        def resolve_month(arguments: ReportMonthInput) -> ToolResult:
            nonlocal reason
            try:
                month = self.parse_month(arguments.month, user_id=owner)
            except ValueError as exc:
                reason = "invalid_month"
                raise ToolAdapterError("invalid month", code=ErrorCode.VALIDATION_ERROR) from exc
            except LookupError as exc:
                reason = "no_records"
                raise ToolAdapterError("no usage records") from exc
            result = get_report_month(ReportMonthInput(month))
            return ToolResult(result.display_content, internal_content=month)

        def fetch(arguments: ExternalDataInput) -> ToolResult:
            nonlocal reason
            try:
                return self._data.fetch(arguments)
            except LookupError as exc:
                reason = "no_records"
                raise ToolAdapterError("no usage records") from exc

        executor = ToolExecutor(
            ToolRegistry(
                (
                    _definition("get_user_id", ReportIdentityInput, identity),
                    _definition("get_report_month", ReportMonthInput, resolve_month),
                    _definition(
                        "fill_context_for_report", ReportContextInput, fill_context_for_report
                    ),
                    _definition("fetch_external_data", ExternalDataInput, fetch),
                )
            )
        )
        executions: list[ToolExecution] = []

        async def run(name: str, **payload: str) -> Any:
            execution = await executor.execute(name, payload, cancellation=cancellation)
            executions.append(execution)
            if execution.outcome is ToolOutcome.CANCELLED:
                raise asyncio.CancelledError
            if execution.outcome is not ToolOutcome.SUCCEEDED:
                if reason == "missing_mapping":
                    raise ReportMappingError(executions, reason)
                raise ReportPreparationError(executions, reason)
            return execution.internal_content

        owner = await run("get_user_id", subject_id=subject_id)
        month = await run("get_report_month", month=user_text)
        context_fields = await run("fill_context_for_report", user_id=owner, month=month)
        result_data = await run("fetch_external_data", **context_fields)
        context = "\n".join(f"{key}: {value}" for key, value in result_data.items())
        return ReportPreparation(month, context, context, tuple(executions))


def _definition(name: str, input_type: type[Any], handler: Any) -> ToolDefinition[Any]:
    return ToolDefinition(
        name=name,
        purpose=f"Required report preflight step: {name}",
        input_type=input_type,
        handler=handler,
        timeout_seconds=2.0,
        critical=True,
    )
