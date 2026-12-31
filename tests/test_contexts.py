"""Fetching custom field contexts and select-list options from Jira."""

from __future__ import annotations

import io
import re
from email.message import Message
from urllib.error import HTTPError

import pytest

from jira_field_drift.cli import main
from jira_field_drift.models import Field, FieldContext, FieldOption
from jira_field_drift.snapshot import fetch_jira_fields_from_environment, read_snapshot

SELECT = "com.atlassian.jira.plugin.system.customfieldtypes:select"
CASCADING = "com.atlassian.jira.plugin.system.customfieldtypes:cascadingselect"
FLOAT = "com.atlassian.jira.plugin.system.customfieldtypes:float"

FIELDS = [
    {"id": "summary", "name": "Summary", "schema": {"type": "string", "system": "summary"}},
    {"id": "customfield_1", "name": "Tier", "schema": {"type": "option", "custom": SELECT, "customId": 1}},
    {"id": "customfield_2", "name": "Region", "schema": {"type": "option-with-child", "custom": CASCADING, "customId": 2}},
    {"id": "customfield_3", "name": "Risk", "schema": {"type": "number", "custom": FLOAT, "customId": 3}},
]


def page(values: list, *, start_at: int = 0, is_last: bool | None = True, total: int | None = None) -> dict:
    result: dict = {"startAt": start_at, "maxResults": 100, "values": values}
    if is_last is not None:
        result["isLast"] = is_last
    if total is not None:
        result["total"] = total
    return result


def contexts_path(field_id: str, start_at: int = 0) -> str:
    return f"/rest/api/3/field/{field_id}/context?startAt={start_at}&maxResults=100"


def options_path(field_id: str, context_id: str, start_at: int = 0) -> str:
    return f"/rest/api/3/field/{field_id}/context/{context_id}/option?startAt={start_at}&maxResults=100"


def http_error(code: int) -> HTTPError:
    return HTTPError("https://your-site.atlassian.net/", code, "error", Message(), io.BytesIO(b""))


def test_option_and_context_from_jira_mapping() -> None:
    assert FieldOption.from_jira({"id": 10101, "value": "France", "optionId": "10100"}) == FieldOption("10101", "France", False, "10100")
    assert FieldOption.from_jira({"id": "10100", "value": "EMEA", "disabled": True, "optionId": ""}) == FieldOption("10100", "EMEA", True, None)
    context = FieldContext.from_jira({"id": 10200, "name": "Default", "isGlobalContext": True}, [FieldOption("2", "B"), FieldOption("1", "A")])
    assert context == FieldContext("10200", "Default", (FieldOption("1", "A"), FieldOption("2", "B")))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("10100", "expected an object, got string"), ({"value": "EMEA"}, "missing 'id'"), ({"id": "1", "value": None}, "'value' must be a string"), ({"id": "1", "value": "A", "disabled": "yes"}, "'disabled' must be a boolean")],
)
def test_option_from_jira_rejects_malformed_entries(raw: object, expected: str) -> None:
    with pytest.raises(ValueError, match=re.escape(expected)):
        FieldOption.from_jira(raw)


@pytest.mark.usefixtures("jira_env")
def test_fetch_captures_paginated_contexts_and_options(fake_jira) -> None:
    fake_jira.respond(FIELDS)
    fake_jira.route(contexts_path("customfield_1"), page([{"id": "10200", "name": "Default"}]))
    fake_jira.route(options_path("customfield_1", "10200"), page([{"id": "10100", "value": "Gold"}], is_last=False))
    fake_jira.route(options_path("customfield_1", "10200", 1), page([{"id": "10101", "value": "Silver", "disabled": True}], start_at=1))
    fake_jira.route(contexts_path("customfield_2"), page([{"id": "10201", "name": "Default"}], is_last=False))
    fake_jira.route(contexts_path("customfield_2", 1), page([{"id": "10202", "name": "Support projects"}], start_at=1))
    fake_jira.route(options_path("customfield_2", "10201"), page([{"id": "10110", "value": "EMEA"}, {"id": "10111", "value": "France", "optionId": "10110"}]))
    fake_jira.route(options_path("customfield_2", "10202"), page([]))
    fake_jira.route(contexts_path("customfield_3"), page([{"id": "10203", "name": "Default"}]))

    fields = {field.id: field for field in fetch_jira_fields_from_environment(include_options=True)}

    assert fields["summary"].contexts is None, "system fields have no contexts"
    assert fields["customfield_1"].contexts == (FieldContext("10200", "Default", (FieldOption("10100", "Gold"), FieldOption("10101", "Silver", disabled=True))),)
    assert fields["customfield_2"].contexts == (
        FieldContext("10201", "Default", (FieldOption("10110", "EMEA"), FieldOption("10111", "France", parent_id="10110"))),
        FieldContext("10202", "Support projects", ()),
    )
    assert fields["customfield_3"].contexts == (FieldContext("10203", "Default", ()),)
    assert not any("customfield_3/context/10203/option" in path for path in fake_jira.paths), "number fields have no options to fetch"


@pytest.mark.usefixtures("jira_env")
def test_fetch_skips_contexts_unless_requested(fake_jira) -> None:
    fake_jira.respond(FIELDS)

    fields = fetch_jira_fields_from_environment()

    assert all(field.contexts is None for field in fields)
    assert fake_jira.paths == ["/rest/api/3/field"]


@pytest.mark.usefixtures("jira_env")
def test_fields_without_a_context_api_are_recorded_as_not_captured(fake_jira) -> None:
    fake_jira.respond(FIELDS[:2] + FIELDS[3:])
    fake_jira.route(contexts_path("customfield_1"), error=http_error(404))
    fake_jira.route(contexts_path("customfield_3"), page([]))

    fields = {field.id: field for field in fetch_jira_fields_from_environment(include_options=True)}

    assert fields["customfield_1"].contexts is None
    assert fields["customfield_3"].contexts == ()


@pytest.mark.usefixtures("jira_env")
def test_fetch_explains_the_permission_needed_for_contexts(fake_jira) -> None:
    fake_jira.respond(FIELDS[:2])
    fake_jira.route(contexts_path("customfield_1"), error=http_error(403))

    with pytest.raises(RuntimeError, match="HTTP 403.*requires the Administer Jira global permission") as error:
        fetch_jira_fields_from_environment(include_options=True)
    assert getattr(error.value, "status", None) == 403


@pytest.mark.usefixtures("jira_env")
def test_other_context_errors_are_not_swallowed(fake_jira) -> None:
    fake_jira.respond(FIELDS[:2])
    fake_jira.route(contexts_path("customfield_1"), error=http_error(400))

    with pytest.raises(RuntimeError, match=re.escape("Jira returned HTTP 400 for /rest/api/3/field/customfield_1/context?startAt=0&maxResults=100")):
        fetch_jira_fields_from_environment(include_options=True)


@pytest.mark.usefixtures("jira_env")
def test_pagination_falls_back_to_total_and_stops_on_empty_pages(fake_jira) -> None:
    fake_jira.respond([FIELDS[3], {**FIELDS[3], "id": "customfield_4"}])
    fake_jira.route(contexts_path("customfield_3"), page([{"id": "1", "name": "A"}], is_last=None, total=2))
    fake_jira.route(contexts_path("customfield_3", 1), page([{"id": "2", "name": "B"}], start_at=1, is_last=None, total=2))
    fake_jira.route(contexts_path("customfield_4"), page([], is_last=False))

    fields = fetch_jira_fields_from_environment(include_options=True)

    assert [context.id for context in fields[0].contexts] == ["1", "2"]
    assert fields[1].contexts == ()


@pytest.mark.usefixtures("jira_env")
@pytest.mark.parametrize(
    ("routes", "expected"),
    [
        ({contexts_path("customfield_1"): [{"id": "10200"}]}, "unexpected page for /rest/api/3/field/customfield_1/context: expected an object with a 'values' array"),
        ({contexts_path("customfield_1"): page([{"name": "No id"}])}, "unexpected context at index 0 of /rest/api/3/field/customfield_1/context: missing 'id'"),
        (
            {contexts_path("customfield_1"): page([{"id": "10200", "name": "Default"}]), options_path("customfield_1", "10200"): page([{"id": "1"}])},
            "unexpected option at index 0 of /rest/api/3/field/customfield_1/context/10200/option: 'value' must be a string",
        ),
    ],
)
def test_fetch_rejects_malformed_context_responses(fake_jira, routes: dict, expected: str) -> None:
    fake_jira.respond(FIELDS[:2])
    for path, payload in routes.items():
        fake_jira.route(path, payload)

    with pytest.raises(RuntimeError, match=re.escape(expected)):
        fetch_jira_fields_from_environment(include_options=True)


@pytest.mark.usefixtures("jira_env")
def test_snapshot_command_with_options_writes_a_comparable_snapshot(tmp_path, capsys, fake_jira) -> None:
    fake_jira.respond(FIELDS[:2])
    fake_jira.route(contexts_path("customfield_1"), page([{"id": "10200", "name": "Default"}]))
    fake_jira.route(options_path("customfield_1", "10200"), page([{"id": "10100", "value": "Gold"}]))
    output = tmp_path / "jira-fields.json"

    assert main(["snapshot", "--output", str(output), "--include-options"]) == 0

    assert capsys.readouterr().out == f"Saved 2 fields to {output}, with contexts for 1 custom field\n"
    tier = {field.id: field for field in read_snapshot(output)}["customfield_1"]
    assert tier == Field(id="customfield_1", name="Tier", schema_type="option", schema_custom=SELECT, schema_custom_id=1, contexts=(FieldContext("10200", "Default", (FieldOption("10100", "Gold"),)),))


@pytest.mark.usefixtures("jira_env")
def test_a_context_that_disappears_before_its_options_are_read_is_not_captured(fake_jira) -> None:
    fake_jira.respond(FIELDS[:3])
    fake_jira.route(contexts_path("customfield_1"), page([{"id": "10200", "name": "Default"}]))
    fake_jira.route(options_path("customfield_1", "10200"), error=http_error(404))
    fake_jira.route(contexts_path("customfield_2"), page([{"id": "10201", "name": "Default"}]))
    fake_jira.route(options_path("customfield_2", "10201"), page([{"id": "10110", "value": "EMEA"}]))

    fields = {field.id: field for field in fetch_jira_fields_from_environment(include_options=True)}

    assert fields["customfield_1"].contexts is None, "recording no options would look like every option was removed"
    assert fields["customfield_2"].contexts == (FieldContext("10201", "Default", (FieldOption("10110", "EMEA"),)),)


@pytest.mark.usefixtures("jira_env")
def test_option_permission_errors_explain_the_permission_needed(fake_jira) -> None:
    fake_jira.respond(FIELDS[:2])
    fake_jira.route(contexts_path("customfield_1"), page([{"id": "10200", "name": "Default"}]))
    fake_jira.route(options_path("customfield_1", "10200"), error=http_error(403))

    with pytest.raises(RuntimeError, match=r"/context/10200/option.*HTTP 403.*requires the Administer Jira global permission"):
        fetch_jira_fields_from_environment(include_options=True)
