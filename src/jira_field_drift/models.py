"""Typed, minimal representation of Jira field metadata."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from dataclasses import fields as dataclass_fields
from typing import Any, Callable, Iterable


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


def id_sort_key(value: str) -> tuple[int, int, str]:
    """Sort Jira's numeric string IDs numerically, and anything else after them by text."""
    return (0, int(value), "") if value.isdigit() else (1, 0, value)


def duplicates(values: Iterable[str]) -> list[str]:
    """Return the sorted values that occur more than once."""
    counts = Counter(values)
    return sorted(value for value, count in counts.items() if count > 1)


def _require_object(raw: Any, allowed_keys: Iterable[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"expected an object, got {json_type_name(raw)}")
    unknown = sorted(set(raw) - set(allowed_keys))
    if unknown:
        raise ValueError(f"unknown key(s): {', '.join(unknown)}")
    return raw


def _require_id(raw: dict[str, Any]) -> str:
    if not isinstance(raw.get("id"), str) or not raw["id"]:
        raise ValueError("'id' must be a non-empty string")
    return raw["id"]


def _jira_object(raw: Any) -> dict[str, Any]:
    """Check a Jira API entry is an object with an ID, which Jira may send as a number."""
    if not isinstance(raw, dict):
        raise ValueError(f"expected an object, got {json_type_name(raw)}")
    if raw.get("id") in (None, ""):
        raise ValueError("missing 'id'")
    return raw


def _require_string(raw: dict[str, Any], key: str) -> str:
    if not isinstance(raw.get(key), str):
        raise ValueError(f"'{key}' must be a string")
    return raw[key]


def _parse_items(raw: Any, key: str, parse: Callable[[Any], Any]) -> list[Any]:
    """Parse a snapshot array, prefixing errors with the item's position."""
    if not isinstance(raw, list):
        raise ValueError(f"'{key}' must be an array, got {json_type_name(raw)}")
    items = []
    for index, item in enumerate(raw):
        try:
            items.append(parse(item))
        except ValueError as error:
            raise ValueError(f"{key}[{index}]: {error}") from error
    repeated = duplicates(item.id for item in items)
    if repeated:
        raise ValueError(f"duplicate {key[:-1]} id(s): {', '.join(repeated)}")
    return sorted(items, key=lambda item: id_sort_key(item.id))


@dataclass(frozen=True)
class FieldOption:
    """A select-list option configured in a field context."""

    id: str
    value: str
    disabled: bool = False
    # Set for the child options of a cascading select; refers to the parent option's ID.
    parent_id: str | None = None

    @classmethod
    def from_snapshot(cls, raw: Any) -> "FieldOption":
        raw = _require_object(raw, ("id", "value", "disabled", "parent_id"))
        disabled = raw.get("disabled", False)
        if not isinstance(disabled, bool):
            raise ValueError(f"'disabled' must be a boolean, got {json_type_name(disabled)}")
        parent_id = raw.get("parent_id")
        if parent_id is not None and (not isinstance(parent_id, str) or not parent_id):
            raise ValueError("'parent_id' must be a non-empty string or null")
        return cls(id=_require_id(raw), value=_require_string(raw, "value"), disabled=disabled, parent_id=parent_id)

    @classmethod
    def from_jira(cls, raw: Any) -> "FieldOption":
        """Build an option from a /rest/api/3/field/{fieldId}/context/{contextId}/option entry."""
        raw = _jira_object(raw)
        parent_id = raw.get("optionId")  # Jira's name for a cascading option's parent
        return cls.from_snapshot(
            {
                "id": str(raw["id"]),
                "value": raw.get("value"),
                "disabled": False if raw.get("disabled") is None else raw["disabled"],
                "parent_id": None if parent_id in (None, "") else str(parent_id),
            }
        )


@dataclass(frozen=True)
class FieldContext:
    """A custom field context: the configuration, including options, used by some projects and issue types."""

    id: str
    name: str
    options: tuple[FieldOption, ...] = ()

    @classmethod
    def from_snapshot(cls, raw: Any) -> "FieldContext":
        raw = _require_object(raw, ("id", "name", "options"))
        options = _parse_items(raw.get("options", []), "options", FieldOption.from_snapshot)
        return cls(id=_require_id(raw), name=_require_string(raw, "name"), options=tuple(options))

    @classmethod
    def from_jira(cls, raw: Any, options: Iterable[FieldOption] = ()) -> "FieldContext":
        """Build a context from a /rest/api/3/field/{fieldId}/context entry and its fetched options."""
        raw = _jira_object(raw)
        return cls.from_snapshot({"id": str(raw["id"]), "name": raw.get("name"), "options": [asdict(option) for option in options]})

    def to_dict(self) -> dict[str, Any]:
        options = sorted(self.options, key=lambda option: id_sort_key(option.id))
        return {"id": self.id, "name": self.name, "options": [asdict(option) for option in options]}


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
    # None means contexts were not captured, which is different from a field with no contexts.
    contexts: tuple[FieldContext, ...] | None = None

    @classmethod
    def from_jira(cls, raw: Any) -> "Field":
        """Build a field from a /rest/api/3/field entry, raising ValueError if it is malformed.

        The result goes through the same validation as snapshot entries, so a
        snapshot written from Jira data can always be read back.
        """
        raw = _jira_object(raw)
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
        raw = _require_object(raw, (item.name for item in dataclass_fields(cls)))
        _require_id(raw)
        _require_string(raw, "name")
        for key, (expected, description) in _OPTIONAL_TYPES.items():
            value = raw.get(key)
            if value is None:
                continue
            # bool is a subclass of int, so reject it explicitly for integer keys.
            if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
                raise ValueError(f"'{key}' must be {description} or null, got {json_type_name(value)}")
        values = dict(raw)
        if raw.get("contexts") is not None:
            values["contexts"] = tuple(_parse_items(raw["contexts"], "contexts", FieldContext.from_snapshot))
        return cls(**values)

    def to_dict(self) -> dict[str, Any]:
        data = {item.name: getattr(self, item.name) for item in dataclass_fields(self) if item.name != "contexts"}
        # Leave the key out when contexts were not captured so such snapshots stay minimal.
        if self.contexts is not None:
            data["contexts"] = [context.to_dict() for context in sorted(self.contexts, key=lambda context: id_sort_key(context.id))]
        return data


def duplicate_field_ids(fields: Iterable[Field]) -> list[str]:
    """Return the sorted IDs that occur more than once; IDs must be unique per snapshot."""
    return duplicates(field.id for field in fields)
