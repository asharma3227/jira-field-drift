"""Comparison rules for Jira field snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .models import Field, duplicate_field_ids


class Severity(str, Enum):
    BREAKING = "breaking"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Change:
    severity: Severity
    field_id: str
    message: str


def compare_fields(baseline: list[Field], current: list[Field]) -> list[Change]:
    """Compare snapshots by Jira's stable field ID, not mutable display name.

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
        changes.append(Change(Severity.BREAKING, field_id, f"removed: {old[field_id].name}"))
    for field_id in sorted(new.keys() - old.keys()):
        changes.append(Change(Severity.INFO, field_id, f"added: {new[field_id].name}"))
    for field_id in sorted(old.keys() & new.keys()):
        before, after = old[field_id], new[field_id]
        if before.schema_type != after.schema_type:
            changes.append(Change(Severity.BREAKING, field_id, f"type changed from {before.schema_type or 'unknown'} to {after.schema_type or 'unknown'}"))
        elif before.schema_custom != after.schema_custom:
            changes.append(Change(Severity.BREAKING, field_id, f"custom type changed from {before.schema_custom or 'none'} to {after.schema_custom or 'none'}"))
        if before.name != after.name:
            changes.append(Change(Severity.WARNING, field_id, f"renamed from {before.name} to {after.name}"))
    return changes
