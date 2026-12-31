"""Command line interface for jira-field-drift."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from .compare import Severity, compare_fields
from .snapshot import fetch_jira_fields_from_environment, read_snapshot, write_snapshot


# Severities that fail the check for each --fail-on threshold.
FAIL_ON = {
    "breaking": frozenset({Severity.BREAKING}),
    "warning": frozenset({Severity.BREAKING, Severity.WARNING}),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jira-field-drift", description="Detect Jira field metadata drift.")
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("snapshot", help="Fetch field metadata and write a snapshot.")
    snapshot.add_argument("--output", type=Path, required=True, help="Output JSON snapshot path.")
    check = commands.add_parser("check", help="Compare a baseline snapshot with a current snapshot.")
    check.add_argument("baseline", type=Path)
    check.add_argument("current", type=Path)
    check.add_argument("--format", choices=("text", "json"), default="text")
    check.add_argument(
        "--fail-on",
        choices=tuple(FAIL_ON),
        default="breaking",
        help="Lowest severity that makes the command exit with status 2 (default: breaking).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "snapshot":
            fields = fetch_jira_fields_from_environment()
            write_snapshot(args.output, fields)
            print(f"Saved {len(fields)} fields to {args.output}")
            return 0

        changes = compare_fields(read_snapshot(args.baseline), read_snapshot(args.current))
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        # Keep stdout reserved for the report so `--format json` stays parseable.
        print(f"error: {error}", file=sys.stderr)
        return 1

    counts = Counter(change.severity for change in changes)
    if args.format == "json":
        print(json.dumps({"changes": [{"severity": item.severity, "field_id": item.field_id, "message": item.message} for item in changes]}, indent=2))
    else:
        for change in changes:
            print(f"{change.severity.upper():<8} {change.field_id}: {change.message}")
        print(f"Summary: {counts[Severity.BREAKING]} breaking, {counts[Severity.WARNING]} warning, {counts[Severity.INFO]} info")
    return 2 if any(change.severity in FAIL_ON[args.fail_on] for change in changes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
