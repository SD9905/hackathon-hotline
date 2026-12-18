from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class HackathonCatalog:
    """Loads and searches the verified online hackathon catalog."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._items: list[dict[str, Any]] = []
        self.reload()

    def reload(self) -> None:
        with self.path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            raise ValueError("Hackathon catalog JSON must be a list of objects")
        self._items = data

    @property
    def items(self) -> list[dict[str, Any]]:
        return list(self._items)

    def get(self, hackathon_id: str) -> dict[str, Any] | None:
        needle = hackathon_id.strip().lower()
        for item in self._items:
            if item["id"].lower() == needle:
                return item
        for item in self._items:
            if needle in item["id"].lower() or needle in item["name"].lower():
                return item
        return None
