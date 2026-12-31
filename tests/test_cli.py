from pathlib import Path

from jira_field_drift.cli import main


EXAMPLES = Path(__file__).parents[1] / "examples"


def test_check_returns_nonzero_for_breaking_drift(capsys) -> None:
    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json")])
    output = capsys.readouterr().out

    assert result == 2
    assert "BREAKING customfield_10001" in output
    assert "Summary: 1 breaking, 1 warning, 1 info" in output


def test_check_json_output(capsys) -> None:
    result = main(["check", str(EXAMPLES / "baseline-fields.json"), str(EXAMPLES / "current-fields.json"), "--format", "json"])
    output = capsys.readouterr().out

    assert result == 2
    assert '"field_id": "customfield_10001"' in output


def test_check_reports_malformed_snapshot_without_traceback(tmp_path, capsys) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text('{"version": 1, "fields": [{"id": "customfield_1", "name": "Tier", "extra": 1}]}', encoding="utf-8")

    result = main(["check", str(broken), str(EXAMPLES / "current-fields.json")])
    output = capsys.readouterr().out

    assert result == 1
    assert output.startswith("error: ")
    assert str(broken) in output
    assert "unknown key(s): extra" in output
