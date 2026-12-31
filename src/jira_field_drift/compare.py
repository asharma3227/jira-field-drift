"""Comparison rules for Jira field snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from .models import Field, FieldContext, FieldOption, duplicate_field_ids, id_sort_key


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
    CONTEXT_REMOVED = "context_removed"
    CONTEXT_ADDED = "context_added"
    CONTEXT_RENAMED = "context_renamed"
    OPTION_REMOVED = "option_removed"
    OPTION_ADDED = "option_added"
    OPTION_RENAMED = "option_renamed"
    OPTION_DISABLED = "option_disabled"
    OPTION_ENABLED = "option_enabled"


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
    # Identify the context and option for context and option changes.
    context_id: str | None = None
    option_id: str | None = None


def compare_fields(baseline: list[Field], current: list[Field]) -> list[Change]:
    """Compare snapshots by Jira's stable field ID, not mutable display name.

    Optional attributes (array item type, key, lock state, contexts and
    options) are only compared when both snapshots recorded them, so an older
    or less detailed snapshot does not produce false drift.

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
        if before.contexts is not None and after.contexts is not None:
            changes.extend(_compare_contexts(after, before.contexts, after.contexts))
    return changes


def _compare_contexts(field: Field, baseline: tuple[FieldContext, ...], current: tuple[FieldContext, ...]) -> list[Change]:
    """Compare one field's contexts and their options, matching both by ID."""
    old = {context.id: context for context in baseline}
    new = {context.id: context for context in current}
    changes: list[Change] = []

    def change(severity: Severity, kind: ChangeKind, message: str, before: Any, after: Any, context_id: str, option_id: str | None = None) -> None:
        changes.append(Change(severity, field.id, message, kind, field.name, before, after, context_id, option_id))

    for context_id in sorted(old.keys() - new.keys(), key=id_sort_key):
        name = old[context_id].name
        change(Severity.BREAKING, ChangeKind.CONTEXT_REMOVED, f"context removed: {name}", name, None, context_id)
    for context_id in sorted(new.keys() - old.keys(), key=id_sort_key):
        name = new[context_id].name
        change(Severity.INFO, ChangeKind.CONTEXT_ADDED, f"context added: {name}", None, name, context_id)
    for context_id in sorted(old.keys() & new.keys(), key=id_sort_key):
        before, after = old[context_id], new[context_id]
        if before.name != after.name:
            change(Severity.INFO, ChangeKind.CONTEXT_RENAMED, f"context renamed from {before.name} to {after.name}", before.name, after.name, context_id)
        old_options = {option.id: option for option in before.options}
        new_options = {option.id: option for option in after.options}
        where = f"(context: {after.name})"
        for option_id in sorted(old_options.keys() - new_options.keys(), key=id_sort_key):
            label = _option_label(old_options[option_id], old_options)
            change(Severity.BREAKING, ChangeKind.OPTION_REMOVED, f"option removed: {label} {where}", old_options[option_id].value, None, context_id, option_id)
        for option_id in sorted(new_options.keys() - old_options.keys(), key=id_sort_key):
            label = _option_label(new_options[option_id], new_options)
            change(Severity.INFO, ChangeKind.OPTION_ADDED, f"option added: {label} {where}", None, new_options[option_id].value, context_id, option_id)
        for option_id in sorted(old_options.keys() & new_options.keys(), key=id_sort_key):
            old_option, new_option = old_options[option_id], new_options[option_id]
            if old_option.value != new_option.value:
                message = f"option renamed from {_option_label(old_option, old_options)} to {_option_label(new_option, new_options)} {where}"
                change(Severity.WARNING, ChangeKind.OPTION_RENAMED, message, old_option.value, new_option.value, context_id, option_id)
            if old_option.disabled != new_option.disabled:
                label = _option_label(new_option, new_options)
                if new_option.disabled:
                    change(Severity.WARNING, ChangeKind.OPTION_DISABLED, f"option disabled: {label} {where}", False, True, context_id, option_id)
                else:
                    change(Severity.INFO, ChangeKind.OPTION_ENABLED, f"option enabled: {label} {where}", True, False, context_id, option_id)
    return changes


def _option_label(option: FieldOption, options: dict[str, FieldOption]) -> str:
    """Show cascading child options with their parent, e.g. "EMEA / France"."""
    parent = options.get(option.parent_id) if option.parent_id else None
    return f"{parent.value} / {option.value}" if parent else option.value


def _both_known(before: object, after: object) -> bool:
    return before is not None and after is not None
