import json
from pathlib import Path

import pytest

from jira_field_drift.cli import main
from jira_field_drift.snapshot import read_snapshot


EXAMPLES = Path(__file__).parents[1] / "examples"


def test_check_returns_nonzero_for_breaking_drift(capsys) -> None:
    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json")])
    output = capsys.readouterr().out

    assert result == 2
    assert "BREAKING customfield_10001" in output
    assert "BREAKING customfield_10002: option removed: Legacy" in output
    assert "Summary: 2 breaking, 3 warning, 2 info" in output


def test_check_json_output(capsys) -> None:
    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--format", "json"])
    output = capsys.readouterr().out

    assert result == 2
    assert '"field_id": "customfield_10001"' in output


def test_check_reports_malformed_snapshot_without_traceback(tmp_path, capsys) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text('{"version": 1, "fields": [{"id": "customfield_1", "name": "Tier", "extra": 1}]}', encoding="utf-8")

    result = main(["check", str(broken), str(EXAMPLES / "current-fields.json")])
    captured = capsys.readouterr()

    assert result == 1
    assert captured.err.startswith("error: ")
    assert str(broken) in captured.err
    assert "unknown key(s): extra" in captured.err


def test_errors_go_to_stderr_so_json_output_stays_parseable(tmp_path, capsys) -> None:
    result = main(["check", str(tmp_path / "missing.json"), str(EXAMPLES / "current-fields.json"), "--format", "json"])
    captured = capsys.readouterr()

    assert result == 1
    assert captured.out == ""
    assert "missing.json" in captured.err


@pytest.mark.usefixtures("jira_env")
def test_snapshot_command_writes_the_fetched_fields(tmp_path, capsys, fake_jira) -> None:
    fake_jira.respond([{"id": "summary", "name": "Summary", "schema": {"type": "string"}}, {"id": "issuekey", "name": "Key"}])
    output = tmp_path / "jira-fields.json"

    result = main(["snapshot", "--output", str(output)])

    assert result == 0
    assert capsys.readouterr().out == f"Saved 2 fields to {output}\n"
    assert [field.id for field in read_snapshot(output)] == ["issuekey", "summary"]


def test_snapshot_command_reports_missing_configuration(tmp_path, capsys, monkeypatch, fake_jira) -> None:
    for name in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    output = tmp_path / "jira-fields.json"

    result = main(["snapshot", "--output", str(output)])
    captured = capsys.readouterr()

    assert result == 1
    assert captured.out == ""
    assert "missing required environment variable(s)" in captured.err
    assert not output.exists()


def test_check_json_output_is_valid_json_with_every_change(capsys) -> None:
    main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--format", "json"])

    payload = json.loads(capsys.readouterr().out)

    assert payload["summary"] == {"breaking": 2, "warning": 3, "info": 2, "total": 7, "accepted": 0}
    assert payload["accepted"] == []
    assert [change["kind"] for change in payload["changes"]] == [
        "field_added",
        "type_changed",
        "renamed",
        "option_removed",
        "option_added",
        "option_renamed",
        "option_disabled",
    ]
    assert payload["changes"][1] == {
        "severity": "breaking",
        "field_id": "customfield_10001",
        "message": "type changed from option to array",
        "kind": "type_changed",
        "field_name": "Customer tier",
        "before": "option",
        "after": "array",
        "context_id": None,
        "option_id": None,
    }
    assert payload["changes"][3] == {
        "severity": "breaking",
        "field_id": "customfield_10002",
        "message": "option removed: Legacy (context: Default Configuration Scheme for Data domain)",
        "kind": "option_removed",
        "field_name": "Data product",
        "before": "Legacy",
        "after": None,
        "context_id": "10201",
        "option_id": "10112",
    }


def test_check_json_output_for_no_drift_has_zero_counts(capsys) -> None:
    baseline = str(EXAMPLES / "baseline-fields.json")

    assert main(["check", baseline, baseline, "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"summary": {"breaking": 0, "warning": 0, "info": 0, "total": 0, "accepted": 0}, "changes": [], "accepted": []}


def test_check_without_drift_exits_zero(capsys) -> None:
    baseline = str(EXAMPLES / "baseline-fields.json")

    assert main(["check", baseline, baseline]) == 0
    assert capsys.readouterr().out == "Summary: 0 breaking, 0 warning, 0 info\n"


def write_snapshot_file(path: Path, fields: list) -> Path:
    path.write_text(json.dumps({"version": 1, "fields": fields}), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("fail_on", "expected"),
    [(None, 0), ("breaking", 0), ("warning", 2)],
)
def test_fail_on_controls_whether_warnings_fail_the_check(tmp_path, capsys, fail_on, expected) -> None:
    baseline = write_snapshot_file(tmp_path / "baseline.json", [{"id": "customfield_1", "name": "Data domain"}])
    current = write_snapshot_file(tmp_path / "current.json", [{"id": "customfield_1", "name": "Data product"}, {"id": "customfield_2", "name": "New"}])
    options = [] if fail_on is None else ["--fail-on", fail_on]

    assert main(["check", str(baseline), str(current), *options]) == expected
    assert "Summary: 0 breaking, 1 warning, 1 info" in capsys.readouterr().out


def test_fail_on_warning_still_fails_on_breaking_drift(capsys) -> None:
    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--fail-on", "warning"])

    assert result == 2


def test_fail_on_ignores_informational_drift(tmp_path, capsys) -> None:
    baseline = write_snapshot_file(tmp_path / "baseline.json", [])
    current = write_snapshot_file(tmp_path / "current.json", [{"id": "customfield_2", "name": "New"}])

    assert main(["check", str(baseline), str(current), "--fail-on", "warning"]) == 0


def test_check_markdown_output(capsys) -> None:
    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--format", "markdown"])
    output = capsys.readouterr().out

    assert result == 2
    assert output.startswith("### Jira field drift: 2 breaking, 3 warning, 2 info\n")
    assert "| **Breaking** | `customfield_10001` Customer tier | type changed from option to array |" in output


@pytest.mark.parametrize("argv", [[], ["check"], ["check", "baseline.json"], ["check", "a.json", "b.json", "--format", "xml"], ["--bogus"]])
def test_usage_errors_exit_1_so_they_are_not_mistaken_for_drift(capsys, argv) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)

    assert exit_info.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error:" in captured.err


def test_help_still_exits_0(capsys) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["check", "--help"])

    assert exit_info.value.code == 0
    assert "--fail-on" in capsys.readouterr().out


LIVE_FIELDS = [
    {"id": "customfield_10001", "key": "customfield_10001", "name": "Customer tier", "isLocked": False, "schema": {"type": "option", "custom": "com.atlassian.jira.plugin.system.customfieldtypes:select", "customId": 10001}},
    {"id": "customfield_10002", "key": "customfield_10002", "name": "Data product", "isLocked": False, "schema": {"type": "option", "custom": "com.atlassian.jira.plugin.system.customfieldtypes:select", "customId": 10002}},
]


@pytest.mark.usefixtures("jira_env")
def test_check_live_compares_the_baseline_with_jira_without_writing_files(tmp_path, monkeypatch, capsys, fake_jira) -> None:
    monkeypatch.chdir(tmp_path)
    select = "com.atlassian.jira.plugin.system.customfieldtypes:select"
    baseline = write_snapshot_file(
        tmp_path / "baseline.json",
        [
            {"id": "customfield_10001", "name": "Customer tier", "schema_type": "option", "schema_custom": select},
            {"id": "customfield_10002", "name": "Data domain", "schema_type": "option", "schema_custom": select},
        ],
    )
    fake_jira.respond(LIVE_FIELDS)

    result = main(["check", str(baseline), "--live", "--fail-on", "warning"])

    assert result == 2
    assert capsys.readouterr().out.splitlines() == [
        "WARNING  customfield_10002: renamed from Data domain to Data product",
        "Summary: 0 breaking, 1 warning, 0 info",
    ]
    assert fake_jira.paths == ["/rest/api/3/field"], "contexts are not fetched for a baseline without them"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["baseline.json"]


@pytest.mark.usefixtures("jira_env")
def test_check_live_fetches_contexts_when_the_baseline_has_them(capsys, fake_jira) -> None:
    fake_jira.respond(LIVE_FIELDS)
    fake_jira.route("/rest/api/3/field/customfield_10001/context?startAt=0&maxResults=100", {"isLast": True, "values": [{"id": "10200", "name": "Default Configuration Scheme for Customer tier"}]})
    fake_jira.route(
        "/rest/api/3/field/customfield_10001/context/10200/option?startAt=0&maxResults=100",
        {"isLast": True, "values": [{"id": "10100", "value": "Gold"}, {"id": "10101", "value": "Silver"}]},
    )
    fake_jira.route("/rest/api/3/field/customfield_10002/context?startAt=0&maxResults=100", {"isLast": True, "values": [{"id": "10201", "name": "Default Configuration Scheme for Data domain"}]})
    fake_jira.route(
        "/rest/api/3/field/customfield_10002/context/10201/option?startAt=0&maxResults=100",
        {"isLast": True, "values": [{"id": "10110", "value": "Finance"}, {"id": "10111", "value": "Sales"}, {"id": "10112", "value": "Legacy"}, {"id": "10113", "value": "Operations"}]},
    )

    result = main(["check", str(EXAMPLES / "baseline-fields.json"), "--live"])

    assert result == 2
    assert capsys.readouterr().out.splitlines() == [
        "BREAKING customfield_10001: option removed: Bronze (context: Default Configuration Scheme for Customer tier)",
        "WARNING  customfield_10002: renamed from Data domain to Data product",
        "Summary: 1 breaking, 1 warning, 0 info",
    ]


@pytest.mark.parametrize("argv", [["check", "baseline.json"], ["check", "baseline.json", "current.json", "--live"]])
def test_check_requires_exactly_one_of_current_and_live(capsys, argv) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)

    assert exit_info.value.code == 1
    assert "check needs either a current snapshot or --live, but not both" in capsys.readouterr().err


def test_check_live_reports_missing_configuration(monkeypatch, capsys, fake_jira) -> None:
    for name in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)

    assert main(["check", str(EXAMPLES / "baseline-fields.json"), "--live"]) == 1
    assert "missing required environment variable(s)" in capsys.readouterr().err


def test_check_live_reads_the_baseline_before_calling_jira(tmp_path, capsys, fake_jira) -> None:
    assert main(["check", str(tmp_path / "missing.json"), "--live"]) == 1
    assert fake_jira.requests == []


def test_check_watch_limits_the_report_and_exit_code(tmp_path, capsys) -> None:
    watchlist = tmp_path / "watch.txt"
    watchlist.write_text("Risk score\ncustomfield_10002\n", encoding="utf-8")

    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--watch", str(watchlist)])
    captured = capsys.readouterr()

    assert result == 2, "the removed Legacy option of customfield_10002 is still breaking"
    assert "customfield_10001" not in captured.out
    assert "INFO     customfield_10003: added: Risk score" in captured.out
    assert "Summary: 1 breaking, 3 warning, 2 info" in captured.out
    assert captured.err == ""


def test_check_watch_passes_when_only_unwatched_fields_break(tmp_path, capsys) -> None:
    watchlist = tmp_path / "watch.txt"
    watchlist.write_text("Risk score\nStory points\n", encoding="utf-8")

    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--watch", str(watchlist), "--format", "json"])
    captured = capsys.readouterr()

    assert result == 0
    assert json.loads(captured.out)["summary"] == {"breaking": 0, "warning": 0, "info": 1, "total": 1, "accepted": 0}
    assert captured.err == "warning: --watch entries match no field in either snapshot: Story points\n"


def test_check_watch_reports_unreadable_watchlists(tmp_path, capsys) -> None:
    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--watch", str(tmp_path / "missing.txt")])

    assert result == 1
    assert "missing.txt" in capsys.readouterr().err


def test_check_accept_suppresses_reviewed_changes(capsys) -> None:
    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--accept", str(EXAMPLES / "accepted-drift.json")])
    captured = capsys.readouterr()

    assert result == 2, "the type change of customfield_10001 has not been accepted"
    assert "renamed from Data domain" not in captured.out
    assert "option removed: Legacy" not in captured.out
    assert captured.out.endswith("Summary: 1 breaking, 2 warning, 2 info\nAccepted: 2 reviewed changes not shown\n")
    assert captured.err == ""


def test_check_accept_lets_a_fully_reviewed_check_pass(tmp_path, capsys) -> None:
    accepted = tmp_path / "accepted.json"
    accepted.write_text(json.dumps({"accepted": [{"field_id": "customfield_10001", "kind": "type_changed", "before": "option", "after": "array"}, {"field_id": "customfield_10002", "kind": "option_removed", "option_id": "10112"}]}), encoding="utf-8")

    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--accept", str(accepted), "--format", "json"])
    payload = json.loads(capsys.readouterr().out)

    assert result == 0
    assert payload["summary"] == {"breaking": 0, "warning": 3, "info": 2, "total": 5, "accepted": 2}
    assert [(change["field_id"], change["kind"]) for change in payload["accepted"]] == [("customfield_10001", "type_changed"), ("customfield_10002", "option_removed")]


def test_check_accept_does_not_hide_a_different_change_of_the_same_kind(tmp_path, capsys) -> None:
    accepted = tmp_path / "accepted.json"
    accepted.write_text(json.dumps({"accepted": [{"field_id": "customfield_10001", "kind": "type_changed", "after": "string"}]}), encoding="utf-8")

    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--accept", str(accepted)])
    captured = capsys.readouterr()

    assert result == 2
    assert "BREAKING customfield_10001: type changed from option to array" in captured.out
    assert captured.err == "warning: 1 --accept entry matched no change and can be removed: customfield_10001 type_changed\n"


def test_check_accept_and_watch_combine(tmp_path, capsys) -> None:
    watchlist = tmp_path / "watch.txt"
    watchlist.write_text("Customer tier\n", encoding="utf-8")

    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--watch", str(watchlist), "--accept", str(EXAMPLES / "accepted-drift.json")])
    captured = capsys.readouterr()

    assert result == 2
    assert captured.out == "BREAKING customfield_10001: type changed from option to array\nSummary: 1 breaking, 0 warning, 0 info\n"
    assert captured.err == "", "entries for unwatched fields still matched a change, so they are not stale"


def test_check_accept_reports_malformed_files(tmp_path, capsys) -> None:
    accepted = tmp_path / "accepted.json"
    accepted.write_text(json.dumps({"accepted": [{"field_id": "customfield_10001", "kind": "retyped"}]}), encoding="utf-8")

    assert main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--accept", str(accepted)]) == 1
    assert f"{accepted}: accepted[0]: 'kind' must be one of:" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["BASELINE", "--fail-on", "warning", "CURRENT"],
        ["--format", "json", "BASELINE", "CURRENT", "--fail-on", "warning"],
        ["BASELINE", "--format", "json", "--fail-on", "warning", "CURRENT"],
    ],
)
def test_check_accepts_options_anywhere_between_the_snapshots(capsys, argv) -> None:
    paths = {"BASELINE": str(EXAMPLES / "baseline-fields.json"), "CURRENT": str(EXAMPLES / "current-fields.json")}

    assert main(["check", *(paths.get(item, item) for item in argv)]) == 2
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["check", "a.json", "b.json", "c.json"], "unrecognized arguments: c.json"),
        (["check", "a.json", "--bogus", "b.json"], "unrecognized arguments: --bogus"),
        (["check", "a.json", "--live", "b.json"], "check needs either a current snapshot or --live, but not both"),
        (["snapshot", "--output", "x.json", "extra"], "unrecognized arguments: extra"),
    ],
)
def test_check_rejects_extra_arguments_with_the_command_usage(capsys, argv, expected) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)

    assert exit_info.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith(f"usage: jira-field-drift {argv[0]} ")
    assert expected in err
