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
        "context_id": change.context_id,
        "option_id": change.option_id,
    }


def render_json(changes: list[Change]) -> str:
    return json.dumps({"summary": summarize(changes), "changes": [change_to_dict(change) for change in changes]}, indent=2)


def render_text(changes: list[Change]) -> str:
    summary = summarize(changes)
    lines = [f"{change.severity.value.upper():<8} {change.field_id}: {change.message}" for change in changes]
    lines.append(f"Summary: {summary['breaking']} breaking, {summary['warning']} warning, {summary['info']} info")
    return "\n".join(lines)


_SEVERITY_ORDER = {Severity.BREAKING: 0, Severity.WARNING: 1, Severity.INFO: 2}
_MARKDOWN_SPECIAL = "\\`*_[]<>|"


def escape_markdown(text: str) -> str:
    """Escape text for a GitHub-flavoured Markdown table cell."""
    escaped = "".join(f"\\{character}" if character in _MARKDOWN_SPECIAL else character for character in text)
    return " ".join(escaped.splitlines())


def render_markdown(changes: list[Change]) -> str:
    """Render a table suited to pull request comments and CI job summaries, most severe first."""
    summary = summarize(changes)
    lines = [f"### Jira field drift: {summary['breaking']} breaking, {summary['warning']} warning, {summary['info']} info", ""]
    if not changes:
        lines.append("No field drift detected.")
        return "\n".join(lines)
    lines += ["| Severity | Field | Change |", "| --- | --- | --- |"]
    for change in sorted(changes, key=lambda item: _SEVERITY_ORDER[item.severity]):
        severity = change.severity.value.capitalize()
        if change.severity is Severity.BREAKING:
            severity = f"**{severity}**"
        field = f"`{change.field_id}`"
        if change.field_name:
            field += f" {escape_markdown(change.field_name)}"
        lines.append(f"| {severity} | {field} | {escape_markdown(change.message)} |")
    return "\n".join(lines)
