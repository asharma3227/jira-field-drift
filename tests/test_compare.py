import pytest

from jira_field_drift.compare import Severity, compare_fields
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
