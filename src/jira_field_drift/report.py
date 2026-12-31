"""Render comparison results for people and for machines."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from .compare import Change, Severity


def summarize(changes: list[Change]) -> dict[str, int]:
    """Count changes per severity, always including every severity."""
    counts = Counter(change.severity for change in changes)
    summary = {severity.value: counts[severity] for severity in Severity}
    summary["total"] = len(changes)
    return summary


def change_to_dict(change: Change) -> dict[str, Any]:
    return {
        "severity": change.severity.value,
        "field_id": change.field_id,
        "message": change.message,
        "kind": change.kind.value,
        "field_name": change.field_name,
        "before": change.before,
        "after": change.after,
    }


def render_json(changes: list[Change]) -> str:
    return json.dumps({"summary": summarize(changes), "changes": [change_to_dict(change) for change in changes]}, indent=2)


def render_text(changes: list[Change]) -> str:
    summary = summarize(changes)
    lines = [f"{change.severity.value.upper():<8} {change.field_id}: {change.message}" for change in changes]
    lines.append(f"Summary: {summary['breaking']} breaking, {summary['warning']} warning, {summary['info']} info")
    return "\n".join(lines)
