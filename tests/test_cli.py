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
