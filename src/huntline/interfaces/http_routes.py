"""Local OSS REST endpoints for huntline-oss."""

from __future__ import annotations

import asyncio
from typing import Any

from core_auth import RevocationStore
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from huntline.application.service import HuntlineService
from huntline.domain.entities import OpportunityDomain


class WatchStatusBody(BaseModel):
    """Payload for PATCH /oss/watches/{watch_id}."""

    status: str


class RevocationBody(BaseModel):
    """Payload for POST /oss/revocations."""

    item_id: str
    reason: str | None = None


def _register_revocation_routes(
    router: APIRouter, revocation_store: RevocationStore | None
) -> None:
    if revocation_store is None:
        return

    @router.post("/revocations")
    async def revoke_item(body: RevocationBody) -> dict[str, str | None]:
        await asyncio.to_thread(revocation_store.revoke, body.item_id, reason=body.reason)
        return {"revoked": body.item_id, "reason": body.reason}

    @router.get("/revocations")
    async def list_revocations() -> dict[str, list[str]]:
        items = await asyncio.to_thread(revocation_store.list_revoked)
        return {"revoked_ids": items}


def build_oss_router(
    service: HuntlineService,
    *,
    revocation_store: RevocationStore | None = None,
) -> APIRouter:
    """Build local OSS REST endpoints for connectors, opportunities, watches, and revocations."""
    router = APIRouter(prefix="/oss", tags=["huntline-oss"])

    @router.post("/sync")
    async def sync_connectors() -> dict[str, int]:
        added = await service.sync_sources()
        return {"ingested": added}

    @router.get("/opportunities")
    async def list_opportunities(domain: str | None = None) -> list[dict[str, Any]]:
        parsed_domain: OpportunityDomain | None = None
        if domain is not None:
            try:
                parsed_domain = OpportunityDomain(domain)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        items = await asyncio.to_thread(service.list_opportunities, domain=parsed_domain)
        return [item.model_dump(mode="json") for item in items]

    @router.get("/watches")
    async def list_watches(status: str | None = None) -> list[dict[str, Any]]:
        watches = await asyncio.to_thread(service.list_watches, status=status)
        return [w.model_dump(mode="json") for w in watches]

    @router.patch("/watches/{watch_id}")
    async def update_watch(watch_id: str, body: WatchStatusBody) -> dict[str, Any]:
        try:
            updated = await asyncio.to_thread(
                service.update_watch_status, watch_id, body.status
            )
            return updated.model_dump(mode="json")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/watches/run")
    async def run_watches() -> list[dict[str, Any]]:
        deliveries = await service.run_watches_once()
        return [d.model_dump(mode="json") for d in deliveries]

    _register_revocation_routes(router, revocation_store)
    return router
