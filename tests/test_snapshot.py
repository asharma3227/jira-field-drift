from __future__ import annotations

import base64
import http.client
import io
import socket
import json
import re
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import BaseHandler, Request
from urllib.response import addinfourl

import pytest

from jira_field_drift import snapshot
from jira_field_drift.models import Field, FieldContext, FieldOption
from jira_field_drift.snapshot import fetch_jira_fields_from_environment, parse_retry_after, read_snapshot, write_snapshot


VALID_FIELD = {"id": "customfield_1", "name": "Tier"}


def write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ([], "expected a JSON object, got array"),
        (None, "expected a JSON object, got null"),
        ({"fields": []}, "is not a supported jira-field-drift snapshot (version: null; supported: 1, 2)"),
        ({"version": 3, "fields": []}, "is not a supported jira-field-drift snapshot (version: 3; supported: 1, 2)"),
        ({"version": True, "fields": []}, "(version: true; supported: 1, 2)"),
        ({"version": "2", "fields": []}, '(version: "2"; supported: 1, 2)'),
        ({"version": 1}, "'fields' must be an array"),
        ({"version": 1, "fields": {"id": "customfield_1"}}, "'fields' must be an array"),
        ({"version": 1, "fields": ["customfield_1"]}, "fields[0]: expected an object, got string"),
        ({"version": 1, "fields": [10001]}, "fields[0]: expected an object, got number"),
        ({"version": 1, "fields": [VALID_FIELD, {"name": "No id"}]}, "fields[1]: 'id' must be a non-empty string"),
        ({"version": 1, "fields": [{"id": "", "name": "Empty id"}]}, "fields[0]: 'id' must be a non-empty string"),
        ({"version": 1, "fields": [{"id": 10001, "name": "Numeric id"}]}, "fields[0]: 'id' must be a non-empty string"),
        ({"version": 1, "fields": [{"id": "customfield_1"}]}, "fields[0]: 'name' must be a string"),
        ({"version": 1, "fields": [{**VALID_FIELD, "description": "x", "colour": "red"}]}, "fields[0]: unknown key(s): colour, description"),
        ({"version": 1, "fields": [{**VALID_FIELD, "is_locked": "no"}]}, "fields[0]: 'is_locked' must be a boolean or null, got string"),
        ({"version": 1, "fields": [{**VALID_FIELD, "schema_custom_id": True}]}, "fields[0]: 'schema_custom_id' must be an integer or null, got boolean"),
        ({"version": 1, "fields": [{**VALID_FIELD, "schema_type": ["option"]}]}, "fields[0]: 'schema_type' must be a string or null, got array"),
        ({"version": 1, "fields": [{**VALID_FIELD, "key": {"value": "x"}}]}, "fields[0]: 'key' must be a string or null, got object"),
        ({"version": 2, "fields": [{**VALID_FIELD, "schema_items": 1}]}, "fields[0]: 'schema_items' must be a string or null, got number"),
    ],
)
def test_read_snapshot_rejects_malformed_structure(tmp_path: Path, payload: object, expected: str) -> None:
    path = write_json(tmp_path / "snapshot.json", payload)

    with pytest.raises(ValueError) as error:
        read_snapshot(path)

    assert str(path) in str(error.value)
    assert expected in str(error.value)


def test_read_snapshot_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "snapshot.json"
    path.write_text('{"version": 1, "fields": [', encoding="utf-8")

    with pytest.raises(ValueError, match="snapshot is not valid JSON") as error:
        read_snapshot(path)
    assert str(path) in str(error.value)


def test_read_snapshot_rejects_non_utf8_files(tmp_path: Path) -> None:
    path = tmp_path / "snapshot.json"
    path.write_bytes(b"\xff\xfe\x00{")

    with pytest.raises(ValueError, match="not valid UTF-8") as error:
        read_snapshot(path)
    assert str(path) in str(error.value)


def test_read_snapshot_accepts_minimal_and_null_optional_values(tmp_path: Path) -> None:
    path = write_json(tmp_path / "snapshot.json", {"version": 1, "fields": [VALID_FIELD, {"id": "customfield_2", "name": "", "schema_type": None, "is_locked": None}]})

    fields = read_snapshot(path)

    assert [(field.id, field.name, field.schema_type) for field in fields] == [("customfield_1", "Tier", None), ("customfield_2", "", None)]


def test_read_snapshot_rejects_duplicate_field_ids(tmp_path: Path) -> None:
    entries = [VALID_FIELD, {"id": "customfield_2", "name": "Other"}, {"id": "customfield_1", "name": "Tier (copy)"}]
    path = write_json(tmp_path / "snapshot.json", {"version": 1, "fields": entries})

    with pytest.raises(ValueError) as error:
        read_snapshot(path)

    assert str(error.value) == f"{path}: duplicate field id(s): customfield_1"


@pytest.mark.parametrize("base_url", ["http://your-site.atlassian.net", "HTTP://your-site.atlassian.net", "your-site.atlassian.net", "https://", "ftp://your-site.atlassian.net"])
def test_fetch_refuses_non_https_base_urls_before_sending_credentials(monkeypatch: pytest.MonkeyPatch, base_url: str) -> None:
    monkeypatch.setenv("JIRA_BASE_URL", base_url)
    monkeypatch.setenv("JIRA_EMAIL", "you@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "secret-token")

    def fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("no request may be sent to a non-https URL")

    monkeypatch.setattr(snapshot, "_urlopen", fail_if_called)

    with pytest.raises(ValueError, match="JIRA_BASE_URL must be an https:// URL"):
        fetch_jira_fields_from_environment()


class RedirectingJira(BaseHandler):
    """Answers every HTTPS request with a redirect to another host."""

    handler_order = 100  # run before the real HTTPSHandler so nothing leaves the machine

    def __init__(self) -> None:
        self.requests: list[Request] = []

    def https_open(self, request: Request) -> addinfourl:
        self.requests.append(request)
        headers = Message()
        headers["Location"] = "https://attacker.example/rest/api/3/field"
        response = addinfourl(io.BytesIO(b""), headers, request.full_url, code=302)
        response.msg = "Found"
        return response


def test_fetch_does_not_follow_redirects_with_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIRA_BASE_URL", "https://your-site.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "you@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "secret-token")
    jira = RedirectingJira()
    opener = snapshot._build_opener()
    opener.add_handler(jira)
    monkeypatch.setattr(snapshot, "_OPENER", opener)

    with pytest.raises(RuntimeError, match="redirected the request to https://attacker.example/rest/api/3/field"):
        fetch_jira_fields_from_environment()

    assert [request.full_url for request in jira.requests] == ["https://your-site.atlassian.net/rest/api/3/field"]


@pytest.mark.usefixtures("jira_env")
def test_fetch_explains_non_json_responses(fake_jira) -> None:
    fake_jira.respond(body=b"<!DOCTYPE html><html><title>Log in</title></html>", content_type="text/html;charset=UTF-8")

    with pytest.raises(RuntimeError, match=r"not JSON \(Content-Type: text/html;charset=UTF-8\); verify that JIRA_BASE_URL"):
        fetch_jira_fields_from_environment()


@pytest.mark.usefixtures("jira_env")
@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ("customfield_1", "index 1: expected an object, got string"),
        ({"name": "No id"}, "index 1: missing 'id'"),
        ({"id": "customfield_2", "name": "Bad schema", "schema": "option"}, "index 1: 'schema' must be an object, got string"),
        ({"id": "customfield_2", "name": "Bad custom id", "schema": {"type": "number", "customId": "10002"}}, "index 1: 'schema_custom_id' must be an integer or null, got string"),
    ],
)
def test_fetch_rejects_malformed_field_entries(fake_jira, entry: object, expected: str) -> None:
    fake_jira.respond([{"id": "summary", "name": "Summary", "schema": {"type": "string"}}, entry])

    with pytest.raises(RuntimeError, match=re.escape(f"Jira returned an unexpected field entry at {expected}")):
        fetch_jira_fields_from_environment()


JIRA_FIELDS = [
    {
        "id": "customfield_10001",
        "key": "customfield_10001",
        "name": "Customer tier",
        "custom": True,
        "isLocked": False,
        "schema": {"type": "option", "custom": "com.atlassian.jira.plugin.system.customfieldtypes:select", "customId": 10001},
        "clauseNames": ["cf[10001]", "Customer tier"],
    },
    {"id": "issuekey", "key": "issuekey", "name": "Key", "custom": False},
    {"id": "labels", "key": "labels", "name": "Labels", "custom": False, "schema": {"type": "array", "items": "string", "system": "labels"}},
]


def test_field_from_jira_keeps_only_the_minimal_metadata() -> None:
    assert Field.from_jira(JIRA_FIELDS[0]) == Field(
        id="customfield_10001",
        name="Customer tier",
        schema_type="option",
        schema_custom="com.atlassian.jira.plugin.system.customfieldtypes:select",
        schema_custom_id=10001,
        key="customfield_10001",
        is_locked=False,
    )
    assert Field.from_jira(JIRA_FIELDS[1]) == Field(id="issuekey", name="Key", key="issuekey")
    assert Field.from_jira(JIRA_FIELDS[2]) == Field(id="labels", name="Labels", schema_type="array", key="labels", schema_items="string")


def test_write_snapshot_is_sorted_deterministic_and_round_trips(tmp_path: Path) -> None:
    fields = [Field(id="summary", name="Summary", schema_type="string"), Field.from_jira(JIRA_FIELDS[0]), Field(id="issuekey", name="Key")]
    first, second = tmp_path / "first.json", tmp_path / "second.json"

    write_snapshot(first, fields)
    write_snapshot(second, list(reversed(fields)))

    text = first.read_text(encoding="utf-8")
    assert text == second.read_text(encoding="utf-8")
    assert text.endswith("}\n")
    payload = json.loads(text)
    assert payload["version"] == 2
    assert [entry["id"] for entry in payload["fields"]] == ["customfield_10001", "issuekey", "summary"]
    assert read_snapshot(first) == sorted(fields, key=lambda field: field.id)


@pytest.mark.parametrize(
    ("environment", "missing"),
    [
        ({}, "JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN"),
        ({"JIRA_BASE_URL": "https://your-site.atlassian.net", "JIRA_EMAIL": "you@example.com"}, "JIRA_API_TOKEN"),
        ({"JIRA_BASE_URL": "/", "JIRA_EMAIL": "you@example.com", "JIRA_API_TOKEN": "secret-token"}, "JIRA_BASE_URL"),
    ],
)
def test_fetch_lists_missing_environment_variables(monkeypatch: pytest.MonkeyPatch, fake_jira, environment: dict, missing: str) -> None:
    for name in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=f"missing required environment variable\\(s\\): {missing}$"):
        fetch_jira_fields_from_environment()
    assert fake_jira.requests == []


@pytest.mark.usefixtures("jira_env")
def test_fetch_sends_basic_auth_to_the_field_endpoint(monkeypatch: pytest.MonkeyPatch, fake_jira) -> None:
    monkeypatch.setenv("JIRA_BASE_URL", "https://your-site.atlassian.net/")
    fake_jira.respond(JIRA_FIELDS)

    fields = fetch_jira_fields_from_environment()

    assert [field.id for field in fields] == ["customfield_10001", "issuekey", "labels"]
    (request,) = fake_jira.requests
    assert request.full_url == "https://your-site.atlassian.net/rest/api/3/field"
    assert request.get_method() == "GET"
    assert request.get_header("Accept") == "application/json"
    expected = base64.b64encode(b"you@example.com:secret-token").decode("ascii")
    assert request.get_header("Authorization") == f"Basic {expected}"


def http_error(code: int, body: bytes = b"", content_type: str = "application/json", retry_after: str | None = None) -> HTTPError:
    headers = Message()
    headers["Content-Type"] = content_type
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError("https://your-site.atlassian.net/rest/api/3/field", code, "error", headers, io.BytesIO(body))


@pytest.mark.usefixtures("jira_env")
@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (401, "Jira rejected the credentials (HTTP 401); check JIRA_EMAIL and JIRA_API_TOKEN"),
        (403, "Jira denied access to /rest/api/3/field (HTTP 403); check that the account has the required permissions"),
        (404, "Jira returned HTTP 404 for /rest/api/3/field; check that JIRA_BASE_URL is the site root"),
        (400, "Jira returned HTTP 400 for /rest/api/3/field"),
    ],
)
def test_fetch_explains_common_http_errors(fake_jira, code: int, expected: str) -> None:
    fake_jira.fail(http_error(code, b"<html>Oops</html>", "text/html"))

    with pytest.raises(RuntimeError) as error:
        fetch_jira_fields_from_environment()

    assert str(error.value).startswith(expected)
    assert "Jira said" not in str(error.value)
    assert "secret-token" not in str(error.value)


@pytest.mark.usefixtures("jira_env")
def test_fetch_includes_jira_error_messages(fake_jira) -> None:
    body = json.dumps({"errorMessages": ["Site temporarily unavailable"], "errors": {"field": "is invalid", "ignored": 3}}).encode("utf-8")
    fake_jira.fail(http_error(400, body))

    with pytest.raises(RuntimeError, match=re.escape("HTTP 400 for /rest/api/3/field (Jira said: Site temporarily unavailable; field: is invalid)")):
        fetch_jira_fields_from_environment()


@pytest.mark.usefixtures("jira_env")
@pytest.mark.parametrize("body", [b"[1, 2]", b'{"errorMessages": "not a list"}', b"{}"])
def test_fetch_ignores_error_bodies_without_jira_messages(fake_jira, body: bytes) -> None:
    fake_jira.fail(http_error(400, body))

    with pytest.raises(RuntimeError) as error:
        fetch_jira_fields_from_environment()
    assert str(error.value) == "Jira returned HTTP 400 for /rest/api/3/field"


@pytest.mark.usefixtures("jira_env")
def test_fetch_reports_unreachable_sites(fake_jira) -> None:
    fake_jira.fail(URLError("nodename nor servname provided"))

    with pytest.raises(RuntimeError, match="could not reach Jira; verify JIRA_BASE_URL and network access"):
        fetch_jira_fields_from_environment()


@pytest.mark.usefixtures("jira_env")
def test_fetch_rejects_payloads_that_are_not_field_lists(fake_jira) -> None:
    fake_jira.respond({"errorMessages": ["Something went wrong"]})

    with pytest.raises(RuntimeError, match="unexpected field payload: expected an array, got object"):
        fetch_jira_fields_from_environment()


@pytest.mark.usefixtures("jira_env")
@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_fetch_retries_transient_failures_with_exponential_backoff(fake_jira, code: int) -> None:
    fake_jira.fail(http_error(code))
    fake_jira.fail(http_error(code))
    fake_jira.respond(JIRA_FIELDS)

    fields = fetch_jira_fields_from_environment()

    assert len(fields) == 3
    assert len(fake_jira.requests) == 3
    assert fake_jira.sleeps == [1.0, 2.0]


@pytest.mark.usefixtures("jira_env")
def test_fetch_honours_retry_after_seconds(fake_jira) -> None:
    fake_jira.fail(http_error(429, retry_after="7"))
    fake_jira.respond(JIRA_FIELDS)

    fetch_jira_fields_from_environment()

    assert fake_jira.sleeps == [7.0]


@pytest.mark.usefixtures("jira_env")
def test_fetch_gives_up_after_the_attempt_limit(fake_jira) -> None:
    for _ in range(snapshot.MAX_ATTEMPTS):
        fake_jira.fail(http_error(503))

    with pytest.raises(RuntimeError, match=f"Jira returned HTTP 503 for /rest/api/3/field after {snapshot.MAX_ATTEMPTS} attempts$"):
        fetch_jira_fields_from_environment()
    assert fake_jira.sleeps == [1.0, 2.0, 4.0]


@pytest.mark.usefixtures("jira_env")
def test_fetch_does_not_wait_for_excessive_retry_after(fake_jira) -> None:
    fake_jira.fail(http_error(429, retry_after="3600"))

    with pytest.raises(RuntimeError, match=re.escape("Jira is rate limiting requests to /rest/api/3/field (HTTP 429); try again later (Retry-After: 3600)")):
        fetch_jira_fields_from_environment()
    assert fake_jira.sleeps == []


@pytest.mark.usefixtures("jira_env")
@pytest.mark.parametrize("code", [400, 401, 403, 404, 501])
def test_fetch_does_not_retry_permanent_failures(fake_jira, code: int) -> None:
    fake_jira.fail(http_error(code))

    with pytest.raises(RuntimeError):
        fetch_jira_fields_from_environment()
    assert len(fake_jira.requests) == 1
    assert fake_jira.sleeps == []


def test_parse_retry_after_accepts_seconds_and_http_dates() -> None:
    assert parse_retry_after(None) is None
    assert parse_retry_after(" 12 ") == 12.0
    assert parse_retry_after("soon") is None
    assert parse_retry_after("-5") is None
    in_thirty_seconds = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
    assert 25.0 <= parse_retry_after(in_thirty_seconds) <= 30.0
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
    assert 0.0 < parse_retry_after(format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30)).replace("+0000", "-0000")) <= 30.0


def test_read_snapshot_still_reads_version_1_files(tmp_path: Path) -> None:
    """The exact shape written by jira-field-drift 0.1."""
    entry = {
        "id": "customfield_10001",
        "is_locked": False,
        "key": "customfield_10001",
        "name": "Customer tier",
        "schema_custom": "com.atlassian.jira.plugin.system.customfieldtypes:select",
        "schema_custom_id": 10001,
        "schema_type": "option",
    }
    path = write_json(tmp_path / "snapshot.json", {"fields": [entry], "version": 1})

    (field,) = read_snapshot(path)

    assert field.schema_items is None
    assert field.contexts is None
    assert field.name == "Customer tier"


def test_examples_are_current_format_snapshots() -> None:
    for name in ("baseline-fields.json", "current-fields.json"):
        path = Path(__file__).parents[1] / "examples" / name
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == snapshot.SNAPSHOT_VERSION
        assert all(field.contexts is not None for field in read_snapshot(path))


CONTEXT = {"id": "10200", "name": "Default context", "options": [{"id": "10100", "value": "Gold"}]}


@pytest.mark.parametrize(
    ("contexts", "expected"),
    [
        ({"id": "10200"}, "fields[0]: 'contexts' must be an array, got object"),
        (["10200"], "fields[0]: contexts[0]: expected an object, got string"),
        ([{"name": "No id", "options": []}], "fields[0]: contexts[0]: 'id' must be a non-empty string"),
        ([{"id": "10200", "options": []}], "fields[0]: contexts[0]: 'name' must be a string"),
        ([{**CONTEXT, "projects": []}], "fields[0]: contexts[0]: unknown key(s): projects"),
        ([{**CONTEXT, "options": {}}], "fields[0]: contexts[0]: 'options' must be an array, got object"),
        ([CONTEXT, CONTEXT], "fields[0]: duplicate context id(s): 10200"),
        ([{**CONTEXT, "options": [{"id": "10100"}]}], "fields[0]: contexts[0]: options[0]: 'value' must be a string"),
        ([{**CONTEXT, "options": [{"value": "Gold"}]}], "fields[0]: contexts[0]: options[0]: 'id' must be a non-empty string"),
        ([{**CONTEXT, "options": [{"id": "10100", "value": "Gold", "disabled": "no"}]}], "options[0]: 'disabled' must be a boolean, got string"),
        ([{**CONTEXT, "options": [{"id": "10100", "value": "Gold", "parent_id": ""}]}], "options[0]: 'parent_id' must be a non-empty string or null"),
        ([{**CONTEXT, "options": [{"id": "10100", "value": "Gold", "colour": "gold"}]}], "options[0]: unknown key(s): colour"),
        ([{**CONTEXT, "options": [{"id": "10100", "value": "Gold"}, {"id": "10100", "value": "Silver"}]}], "contexts[0]: duplicate option id(s): 10100"),
    ],
)
def test_read_snapshot_rejects_malformed_contexts(tmp_path: Path, contexts: object, expected: str) -> None:
    path = write_json(tmp_path / "snapshot.json", {"version": 2, "fields": [{**VALID_FIELD, "contexts": contexts}]})

    with pytest.raises(ValueError) as error:
        read_snapshot(path)

    assert str(error.value).startswith(f"{path}: ")
    assert expected in str(error.value)


def test_contexts_and_options_round_trip_in_id_order(tmp_path: Path) -> None:
    contexts = [
        {"id": "10300", "name": "Support projects", "options": []},
        {
            "id": "10200",
            "name": "Default context",
            "options": [
                {"id": "10110", "value": "France", "parent_id": "10100"},
                {"id": "10100", "value": "EMEA", "disabled": True},
                {"id": "9999", "value": "Legacy"},
            ],
        },
    ]
    source = write_json(tmp_path / "source.json", {"version": 2, "fields": [{**VALID_FIELD, "contexts": contexts}, {"id": "summary", "name": "Summary"}]})
    fields = read_snapshot(source)
    target = tmp_path / "target.json"

    write_snapshot(target, fields)

    assert read_snapshot(target) == fields
    written = json.loads(target.read_text(encoding="utf-8"))["fields"]
    assert [context["id"] for context in written[0]["contexts"]] == ["10200", "10300"]
    assert written[0]["contexts"][0]["options"] == [
        {"id": "9999", "value": "Legacy", "disabled": False, "parent_id": None},
        {"id": "10100", "value": "EMEA", "disabled": True, "parent_id": None},
        {"id": "10110", "value": "France", "disabled": False, "parent_id": "10100"},
    ]
    assert "contexts" not in written[1], "fields without captured contexts stay minimal"


def test_to_dict_orders_contexts_and_options_built_in_any_order() -> None:
    field = Field(
        id="customfield_1",
        name="Region",
        contexts=(FieldContext("10300", "Later", ()), FieldContext("10200", "Default", (FieldOption("10101", "B"), FieldOption("10100", "A")))),
    )

    data = field.to_dict()

    assert [context["id"] for context in data["contexts"]] == ["10200", "10300"]
    assert [option["id"] for option in data["contexts"][0]["options"]] == ["10100", "10101"]


@pytest.mark.usefixtures("jira_env")
@pytest.mark.parametrize("error", [socket.timeout("timed out"), TimeoutError("timed out"), ConnectionResetError(54, "Connection reset by peer"), http.client.IncompleteRead(b"[", 10)])
def test_fetch_retries_timeouts_and_dropped_connections_while_reading(fake_jira, error: Exception) -> None:
    fake_jira.fail_read(error)
    fake_jira.respond(JIRA_FIELDS)

    assert len(fetch_jira_fields_from_environment()) == 3
    assert fake_jira.sleeps == [1.0]


@pytest.mark.usefixtures("jira_env")
def test_fetch_retries_connection_timeouts(fake_jira) -> None:
    fake_jira.fail(URLError(socket.timeout("timed out")))
    fake_jira.respond(JIRA_FIELDS)

    assert len(fetch_jira_fields_from_environment()) == 3
    assert fake_jira.sleeps == [1.0]


@pytest.mark.usefixtures("jira_env")
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (socket.timeout("timed out"), "Jira did not respond within 30 seconds to /rest/api/3/field after 4 attempts"),
        (http.client.IncompleteRead(b"[", 10), "the connection to Jira failed during /rest/api/3/field (IncompleteRead: IncompleteRead(1 bytes read, 10 more expected)) after 4 attempts"),
        (http.client.RemoteDisconnected(), "the connection to Jira failed during /rest/api/3/field (RemoteDisconnected) after 4 attempts"),
    ],
)
def test_fetch_gives_up_on_persistent_network_failures(fake_jira, error: Exception, expected: str) -> None:
    for _ in range(snapshot.MAX_ATTEMPTS):
        fake_jira.fail_read(error)

    with pytest.raises(RuntimeError) as raised:
        fetch_jira_fields_from_environment()

    assert str(raised.value) == expected
    assert fake_jira.sleeps == [1.0, 2.0, 4.0]


@pytest.mark.usefixtures("jira_env")
def test_fetch_does_not_retry_name_resolution_failures(fake_jira) -> None:
    fake_jira.fail(URLError(socket.gaierror(8, "nodename nor servname provided, or not known")))

    with pytest.raises(RuntimeError, match=re.escape("could not reach Jira; verify JIRA_BASE_URL and network access ([Errno 8] nodename nor servname")):
        fetch_jira_fields_from_environment()
    assert fake_jira.sleeps == []


@pytest.mark.usefixtures("jira_env")
def test_fetch_reports_invalid_urls_without_retrying(fake_jira) -> None:
    fake_jira.fail(http.client.InvalidURL("URL can't contain control characters"))

    with pytest.raises(RuntimeError, match=re.escape("JIRA_BASE_URL is not a valid URL (URL can't contain control characters)")):
        fetch_jira_fields_from_environment()
    assert fake_jira.sleeps == []


@pytest.mark.usefixtures("jira_env")
def test_fetch_rejects_base_urls_with_an_invalid_port(monkeypatch: pytest.MonkeyPatch, fake_jira) -> None:
    monkeypatch.setenv("JIRA_BASE_URL", "https://your-site.atlassian.net:abc")

    with pytest.raises(ValueError, match="JIRA_BASE_URL has an invalid port"):
        fetch_jira_fields_from_environment()
    assert fake_jira.requests == []
