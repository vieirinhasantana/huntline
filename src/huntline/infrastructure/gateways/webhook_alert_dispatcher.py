"""A2A webhook notification adapter implementing AlertDispatcher."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from core_a2a import TaskRecord, TaskState, TaskTransition, WebhookDispatcher

from huntline.domain.entities import QualifiedOpportunity, WatchRecord


class A2AWebhookAlertDispatcher:
    """Delivers matched watch alerts as completed A2A TaskRecord webhooks."""

    def __init__(self, webhook_dispatcher: WebhookDispatcher | None = None) -> None:
        self._dispatcher = webhook_dispatcher or WebhookDispatcher()

    async def aclose(self) -> None:
        """Close the underlying WebhookDispatcher HTTP pool if supported."""
        aclose = getattr(self._dispatcher, "aclose", None)
        if callable(aclose):
            await aclose()

    async def notify_watch_matches(
        self,
        *,
        task_id: str,
        watch: WatchRecord,
        matches: list[QualifiedOpportunity],
        criteria_payload: dict[str, Any],
        now: datetime,
    ) -> bool:
        task = TaskRecord(
            task_id=task_id,
            context_id=watch.id,
            caller_agent_id=watch.agent_id,
            skill_id="huntline-watch-alert",
            state=TaskState.COMPLETED,
            input=criteria_payload,
            output={
                "watch_id": watch.id,
                "matches": [m.model_dump(mode="json") for m in matches],
            },
            webhook_url=watch.callback_url,
            history=[
                TaskTransition(
                    from_state=None,
                    to_state=TaskState.COMPLETED,
                    timestamp=now,
                    reason="Watch matched opportunities",
                )
            ],
            created_at=now,
            updated_at=now,
        )
        return await self._dispatcher.dispatch(task)
