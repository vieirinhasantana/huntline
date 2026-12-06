"""In-memory / local static opportunity connector."""

from __future__ import annotations

from huntline.domain.entities import RawOpportunity


class StaticListConnector:
    """In-memory / local static opportunity connector."""

    def __init__(self, source_id: str, items: list[RawOpportunity]) -> None:
        self.source_id = source_id
        self.source_type = "static"
        self._items = [item.model_copy(update={"source_id": source_id}) for item in items]

    async def fetch(self) -> list[RawOpportunity]:
        return [item.model_copy(deep=True) for item in self._items]
