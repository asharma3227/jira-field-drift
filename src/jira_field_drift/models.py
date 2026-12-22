"""Typed, minimal representation of Jira field metadata."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class Field:
    """The stable metadata needed to detect downstream schema drift."""

    id: str
    name: str
    schema_type: str | None = None
    schema_custom: str | None = None
    schema_custom_id: int | None = None
    key: str | None = None
    is_locked: bool | None = None

    @classmethod
    def from_jira(cls, raw: dict[str, Any]) -> "Field":
        schema = raw.get("schema") or {}
        return cls(
            id=str(raw["id"]),
            name=str(raw.get("name", "")),
            schema_type=schema.get("type"),
            schema_custom=schema.get("custom"),
            schema_custom_id=schema.get("customId"),
            key=raw.get("key"),
            is_locked=raw.get("isLocked"),
        )

    @classmethod
    def from_snapshot(cls, raw: dict[str, Any]) -> "Field":
        return cls(**raw)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
