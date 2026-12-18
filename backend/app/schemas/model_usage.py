"""Administrator-only, aggregated model token usage."""

from datetime import datetime

from backend.app.schemas.common import ContractModel


class ModelUsageRow(ContractModel):
    model: str | None
    calls: int
    incomplete_calls: int
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None


class ModelUsageDashboard(ContractModel):
    days: int
    since: datetime
    until: datetime
    calls: int
    incomplete_calls: int
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    models: list[ModelUsageRow]
