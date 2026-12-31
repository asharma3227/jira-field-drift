"""Narrow a comparison to the fields and changes a team cares about."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .compare import Change, ChangeKind
from .models import Field, json_type_name


def read_watchlist(path: Path) -> list[str]:
    """Read field IDs or names, one per line; blank lines and lines starting with # are ignored."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise ValueError(f"{path}: watchlist is not valid UTF-8 text") from error
    entries = [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]
    if not entries:
        # An empty watchlist would silently hide every change.
        raise ValueError(f"{path}: watchlist does not list any fields")
    return entries


def watched_field_ids(entries: list[str], baseline: list[Field], current: list[Field]) -> tuple[set[str], list[str]]:
    """Resolve watchlist entries to field IDs.

    An entry matches a field ID exactly, or a field name in either snapshot
    ignoring case, so a watched field is still followed after a rename.
    Returns the watched IDs and the entries that matched no field at all.
    """
    watched: set[str] = set()
    unmatched = []
    for entry in entries:
        matches = {field.id for field in (*baseline, *current) if field.id == entry or field.name.casefold() == entry.casefold()}
        if matches:
            watched |= matches
        else:
            unmatched.append(entry)
    return watched, unmatched


def only_watched(changes: list[Change], watched: set[str]) -> list[Change]:
    return [change for change in changes if change.field_id in watched]


_MATCH_KEYS = ("field_id", "kind", "context_id", "option_id", "before", "after")
_KINDS = {kind.value for kind in ChangeKind}


@dataclass(frozen=True)
class AcceptedChange:
    """A reviewed change: it matches every change whose attributes equal all of its criteria."""

    criteria: tuple[tuple[str, Any], ...]
    reason: str | None = None

    def matches(self, change: Change) -> bool:
        return all((change.kind.value if key == "kind" else getattr(change, key)) == value for key, value in self.criteria)

    def describe(self) -> str:
        return " ".join(str(value) for key, value in self.criteria if key in ("field_id", "kind", "context_id", "option_id"))


def _parse_accepted(raw: Any) -> AcceptedChange:
    if not isinstance(raw, dict):
        raise ValueError(f"expected an object, got {json_type_name(raw)}")
    unknown = sorted(set(raw) - {*_MATCH_KEYS, "reason"})
    if unknown:
        raise ValueError(f"unknown key(s): {', '.join(unknown)}")
    if not isinstance(raw.get("field_id"), str) or not raw["field_id"]:
        raise ValueError("'field_id' must be a non-empty string")
    # Check the type first: an unhashable value such as a list cannot be looked up in a set.
    if not isinstance(raw.get("kind"), str) or raw["kind"] not in _KINDS:
        raise ValueError(f"'kind' must be one of: {', '.join(sorted(_KINDS))}")
    for key in ("context_id", "option_id"):
        # null matches field-level changes, exactly as the JSON report prints them.
        if raw.get(key) is not None and not isinstance(raw[key], str):
            raise ValueError(f"'{key}' must be a string or null")
    for key in ("before", "after"):
        if key in raw and raw[key] is not None and not isinstance(raw[key], (str, bool)):
            raise ValueError(f"'{key}' must be a string, boolean or null, got {json_type_name(raw[key])}")
    if raw.get("reason") is not None and not isinstance(raw["reason"], str):
        raise ValueError("'reason' must be a string")
    return AcceptedChange(tuple((key, raw[key]) for key in _MATCH_KEYS if key in raw), raw.get("reason"))


def read_accepted(path: Path) -> list[AcceptedChange]:
    """Read an accepted-drift file: {"accepted": [{"field_id": ..., "kind": ..., ...}]}."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as error:
        raise ValueError(f"{path}: accepted-drift file is not valid UTF-8 text") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{path}: accepted-drift file is not valid JSON ({error})") from error
    if not isinstance(payload, dict) or not isinstance(payload.get("accepted"), list):
        raise ValueError(f"{path}: expected an object with an 'accepted' array")
    entries = []
    for index, raw in enumerate(payload["accepted"]):
        try:
            entries.append(_parse_accepted(raw))
        except ValueError as error:
            raise ValueError(f"{path}: accepted[{index}]: {error}") from error
    return entries


def split_accepted(changes: list[Change], entries: list[AcceptedChange]) -> tuple[list[Change], list[Change], list[AcceptedChange]]:
    """Separate accepted changes from the rest; also return entries that matched nothing."""
    remaining, accepted = [], []
    used: set[int] = set()
    for change in changes:
        matched = [index for index, entry in enumerate(entries) if entry.matches(change)]
        used.update(matched)
        (accepted if matched else remaining).append(change)
    return remaining, accepted, [entry for index, entry in enumerate(entries) if index not in used]
