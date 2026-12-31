from jira_field_drift.compare import Change, ChangeKind, Severity
import json

from jira_field_drift.report import escape_markdown, render_json, render_markdown, render_text, summarize


CHANGES = [
    Change(Severity.INFO, "customfield_3", "added: Risk score", ChangeKind.FIELD_ADDED, "Risk score", after="Risk score"),
    Change(Severity.WARNING, "customfield_2", "renamed from Data domain to Data | product", ChangeKind.RENAMED, "Data | product", "Data domain", "Data | product"),
    Change(Severity.BREAKING, "customfield_1", "type changed from option to array", ChangeKind.TYPE_CHANGED, "Customer tier", "option", "array"),
]


def test_summarize_counts_every_severity() -> None:
    assert summarize(CHANGES[:1]) == {"breaking": 0, "warning": 0, "info": 1, "total": 1, "accepted": 0}
    assert summarize(CHANGES[:1], CHANGES[1:]) == {"breaking": 0, "warning": 0, "info": 1, "total": 1, "accepted": 2}


def test_reports_mention_accepted_changes() -> None:
    assert render_text(CHANGES[:1], CHANGES[2:]).splitlines()[-1] == "Accepted: 1 reviewed change not shown"
    assert render_markdown([], CHANGES[1:]).splitlines()[:4] == [
        "### Jira field drift: 0 breaking, 0 warning, 0 info",
        "",
        "_2 accepted changes not shown._",
        "",
    ]
    assert [change["field_id"] for change in json.loads(render_json(CHANGES[:1], CHANGES[1:]))["accepted"]] == ["customfield_2", "customfield_1"]


def test_render_text_keeps_comparison_order() -> None:
    assert render_text(CHANGES).splitlines() == [
        "INFO     customfield_3: added: Risk score",
        "WARNING  customfield_2: renamed from Data domain to Data | product",
        "BREAKING customfield_1: type changed from option to array",
        "Summary: 1 breaking, 1 warning, 1 info",
    ]


def test_render_markdown_lists_the_most_severe_changes_first() -> None:
    assert render_markdown(CHANGES).splitlines() == [
        "### Jira field drift: 1 breaking, 1 warning, 1 info",
        "",
        "| Severity | Field | Change |",
        "| --- | --- | --- |",
        "| **Breaking** | `customfield_1` Customer tier | type changed from option to array |",
        "| Warning | `customfield_2` Data \\| product | renamed from Data domain to Data \\| product |",
        "| Info | `customfield_3` Risk score | added: Risk score |",
    ]


def test_render_markdown_without_changes() -> None:
    assert render_markdown([]) == "### Jira field drift: 0 breaking, 0 warning, 0 info\n\nNo field drift detected."


def test_escape_markdown_neutralises_table_and_html_syntax() -> None:
    assert escape_markdown("<img src=x> *bold* `code` [link](x) a|b\\") == "\\<img src=x\\> \\*bold\\* \\`code\\` \\[link\\](x) a\\|b\\\\"
    assert escape_markdown("two\nlines") == "two lines"
