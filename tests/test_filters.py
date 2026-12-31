import json
from pathlib import Path

import pytest

from jira_field_drift.compare import Change, ChangeKind, Severity, compare_fields
from jira_field_drift.filters import AcceptedChange, only_watched, read_accepted, read_watchlist, split_accepted, watched_field_ids
from jira_field_drift.models import Field


BASELINE = [Field(id="customfield_1", name="Tier"), Field(id="customfield_2", name="Data domain"), Field(id="customfield_3", name="Legacy")]
CURRENT = [Field(id="customfield_1", name="Customer tier"), Field(id="customfield_2", name="Data product"), Field(id="customfield_4", name="Risk")]


def test_read_watchlist_skips_blank_lines_and_comments(tmp_path: Path) -> None:
    path = tmp_path / "watch.txt"
    path.write_text("# fields used by the warehouse\ncustomfield_1\n\n  Data product  \n  # indented comment\nTicket #\n", encoding="utf-8")

    assert read_watchlist(path) == ["customfield_1", "Data product", "Ticket #"]


@pytest.mark.parametrize("content", ["", "\n  \n# only comments\n"])
def test_read_watchlist_rejects_lists_without_fields(tmp_path: Path, content: str) -> None:
    path = tmp_path / "watch.txt"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match="watchlist does not list any fields"):
        read_watchlist(path)


def test_read_watchlist_rejects_binary_files(tmp_path: Path) -> None:
    path = tmp_path / "watch.txt"
    path.write_bytes(b"\xff\xfe")

    with pytest.raises(ValueError, match="watchlist is not valid UTF-8"):
        read_watchlist(path)


def test_entries_match_ids_and_names_from_either_snapshot_ignoring_case() -> None:
    watched, unmatched = watched_field_ids(["customfield_3", "TIER", "data product", "Risk", "Story points"], BASELINE, CURRENT)

    assert watched == {"customfield_1", "customfield_2", "customfield_3", "customfield_4"}
    assert unmatched == ["Story points"]


def test_field_ids_match_exactly() -> None:
    watched, unmatched = watched_field_ids(["CUSTOMFIELD_1"], BASELINE, CURRENT)

    assert watched == set()
    assert unmatched == ["CUSTOMFIELD_1"]


def test_only_watched_keeps_changes_to_watched_fields() -> None:
    changes = compare_fields(BASELINE, CURRENT)

    kept = only_watched(changes, {"customfield_2", "customfield_3"})

    assert [(change.field_id, change.message) for change in kept] == [
        ("customfield_3", "removed: Legacy"),
        ("customfield_2", "renamed from Data domain to Data product"),
    ]


def write_accepted(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / "accepted.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_read_accepted_parses_criteria_and_reason(tmp_path: Path) -> None:
    path = write_accepted(
        tmp_path,
        {"accepted": [{"field_id": "customfield_1", "kind": "renamed", "after": "Customer tier", "reason": "DATA-123"}, {"field_id": "customfield_2", "kind": "option_disabled", "context_id": "10200", "option_id": "10100", "after": True}]},
    )

    assert read_accepted(path) == [
        AcceptedChange((("field_id", "customfield_1"), ("kind", "renamed"), ("after", "Customer tier")), "DATA-123"),
        AcceptedChange((("field_id", "customfield_2"), ("kind", "option_disabled"), ("context_id", "10200"), ("option_id", "10100"), ("after", True))),
    ]


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ([], "expected an object with an 'accepted' array"),
        ({"accepted": {}}, "expected an object with an 'accepted' array"),
        ({"accepted": ["customfield_1"]}, "accepted[0]: expected an object, got string"),
        ({"accepted": [{"kind": "renamed"}]}, "accepted[0]: 'field_id' must be a non-empty string"),
        ({"accepted": [{"field_id": "customfield_1"}]}, "accepted[0]: 'kind' must be one of: context_added, "),
        ({"accepted": [{"field_id": "customfield_1", "kind": ["renamed"]}]}, "accepted[0]: 'kind' must be one of: context_added, "),
        ({"accepted": [{"field_id": "customfield_1", "kind": {"renamed": True}}]}, "accepted[0]: 'kind' must be one of: context_added, "),
        ({"accepted": [{"field_id": "customfield_1", "kind": "renamed", "severity": "info"}]}, "accepted[0]: unknown key(s): severity"),
        ({"accepted": [{"field_id": "customfield_1", "kind": "option_removed", "option_id": 10100}]}, "accepted[0]: 'option_id' must be a string or null"),
        ({"accepted": [{"field_id": "customfield_1", "kind": "renamed", "after": ["a"]}]}, "accepted[0]: 'after' must be a string, boolean or null, got array"),
        ({"accepted": [{"field_id": "customfield_1", "kind": "renamed", "reason": 1}]}, "accepted[0]: 'reason' must be a string"),
    ],
)
def test_read_accepted_rejects_malformed_files(tmp_path: Path, payload: object, expected: str) -> None:
    path = write_accepted(tmp_path, payload)

    with pytest.raises(ValueError) as error:
        read_accepted(path)

    assert str(error.value).startswith(f"{path}: ")
    assert expected in str(error.value)


@pytest.mark.parametrize(("content", "expected"), [(b"{", "not valid JSON"), (b"\xff", "not valid UTF-8")])
def test_read_accepted_rejects_unreadable_files(tmp_path: Path, content: bytes, expected: str) -> None:
    path = tmp_path / "accepted.json"
    path.write_bytes(content)

    with pytest.raises(ValueError, match=expected):
        read_accepted(path)


RENAME = Change(Severity.WARNING, "customfield_1", "renamed from Tier to Customer tier", ChangeKind.RENAMED, "Customer tier", "Tier", "Customer tier")
REMOVED_OPTION = Change(Severity.BREAKING, "customfield_2", "option removed: Legacy", ChangeKind.OPTION_REMOVED, "Domain", "Legacy", None, "10200", "10112")


def test_split_accepted_matches_every_given_criterion() -> None:
    entries = [
        AcceptedChange((("field_id", "customfield_1"), ("kind", "renamed"), ("after", "Customer tier"))),
        AcceptedChange((("field_id", "customfield_2"), ("kind", "option_removed"), ("option_id", "10999"))),
        AcceptedChange((("field_id", "customfield_2"), ("kind", "option_removed"), ("after", None))),
    ]

    remaining, accepted, unused = split_accepted([RENAME, REMOVED_OPTION], entries)

    assert remaining == []
    assert accepted == [RENAME, REMOVED_OPTION]
    assert unused == [entries[1]]
    assert unused[0].describe() == "customfield_2 option_removed 10999"


def test_split_accepted_keeps_changes_that_differ_from_the_reviewed_one() -> None:
    entry = AcceptedChange((("field_id", "customfield_1"), ("kind", "renamed"), ("after", "Tier (old)")))

    remaining, accepted, unused = split_accepted([RENAME], [entry])

    assert (remaining, accepted, unused) == ([RENAME], [], [entry])


def test_null_context_and_option_ids_match_field_level_changes(tmp_path: Path) -> None:
    """Entries copied from the JSON report carry "context_id": null for field-level changes."""
    path = write_accepted(tmp_path, {"accepted": [{"field_id": "customfield_1", "kind": "renamed", "context_id": None, "option_id": None, "after": "Customer tier"}]})

    remaining, accepted, unused = split_accepted([RENAME, REMOVED_OPTION], read_accepted(path))

    assert (remaining, accepted, unused) == ([REMOVED_OPTION], [RENAME], [])
