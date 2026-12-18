from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from backend.app.core.model_usage import ModelUsage
from backend.app.schemas.model_usage import ModelUsageRow
from backend.app.domain.records import (
    FeedbackRecord,
    IdempotencyRecord,
    MemoryRecord,
    MessageRecord,
    ReviewRecord,
    RunRecord,
    SessionRecord,
    StreamEventRecord,
    SummaryUpdateJobRecord,
    UsageEventRecord,
    UserSummarySnapshotRecord,
)


class PlatformTransaction(Protocol):
    async def record_model_usage(self, observations: tuple[ModelUsage, ...]) -> None: ...

    async def summarize_model_usage(
        self, *, since: datetime, until: datetime
    ) -> list[ModelUsageRow]: ...

    async def claim_idempotency(
        self,
        *,
        subject_id: str,
        operation_id: str,
        normalized_path: str,
        key_digest: str,
        request_digest: str,
        now: datetime,
        expires_at: datetime,
    ) -> tuple[str, IdempotencyRecord | None]: ...

    async def finish_idempotency(
        self,
        record: IdempotencyRecord,
        *,
        status_code: int,
        response_body: dict[str, Any] | None,
        run_id: UUID | None = None,
    ) -> None: ...

    async def create_session(self, owner_id: str, title: str, now: datetime) -> SessionRecord: ...
    async def resolve_external_user_id(self, platform_user_id: str) -> str | None: ...
    async def upsert_external_identity_mapping(self, platform_user_id: UUID, external_user_id: str, created_by: UUID, now: datetime) -> Any: ...

    async def list_sessions(
        self, owner_id: str, *, limit: int, after: tuple[datetime | None, UUID] | None
    ) -> list[SessionRecord]: ...

    async def get_session(self, owner_id: str, session_id: UUID) -> SessionRecord | None: ...

    async def delete_session(self, owner_id: str, session_id: UUID) -> bool: ...

    async def update_session_title(
        self, owner_id: str, session_id: UUID, title: str, now: datetime
    ) -> SessionRecord | None: ...

    async def update_session_memory_summary(
        self,
        owner_id: str,
        session_id: UUID,
        *,
        summary: str,
        through_created_at: datetime,
        through_message_id: UUID,
        now: datetime,
    ) -> SessionRecord | None: ...

    async def list_messages(
        self, owner_id: str, session_id: UUID, *, limit: int, after: tuple[datetime, UUID] | None
    ) -> list[MessageRecord]: ...

    async def list_recent_messages(
        self, owner_id: str, session_id: UUID, *, limit: int
    ) -> list[MessageRecord]: ...

    async def list_messages_before(
        self,
        owner_id: str,
        session_id: UUID,
        *,
        before: tuple[datetime, UUID],
        limit: int,
    ) -> list[MessageRecord]: ...

    async def get_message(self, owner_id: str, message_id: UUID) -> MessageRecord | None: ...

    async def prepare_chat(
        self,
        *,
        owner_id: str,
        session_id: UUID,
        content: str | None,
        original_user_message_id: UUID | None,
        session_title: str | None,
        now: datetime,
    ) -> tuple[MessageRecord, MessageRecord, RunRecord]: ...

    async def add_event(self, event: StreamEventRecord) -> None: ...

    async def list_events(self, run_id: UUID, after_sequence: int) -> list[StreamEventRecord]: ...

    async def get_run(self, owner_id: str, run_id: UUID) -> RunRecord | None: ...

    async def list_active_runs(self, *, limit: int) -> list[RunRecord]: ...

    async def update_run(
        self,
        run_id: UUID,
        *,
        expected_statuses: set[str],
        status: str,
        now: datetime,
        assistant_content: str | None = None,
        model: str | None = None,
        retrieval_strategy: str | None = None,
        confidence_threshold: float | None = None,
        steps: list[dict[str, Any]] | None = None,
        citations: list[dict[str, Any]] | None = None,
        product_recommendations: list[dict[str, Any]] | None = None,
    ) -> RunRecord | None: ...

    async def enqueue_summary_update(
        self,
        *,
        owner_id: str,
        session_id: UUID,
        trigger_message_id: UUID,
        now: datetime,
    ) -> SummaryUpdateJobRecord: ...

    async def claim_summary_update_jobs(
        self, *, now: datetime, limit: int
    ) -> list[SummaryUpdateJobRecord]: ...

    async def complete_summary_update_job(
        self,
        job_id: UUID,
        *,
        summary: dict[str, Any],
        display_summary: str,
        data_through_at: datetime | None,
        generator_version: str,
        now: datetime,
    ) -> UserSummarySnapshotRecord | None: ...

    async def fail_summary_update_job(
        self,
        job_id: UUID,
        *,
        error_code: str,
        error_summary: str,
        retry_at: datetime | None,
        now: datetime,
    ) -> None: ...

    async def get_latest_usage_summary(
        self, owner_id: str
    ) -> UserSummarySnapshotRecord | None: ...

    async def has_pending_summary_update(self, owner_id: str) -> bool: ...

    async def record_product_recommendations(
        self,
        *,
        owner_id: str,
        session_id: UUID,
        message_id: UUID,
        recommendations: list[dict[str, Any]],
        now: datetime,
    ) -> None: ...

    async def record_usage_event(
        self,
        *,
        owner_id: str,
        event_type: str,
        product_id: str | None,
        model_code: str | None,
        now: datetime,
    ) -> UsageEventRecord: ...

    async def list_usage_events(
        self, owner_id: str, *, limit: int
    ) -> list[UsageEventRecord]: ...

    async def purge_expired_usage_data(self, *, now: datetime) -> dict[str, int]: ...

    async def create_feedback(
        self,
        owner_id: str,
        message_id: UUID,
        rating: str,
        reason: str | None,
        comment: str | None,
        now: datetime,
    ) -> FeedbackRecord: ...

    async def has_memory_source(self, owner_id: str, message_id: UUID) -> bool: ...

    async def list_memory_overrides(
        self, owner_id: str, *, since: datetime, limit: int
    ) -> list[tuple[MemoryRecord, str | None]]: ...

    async def list_memories(
        self,
        owner_id: str,
        *,
        status: str | None,
        memory_type: str | None,
        limit: int,
        after: tuple[datetime, UUID] | None,
    ) -> list[MemoryRecord]: ...

    async def create_memory(
        self,
        owner_id: str,
        *,
        memory_type: str,
        content: str,
        confidence: float,
        source_message_id: UUID,
        now: datetime,
    ) -> MemoryRecord: ...

    async def get_memory(self, owner_id: str, memory_id: UUID) -> MemoryRecord | None: ...

    async def update_memory(
        self,
        owner_id: str,
        memory_id: UUID,
        *,
        expected_version: int,
        content: str | None,
        deactivate: bool,
        now: datetime,
    ) -> MemoryRecord | None: ...

    async def delete_memory(
        self, owner_id: str, memory_id: UUID, *, expected_version: int, now: datetime
    ) -> MemoryRecord | None: ...

    async def list_reviews(
        self,
        *,
        status: str | None,
        limit: int,
        after: tuple[datetime, UUID] | None,
    ) -> list[ReviewRecord]: ...

    async def create_review(
        self,
        *,
        review_id: UUID | None = None,
        run_id: UUID,
        session_id: UUID,
        owner_id: str,
        user_message_id: UUID,
        candidate_content: str,
        reason_codes: list[str],
        confidence: float,
        now: datetime,
    ) -> ReviewRecord: ...

    async def get_review(self, review_id: UUID) -> ReviewRecord | None: ...

    async def decide_review(
        self,
        review_id: UUID,
        *,
        reviewer_id: str,
        request_id: str,
        expected_version: int,
        decision: str,
        edited_content: str | None,
        now: datetime,
    ) -> tuple[ReviewRecord | None, UUID | None, bool]: ...


class PlatformRepository(Protocol):
    def transaction(self) -> AbstractAsyncContextManager[PlatformTransaction]: ...

    async def ping(self) -> bool: ...

    async def close(self) -> None: ...
