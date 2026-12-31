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

    assert payload["summary"] == {"breaking": 2, "warning": 3, "info": 2, "total": 7}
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
    assert json.loads(capsys.readouterr().out) == {"summary": {"breaking": 0, "warning": 0, "info": 0, "total": 0}, "changes": []}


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
