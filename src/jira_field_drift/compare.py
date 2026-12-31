"""Comparison rules for Jira field snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from .models import Field, duplicate_field_ids


class Severity(str, Enum):
    BREAKING = "breaking"
    WARNING = "warning"
    INFO = "info"


class ChangeKind(str, Enum):
    """Machine-readable identifier for each comparison rule."""

    FIELD_REMOVED = "field_removed"
    FIELD_ADDED = "field_added"
    TYPE_CHANGED = "type_changed"
    CUSTOM_TYPE_CHANGED = "custom_type_changed"
    ITEM_TYPE_CHANGED = "item_type_changed"
    RENAMED = "renamed"
    KEY_CHANGED = "key_changed"
    LOCK_CHANGED = "lock_changed"


@dataclass(frozen=True)
class Change:
    """One difference between snapshots; before/after hold the compared values."""

    severity: Severity
    field_id: str
    message: str
    kind: ChangeKind
    field_name: str = ""
    before: Any = None
    after: Any = None


def compare_fields(baseline: list[Field], current: list[Field]) -> list[Change]:
    """Compare snapshots by Jira's stable field ID, not mutable display name.

    Optional attributes (array item type, key, lock state) are only compared
    when both snapshots recorded them, so an older snapshot that predates an
    attribute does not produce false drift.

    Raises ValueError if either side repeats a field ID, because silently
    keeping only one of the entries could hide real drift.
    """
    for label, fields in (("baseline", baseline), ("current", current)):
        duplicates = duplicate_field_ids(fields)
        if duplicates:
            raise ValueError(f"{label} contains duplicate field id(s): {', '.join(duplicates)}")
    old = {field.id: field for field in baseline}
    new = {field.id: field for field in current}
    changes: list[Change] = []

    for field_id in sorted(old.keys() - new.keys()):
        name = old[field_id].name
        changes.append(Change(Severity.BREAKING, field_id, f"removed: {name}", ChangeKind.FIELD_REMOVED, name, before=name))
    for field_id in sorted(new.keys() - old.keys()):
        name = new[field_id].name
        changes.append(Change(Severity.INFO, field_id, f"added: {name}", ChangeKind.FIELD_ADDED, name, after=name))
    for field_id in sorted(old.keys() & new.keys()):
        before, after = old[field_id], new[field_id]
        if before.schema_type != after.schema_type:
            message = f"type changed from {before.schema_type or 'unknown'} to {after.schema_type or 'unknown'}"
            changes.append(Change(Severity.BREAKING, field_id, message, ChangeKind.TYPE_CHANGED, after.name, before.schema_type, after.schema_type))
        elif _both_known(before.schema_items, after.schema_items) and before.schema_items != after.schema_items:
            message = f"array item type changed from {before.schema_items} to {after.schema_items}"
            changes.append(Change(Severity.BREAKING, field_id, message, ChangeKind.ITEM_TYPE_CHANGED, after.name, before.schema_items, after.schema_items))
        elif before.schema_custom != after.schema_custom:
            message = f"custom type changed from {before.schema_custom or 'none'} to {after.schema_custom or 'none'}"
            changes.append(Change(Severity.BREAKING, field_id, message, ChangeKind.CUSTOM_TYPE_CHANGED, after.name, before.schema_custom, after.schema_custom))
        if before.name != after.name:
            changes.append(Change(Severity.WARNING, field_id, f"renamed from {before.name} to {after.name}", ChangeKind.RENAMED, after.name, before.name, after.name))
        if _both_known(before.key, after.key) and before.key != after.key:
            changes.append(Change(Severity.WARNING, field_id, f"key changed from {before.key} to {after.key}", ChangeKind.KEY_CHANGED, after.name, before.key, after.key))
        if _both_known(before.is_locked, after.is_locked) and before.is_locked != after.is_locked:
            message = "locked: Jira or an app now manages this field" if after.is_locked else "unlocked: administrators can now edit this field"
            changes.append(Change(Severity.INFO, field_id, message, ChangeKind.LOCK_CHANGED, after.name, before.is_locked, after.is_locked))
    return changes


def _both_known(before: object, after: object) -> bool:
    return before is not None and after is not None
