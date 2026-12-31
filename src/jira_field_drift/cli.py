"""Command line interface for jira-field-drift."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import NoReturn

from .compare import Severity, compare_fields
from .filters import only_watched, read_accepted, read_watchlist, split_accepted, watched_field_ids
from .report import render_json, render_markdown, render_text
from .snapshot import fetch_jira_fields_from_environment, read_snapshot, write_snapshot


RENDERERS = {"text": render_text, "json": render_json, "markdown": render_markdown}

# Severities that fail the check for each --fail-on threshold.
FAIL_ON = {
    "breaking": frozenset({Severity.BREAKING}),
    "warning": frozenset({Severity.BREAKING, Severity.WARNING}),
}


class ArgumentParser(argparse.ArgumentParser):
    """Exit with status 1 on usage errors; argparse's default of 2 means "drift found" here."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = ArgumentParser(prog="jira-field-drift", description="Detect Jira field metadata drift.")
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("snapshot", help="Fetch field metadata and write a snapshot.")
    snapshot.set_defaults(command_parser=snapshot)
    snapshot.add_argument("--output", type=Path, required=True, help="Output JSON snapshot path.")
    snapshot.add_argument(
        "--include-options",
        action="store_true",
        help="Also capture custom field contexts and select-list options (needs the Administer Jira permission).",
    )
    check = commands.add_parser("check", help="Compare a baseline snapshot with a current snapshot or with Jira itself.")
    check.set_defaults(command_parser=check)
    check.add_argument("baseline", type=Path, help="Baseline snapshot.")
    check.add_argument("current", type=Path, nargs="?", help="Current snapshot. Omit it when using --live.")
    check.add_argument(
        "--live",
        action="store_true",
        help="Compare the baseline with Jira directly, using the JIRA_* environment variables, without writing a snapshot.",
    )
    check.add_argument(
        "--watch",
        type=Path,
        metavar="FILE",
        help="Only report changes to the fields listed in FILE, one field ID or name per line.",
    )
    check.add_argument(
        "--accept",
        type=Path,
        metavar="FILE",
        help="JSON file of already reviewed changes to leave out of the report and the exit code.",
    )
    check.add_argument("--format", choices=tuple(RENDERERS), default="text", help="Report format (default: text).")
    check.add_argument(
        "--fail-on",
        choices=tuple(FAIL_ON),
        default="breaking",
        help="Lowest severity that makes the command exit with status 2 (default: breaking).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args, extras = parser.parse_known_args(argv)
    command_parser = args.command_parser
    if args.command == "check" and args.current is None and len(extras) == 1 and not extras[0].startswith("-"):
        # argparse fills an optional positional with its default as soon as an option follows the
        # baseline, which leaves CURRENT unparsed in `check BASELINE --fail-on warning CURRENT`.
        args.current, extras = Path(extras[0]), []
    if extras:
        command_parser.error(f"unrecognized arguments: {' '.join(extras)}")
    if args.command == "check" and args.live == (args.current is not None):
        command_parser.error("check needs either a current snapshot or --live, but not both")
    try:
        if args.command == "snapshot":
            fields = fetch_jira_fields_from_environment(include_options=args.include_options)
            write_snapshot(args.output, fields)
            message = f"Saved {len(fields)} fields to {args.output}"
            if args.include_options:
                captured = sum(field.contexts is not None for field in fields)
                message += f", with contexts for {captured} custom field{'' if captured == 1 else 's'}"
            print(message)
            return 0

        watchlist = read_watchlist(args.watch) if args.watch else None
        accept_entries = read_accepted(args.accept) if args.accept else []
        baseline = read_snapshot(args.baseline)
        if args.live:
            # Fetch contexts only when the baseline has them; otherwise they could not be compared anyway.
            current = fetch_jira_fields_from_environment(include_options=any(field.contexts is not None for field in baseline))
        else:
            current = read_snapshot(args.current)
        changes, accepted, unused = split_accepted(compare_fields(baseline, current), accept_entries)
        if unused:
            # Stale entries could hide a future change that happens to match them.
            described = "; ".join(entry.describe() for entry in unused)
            print(f"warning: {len(unused)} --accept entr{'y' if len(unused) == 1 else 'ies'} matched no change and can be removed: {described}", file=sys.stderr)
        if watchlist is not None:
            watched, unmatched = watched_field_ids(watchlist, baseline, current)
            if unmatched:
                print(f"warning: --watch entries match no field in either snapshot: {', '.join(unmatched)}", file=sys.stderr)
            changes, accepted = only_watched(changes, watched), only_watched(accepted, watched)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        # Keep stdout reserved for the report so `--format json` stays parseable.
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(RENDERERS[args.format](changes, accepted))
    return 2 if any(change.severity in FAIL_ON[args.fail_on] for change in changes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
