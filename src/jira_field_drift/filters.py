"""Narrow a comparison to the fields and changes a team cares about."""

from __future__ import annotations

from pathlib import Path

from .compare import Change
from .models import Field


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
