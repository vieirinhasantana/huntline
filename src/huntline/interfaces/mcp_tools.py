"""MCP tool registrations for huntline-oss."""

from __future__ import annotations

import asyncio
from typing import Any

from core_mcp import DualTransportMCPServer, get_current_auth

from huntline.application.service import HuntlineService
from huntline.domain.entities import OpportunityDomain, SearchCriteria


def register_mcp_tools(
    mcp: DualTransportMCPServer,
    service: HuntlineService,
    *,
    default_limit: int = 10,
    default_agent_id: str = "default",
    default_org_id: str = "local",
) -> None:
    """Register Huntline discovery, watch, and verification MCP tools."""

    @mcp.tool()
    async def huntline_search(
        domain: str,
        region: str | None = None,
        language: str | None = None,
        stack: list[str] | None = None,
        min_value: float | None = None,
        max_value: float | None = None,
        limit: int | None = None,
        prefer_certified: bool = False,
    ) -> list[dict[str, Any]]:
        """Search and fit-score opportunities over local indexed connectors."""
        criteria = SearchCriteria(
            domain=OpportunityDomain(domain),
            region=region,
            language=language,
            stack=stack or [],
            min_value=min_value,
            max_value=max_value,
            limit=default_limit if limit is None else limit,
            prefer_certified=prefer_certified,
        )
        items = await asyncio.to_thread(service.search, criteria)
        return [item.model_dump(mode="json") for item in items]

    @mcp.tool()
    async def huntline_create_watch(
        domain: str,
        callback_url: str,
        min_score: int = 70,
        schedule: str = "hourly",
        region: str | None = None,
        prefer_certified: bool = False,
        max_monthly_cost: float | None = None,
    ) -> dict[str, Any]:
        """Register a continuous radar watch with A2A push notifications."""
        auth = get_current_auth()
        agent_id = auth.agent_id if auth and auth.agent_id else default_agent_id
        org_id = auth.org_id if auth and auth.org_id else default_org_id
        watch = await asyncio.to_thread(
            service.create_watch,
            criteria=SearchCriteria(
                domain=OpportunityDomain(domain),
                region=region,
                prefer_certified=prefer_certified,
            ),
            min_score=min_score,
            schedule=schedule,
            callback_url=callback_url,
            max_monthly_cost=max_monthly_cost,
            org_id=org_id,
            agent_id=agent_id,
        )
        return {"watch_id": watch.id, "status": watch.status}

    @mcp.tool()
    async def huntline_list_watches(status: str | None = None) -> list[dict[str, Any]]:
        """List registered radar watches filtered by optional status."""
        watches = await asyncio.to_thread(service.list_watches, status=status)
        return [w.model_dump(mode="json") for w in watches]

    @mcp.tool()
    async def huntline_update_watch_status(watch_id: str, status: str) -> dict[str, Any]:
        """Update a watch status ('active', 'paused', or 'cancelled')."""
        updated = await asyncio.to_thread(service.update_watch_status, watch_id, status)
        return updated.model_dump(mode="json")

    @mcp.tool()
    async def huntline_verify_target(target: str) -> dict[str, Any]:
        """Revalidate in real time if an opportunity ID or URL is active and within deadline."""
        res = await service.verify_target(target)
        return res.model_dump(mode="json")
