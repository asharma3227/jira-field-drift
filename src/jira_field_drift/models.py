"""Typed, minimal representation of Jira field metadata."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from dataclasses import fields as dataclass_fields
from typing import Any, Iterable


def json_type_name(value: Any) -> str:
    """Name a value decoded by json.loads using JSON's own type names."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


# Optional snapshot keys and the JSON type each must have when it is not null.
_OPTIONAL_TYPES: dict[str, tuple[type, str]] = {
    "schema_type": (str, "a string"),
    "schema_custom": (str, "a string"),
    "schema_custom_id": (int, "an integer"),
    "schema_items": (str, "a string"),
    "key": (str, "a string"),
    "is_locked": (bool, "a boolean"),
}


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
    # Element type of array fields (schema.items), e.g. "option" for a multi-select.
    schema_items: str | None = None

    @classmethod
    def from_jira(cls, raw: Any) -> "Field":
        """Build a field from a /rest/api/3/field entry, raising ValueError if it is malformed.

        The result goes through the same validation as snapshot entries, so a
        snapshot written from Jira data can always be read back.
        """
        if not isinstance(raw, dict):
            raise ValueError(f"expected an object, got {json_type_name(raw)}")
        if raw.get("id") in (None, ""):
            raise ValueError("missing 'id'")
        schema = raw.get("schema") or {}
        if not isinstance(schema, dict):
            raise ValueError(f"'schema' must be an object, got {json_type_name(schema)}")
        return cls.from_snapshot(
            {
                "id": str(raw["id"]),
                "name": str(raw.get("name", "")),
                "schema_type": schema.get("type"),
                "schema_custom": schema.get("custom"),
                "schema_custom_id": schema.get("customId"),
                "key": raw.get("key"),
                "is_locked": raw.get("isLocked"),
                "schema_items": schema.get("items"),
            }
        )

    @classmethod
    def from_snapshot(cls, raw: Any) -> "Field":
        """Build a field from a snapshot entry, raising ValueError if it is malformed."""
        if not isinstance(raw, dict):
            raise ValueError(f"expected an object, got {json_type_name(raw)}")
        unknown = sorted(set(raw) - {item.name for item in dataclass_fields(cls)})
        if unknown:
            raise ValueError(f"unknown key(s): {', '.join(unknown)}")
        if not isinstance(raw.get("id"), str) or not raw["id"]:
            raise ValueError("'id' must be a non-empty string")
        if not isinstance(raw.get("name"), str):
            raise ValueError("'name' must be a string")
        for key, (expected, description) in _OPTIONAL_TYPES.items():
            value = raw.get(key)
            if value is None:
                continue
            # bool is a subclass of int, so reject it explicitly for integer keys.
            if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
                raise ValueError(f"'{key}' must be {description} or null, got {json_type_name(value)}")
        return cls(**raw)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def duplicate_field_ids(fields: Iterable[Field]) -> list[str]:
    """Return the sorted IDs that occur more than once; IDs must be unique per snapshot."""
    counts = Counter(field.id for field in fields)
    return sorted(field_id for field_id, count in counts.items() if count > 1)
