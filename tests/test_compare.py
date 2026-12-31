import pytest

from jira_field_drift.compare import Change, ChangeKind, Severity, compare_fields
from jira_field_drift.models import Field


def field(field_id: str, name: str, kind: str = "option", custom: str = "select") -> Field:
    return Field(id=field_id, name=name, schema_type=kind, schema_custom=custom)


def test_identifies_type_rename_addition_and_removal() -> None:
    baseline = [field("customfield_1", "Tier"), field("customfield_2", "Legacy")]
    current = [field("customfield_1", "Customer tier", "array", "multiselect"), field("customfield_3", "Risk", "number", "float")]

    changes = compare_fields(baseline, current)

    assert [(change.severity, change.field_id) for change in changes] == [
        (Severity.BREAKING, "customfield_2"),
        (Severity.INFO, "customfield_3"),
        (Severity.BREAKING, "customfield_1"),
        (Severity.WARNING, "customfield_1"),
    ]


def test_uses_field_id_as_the_identity() -> None:
    changes = compare_fields([field("customfield_1", "Tier")], [field("customfield_1", "Tier")])
    assert changes == []


@pytest.mark.parametrize("side", ["baseline", "current"])
def test_rejects_duplicate_field_ids_instead_of_collapsing_them(side: str) -> None:
    unique = [field("customfield_1", "Tier")]
    duplicated = [field("customfield_1", "Tier"), field("customfield_1", "Tier", "array", "multiselect")]
    baseline, current = (duplicated, unique) if side == "baseline" else (unique, duplicated)

    with pytest.raises(ValueError, match=f"{side} contains duplicate field id\\(s\\): customfield_1"):
        compare_fields(baseline, current)


def test_reports_custom_type_changes_when_the_json_type_is_unchanged() -> None:
    changes = compare_fields([field("customfield_1", "Tier", "option", "select")], [field("customfield_1", "Tier", "option", "radiobuttons")])

    assert [(change.severity, change.message) for change in changes] == [
        (Severity.BREAKING, "custom type changed from select to radiobuttons"),
    ]


def test_reports_only_the_type_change_when_both_type_and_custom_type_change() -> None:
    changes = compare_fields([field("customfield_1", "Tier", "option", "select")], [field("customfield_1", "Tier", "array", "multiselect")])

    assert [change.message for change in changes] == ["type changed from option to array"]


def test_describes_missing_schema_values() -> None:
    changes = compare_fields([Field(id="customfield_1", name="Tier")], [Field(id="customfield_1", name="Tier", schema_type="string", schema_custom="textfield")])

    assert [change.message for change in changes] == ["type changed from unknown to string"]
    changes = compare_fields([Field(id="customfield_1", name="Tier", schema_type="string", schema_custom="textfield")], [Field(id="customfield_1", name="Tier", schema_type="string")])
    assert [change.message for change in changes] == ["custom type changed from textfield to none"]


def test_changes_carry_kind_name_and_compared_values() -> None:
    baseline = [field("customfield_1", "Tier", "option", "select"), field("customfield_2", "Legacy"), field("customfield_4", "Domain", "string", "textfield")]
    current = [field("customfield_1", "Customer tier", "option", "radiobuttons"), field("customfield_3", "Risk", "number", "float"), field("customfield_4", "Domain", "number", "float")]

    changes = compare_fields(baseline, current)

    assert changes == [
        Change(Severity.BREAKING, "customfield_2", "removed: Legacy", ChangeKind.FIELD_REMOVED, "Legacy", before="Legacy"),
        Change(Severity.INFO, "customfield_3", "added: Risk", ChangeKind.FIELD_ADDED, "Risk", after="Risk"),
        Change(Severity.BREAKING, "customfield_1", "custom type changed from select to radiobuttons", ChangeKind.CUSTOM_TYPE_CHANGED, "Customer tier", "select", "radiobuttons"),
        Change(Severity.WARNING, "customfield_1", "renamed from Tier to Customer tier", ChangeKind.RENAMED, "Customer tier", "Tier", "Customer tier"),
        Change(Severity.BREAKING, "customfield_4", "type changed from string to number", ChangeKind.TYPE_CHANGED, "Domain", "string", "number"),
    ]
