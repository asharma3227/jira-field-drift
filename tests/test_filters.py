from pathlib import Path

import pytest

from jira_field_drift.compare import compare_fields
from jira_field_drift.filters import only_watched, read_watchlist, watched_field_ids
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
