import pytest

from jira_field_drift.compare import Change, ChangeKind, Severity, compare_fields
from jira_field_drift.models import Field, FieldContext, FieldOption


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


def test_reports_array_item_type_changes_as_breaking() -> None:
    baseline = [Field(id="customfield_1", name="Teams", schema_type="array", schema_custom="multiselect", schema_items="option")]
    current = [Field(id="customfield_1", name="Teams", schema_type="array", schema_custom="labels", schema_items="string")]

    changes = compare_fields(baseline, current)

    assert changes == [
        Change(Severity.BREAKING, "customfield_1", "array item type changed from option to string", ChangeKind.ITEM_TYPE_CHANGED, "Teams", "option", "string"),
    ]


def test_ignores_item_type_recorded_on_only_one_side() -> None:
    """A version 1 snapshot has no item types; that alone must not look like drift."""
    baseline = [Field(id="customfield_1", name="Teams", schema_type="array", schema_custom="multiselect")]
    current = [Field(id="customfield_1", name="Teams", schema_type="array", schema_custom="multiselect", schema_items="option")]

    assert compare_fields(baseline, current) == []


def test_reports_key_changes_as_warnings() -> None:
    changes = compare_fields([Field(id="customfield_1", name="Tier", key="customfield_1")], [Field(id="customfield_1", name="Tier", key="tier")])

    assert changes == [Change(Severity.WARNING, "customfield_1", "key changed from customfield_1 to tier", ChangeKind.KEY_CHANGED, "Tier", "customfield_1", "tier")]


@pytest.mark.parametrize(
    ("before", "after", "message"),
    [
        (False, True, "locked: Jira or an app now manages this field"),
        (True, False, "unlocked: administrators can now edit this field"),
    ],
)
def test_reports_lock_state_changes_as_informational(before: bool, after: bool, message: str) -> None:
    changes = compare_fields([Field(id="customfield_1", name="Tier", is_locked=before)], [Field(id="customfield_1", name="Tier", is_locked=after)])

    assert changes == [Change(Severity.INFO, "customfield_1", message, ChangeKind.LOCK_CHANGED, "Tier", before, after)]


def test_ignores_key_and_lock_state_missing_on_one_side() -> None:
    baseline = [Field(id="customfield_1", name="Tier")]
    current = [Field(id="customfield_1", name="Tier", key="customfield_1", is_locked=True)]

    assert compare_fields(baseline, current) == []


def with_contexts(*contexts: FieldContext, name: str = "Region") -> Field:
    return Field(id="customfield_1", name=name, schema_type="option", schema_custom="cascadingselect", contexts=contexts)


def context(*options: FieldOption, context_id: str = "10200", name: str = "Default context") -> FieldContext:
    return FieldContext(context_id, name, options)


EMEA = FieldOption("10100", "EMEA")
FRANCE = FieldOption("10101", "France", parent_id="10100")
APAC = FieldOption("10102", "APAC")


def test_reports_option_removals_additions_and_edits() -> None:
    baseline = [with_contexts(context(EMEA, FRANCE, APAC))]
    current = [with_contexts(context(FieldOption("10100", "Europe"), FieldOption("10101", "France", disabled=True, parent_id="10100"), FieldOption("10103", "AMER")))]

    changes = compare_fields(baseline, current)

    assert changes == [
        Change(Severity.BREAKING, "customfield_1", "option removed: APAC (context: Default context)", ChangeKind.OPTION_REMOVED, "Region", "APAC", None, "10200", "10102"),
        Change(Severity.INFO, "customfield_1", "option added: AMER (context: Default context)", ChangeKind.OPTION_ADDED, "Region", None, "AMER", "10200", "10103"),
        Change(Severity.WARNING, "customfield_1", "option renamed from EMEA to Europe (context: Default context)", ChangeKind.OPTION_RENAMED, "Region", "EMEA", "Europe", "10200", "10100"),
        Change(Severity.WARNING, "customfield_1", "option disabled: Europe / France (context: Default context)", ChangeKind.OPTION_DISABLED, "Region", False, True, "10200", "10101"),
    ]


def test_cascading_child_options_are_labelled_with_their_parent() -> None:
    changes = compare_fields([with_contexts(context(EMEA, FRANCE))], [with_contexts(context(EMEA))])

    assert [change.message for change in changes] == ["option removed: EMEA / France (context: Default context)"]


def test_reports_re_enabled_options_as_informational() -> None:
    changes = compare_fields([with_contexts(context(FieldOption("10100", "EMEA", disabled=True)))], [with_contexts(context(EMEA))])

    assert [(change.severity, change.kind, change.message) for change in changes] == [
        (Severity.INFO, ChangeKind.OPTION_ENABLED, "option enabled: EMEA (context: Default context)"),
    ]


def test_reports_context_removals_additions_and_renames() -> None:
    baseline = [with_contexts(context(EMEA), context(APAC, context_id="10201", name="Support projects"))]
    current = [with_contexts(context(EMEA, name="Global context"), context(context_id="10202", name="Sales projects"))]

    changes = compare_fields(baseline, current)

    assert [(change.severity, change.kind, change.message, change.context_id) for change in changes] == [
        (Severity.BREAKING, ChangeKind.CONTEXT_REMOVED, "context removed: Support projects", "10201"),
        (Severity.INFO, ChangeKind.CONTEXT_ADDED, "context added: Sales projects", "10202"),
        (Severity.INFO, ChangeKind.CONTEXT_RENAMED, "context renamed from Default context to Global context", "10200"),
    ]


def test_options_of_removed_contexts_are_not_reported_separately() -> None:
    changes = compare_fields([with_contexts(context(EMEA, APAC))], [with_contexts()])

    assert [change.kind for change in changes] == [ChangeKind.CONTEXT_REMOVED]


@pytest.mark.parametrize("side", ["baseline", "current"])
def test_contexts_captured_on_one_side_only_are_not_compared(side: str) -> None:
    captured, not_captured = with_contexts(context(EMEA)), Field(id="customfield_1", name="Region", schema_type="option", schema_custom="cascadingselect")
    baseline, current = (captured, not_captured) if side == "baseline" else (not_captured, captured)

    assert compare_fields([baseline], [current]) == []


def test_contexts_are_compared_alongside_field_level_changes() -> None:
    changes = compare_fields([with_contexts(context(EMEA, APAC))], [with_contexts(context(EMEA), name="Sales region")])

    assert [change.kind for change in changes] == [ChangeKind.RENAMED, ChangeKind.OPTION_REMOVED]
    assert changes[1].field_name == "Sales region"
