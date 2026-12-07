"""A2A skill handler registrations for huntline-oss."""

from __future__ import annotations

import asyncio
from typing import Any

from core_a2a import A2AServer, TaskEnvelope, TaskRecord

from huntline.application.service import HuntlineService
from huntline.domain.entities import SearchCriteria


def register_a2a_skills(
    a2a: A2AServer,
    service: HuntlineService,
    *,
    default_limit: int = 10,
) -> None:
    """Register Huntline A2A discovery, watch, and verification skills."""

    @a2a.skill(
        id="huntline-search",
        name="Huntline Search",
        description="Filter, deduplicate, and score opportunities from local sources.",
    )
    async def huntline_search_skill(envelope: TaskEnvelope, task: TaskRecord) -> dict[str, Any]:
        payload = dict(envelope.input)
        payload.setdefault("limit", default_limit)
        criteria = SearchCriteria.model_validate(payload)
        items = await asyncio.to_thread(service.search, criteria)
        return {"items": [i.model_dump(mode="json") for i in items]}

    @a2a.skill(
        id="huntline-create-watch",
        name="Huntline Create Watch",
        description="Register a continuous watch notifying callback_url when fit >= min_score.",
    )
    async def huntline_create_watch_skill(
        envelope: TaskEnvelope, task: TaskRecord
    ) -> dict[str, Any]:
        criteria = SearchCriteria.model_validate(envelope.input["criteria"])
        watch = await asyncio.to_thread(
            service.create_watch,
            criteria=criteria,
            min_score=int(envelope.input.get("min_score", 70)),
            schedule=str(envelope.input.get("schedule", "hourly")),
            callback_url=str(envelope.input["callback_url"]),
            agent_id=envelope.caller_agent_id,
        )
        return {"watch_id": watch.id, "status": watch.status}

    @a2a.skill(
        id="huntline-verify-target",
        name="Huntline Verify Target",
        description="Verify target URL liveness and deadline validity in real time.",
    )
    async def huntline_verify_target_skill(
        envelope: TaskEnvelope, task: TaskRecord
    ) -> dict[str, Any]:
        res = await service.verify_target(str(envelope.input["target"]))
        return res.model_dump(mode="json")
