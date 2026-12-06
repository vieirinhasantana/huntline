"""Local OSS REST endpoints for huntline-oss."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from huntline.application.service import HuntlineService


def build_oss_router(service: HuntlineService) -> APIRouter:
    """Build local OSS REST endpoints for syncing connectors and running watches."""
    router = APIRouter(prefix="/oss", tags=["huntline-oss"])

    @router.post("/sync")
    async def sync_connectors() -> dict[str, int]:
        added = await service.sync_sources()
        return {"ingested": added}

    @router.post("/watches/run")
    async def run_watches() -> list[dict[str, Any]]:
        deliveries = await service.run_watches_once()
        return [d.model_dump(mode="json") for d in deliveries]

    return router
