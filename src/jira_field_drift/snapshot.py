"""Snapshot serialization and Jira Cloud field retrieval."""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import time
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener

from .models import Field, FieldContext, FieldOption, duplicate_field_ids, json_type_name


class JiraError(RuntimeError):
    """A failed Jira request; status is the HTTP status code when Jira answered."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class _RefuseRedirects(HTTPRedirectHandler):
    """Turn redirects into errors instead of following them.

    urllib copies every request header, including Authorization, onto the
    redirected request whatever its host or scheme, so following a redirect
    could hand the API token to another server or send it over plain HTTP.
    """

    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def _build_opener() -> OpenerDirector:
    return build_opener(_RefuseRedirects)


_OPENER = _build_opener()


def _urlopen(request: Request, timeout: float) -> Any:
    return _OPENER.open(request, timeout=timeout)  # noqa: S310 - URL comes from explicit user configuration


_sleep = time.sleep

# Rate limiting and transient server failures are worth retrying; nothing else is.
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 4
MAX_RETRY_DELAY_SECONDS = 60.0
REQUEST_TIMEOUT_SECONDS = 30
# socket.timeout only became an alias of TimeoutError in Python 3.10.
_TIMEOUTS = (socket.timeout, TimeoutError)
# Failures of an established connection, which are usually transient for a GET.
_TRANSIENT_NETWORK_ERRORS = (*_TIMEOUTS, ConnectionError, http.client.HTTPException)


# Version 2 added schema_items. Bumping the version makes older releases, which
# reject unknown keys, report an unsupported snapshot instead of failing oddly.
SNAPSHOT_VERSION = 2
SUPPORTED_SNAPSHOT_VERSIONS = (1, 2)


def write_snapshot(path: Path, fields: list[Field]) -> None:
    """Write deterministic, minimal field metadata to a JSON file."""
    payload = {"version": SNAPSHOT_VERSION, "fields": [field.to_dict() for field in sorted(fields, key=lambda item: item.id)]}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_snapshot(path: Path) -> list[Field]:
    """Read a version 1 or 2 snapshot, rejecting malformed data early.

    Every problem is reported as a ValueError that names the file, so callers
    can show a single actionable message instead of a traceback.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as error:
        raise ValueError(f"{path}: snapshot is not valid UTF-8 text") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{path}: snapshot is not valid JSON ({error})") from error
    if not isinstance(payload, dict):
        raise ValueError(f"{path} is not a jira-field-drift snapshot: expected a JSON object, got {json_type_name(payload)}")
    version = payload.get("version")
    if isinstance(version, bool) or version not in SUPPORTED_SNAPSHOT_VERSIONS:
        supported = ", ".join(str(item) for item in SUPPORTED_SNAPSHOT_VERSIONS)
        raise ValueError(f"{path} is not a supported jira-field-drift snapshot (version: {json.dumps(version)}; supported: {supported})")
    if not isinstance(payload.get("fields"), list):
        raise ValueError(f"{path} is not a valid jira-field-drift snapshot: 'fields' must be an array")

    fields = []
    for index, item in enumerate(payload["fields"]):
        try:
            fields.append(Field.from_snapshot(item))
        except ValueError as error:
            raise ValueError(f"{path}: fields[{index}]: {error}") from error
    duplicates = duplicate_field_ids(fields)
    if duplicates:
        raise ValueError(f"{path}: duplicate field id(s): {', '.join(duplicates)}")
    return fields


@dataclass(frozen=True)
class JiraConnection:
    """Where and how to reach the Jira Cloud REST API."""

    base_url: str
    authorization: str = dataclass_field(repr=False)

    @classmethod
    def from_environment(cls) -> "JiraConnection":
        """Read JIRA_BASE_URL, JIRA_EMAIL and JIRA_API_TOKEN, raising ValueError if unusable."""
        base_url = os.environ.get("JIRA_BASE_URL", "").rstrip("/")
        email = os.environ.get("JIRA_EMAIL", "")
        token = os.environ.get("JIRA_API_TOKEN", "")
        missing = [name for name, value in (("JIRA_BASE_URL", base_url), ("JIRA_EMAIL", email), ("JIRA_API_TOKEN", token)) if not value]
        if missing:
            raise ValueError(f"missing required environment variable(s): {', '.join(missing)}")
        url = urlsplit(base_url)
        if url.scheme.lower() != "https" or not url.netloc:
            # Basic authentication sends the API token with every request; never allow it over plain HTTP.
            raise ValueError("JIRA_BASE_URL must be an https:// URL such as https://your-site.atlassian.net")
        try:
            url.port
        except ValueError as error:
            raise ValueError(f"JIRA_BASE_URL has an invalid port ({error}); use a URL such as https://your-site.atlassian.net") from error
        credentials = base64.b64encode(f"{email}:{token}".encode("utf-8")).decode("ascii")
        return cls(base_url=base_url, authorization=f"Basic {credentials}")

    def get_json(self, path: str) -> Any:
        """GET a REST API path such as /rest/api/3/field and decode its JSON body."""
        request = Request(f"{self.base_url}{path}", headers={"Accept": "application/json", "Authorization": self.authorization})
        attempt = 1
        while True:
            try:
                with _urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                    body = response.read()
                    content_type = response.headers.get("Content-Type") or "unknown"
                break
            except HTTPError as error:
                delay = _retry_delay(error, attempt)
                if delay is None:
                    raise JiraError(_describe_http_error(error, path, attempt), error.code) from error
            except http.client.InvalidURL as error:
                raise JiraError(f"JIRA_BASE_URL is not a valid URL ({error})") from error
            except (URLError, *_TRANSIENT_NETWORK_ERRORS) as error:
                # urllib wraps failures to connect in URLError; failures while reading the body arrive unwrapped.
                reason = error.reason if isinstance(error, URLError) else error
                if not isinstance(reason, _TRANSIENT_NETWORK_ERRORS) or attempt >= MAX_ATTEMPTS:
                    raise JiraError(_describe_network_error(reason, path, attempt)) from error
                delay = float(2 ** (attempt - 1))
            _sleep(delay)
            attempt += 1

        try:
            return json.loads(body.decode("utf-8"))
        except ValueError as error:
            # Typically an HTML login, SSO or proxy page rather than the REST API.
            raise JiraError(
                f"Jira returned a response that is not JSON (Content-Type: {content_type}); "
                "verify that JIRA_BASE_URL is the Jira site URL and that no proxy or login page intercepts API requests"
            ) from error


def _retry_delay(error: HTTPError, attempt: int) -> float | None:
    """Seconds to wait before retrying a failed request, or None to give up."""
    if error.code not in RETRYABLE_STATUSES or attempt >= MAX_ATTEMPTS:
        return None
    retry_after = parse_retry_after(error.headers.get("Retry-After") if error.headers else None)
    delay = retry_after if retry_after is not None else float(2 ** (attempt - 1))
    return delay if delay <= MAX_RETRY_DELAY_SECONDS else None


def parse_retry_after(value: str | None) -> float | None:
    """Parse a Retry-After header given either as delay-seconds or as an HTTP-date."""
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def _describe_network_error(reason: object, path: str, attempts: int) -> str:
    if isinstance(reason, _TIMEOUTS):
        message = f"Jira did not respond within {REQUEST_TIMEOUT_SECONDS} seconds to {path}"
    elif isinstance(reason, _TRANSIENT_NETWORK_ERRORS):
        message = f"the connection to Jira failed during {path} ({type(reason).__name__}{f': {reason}' if str(reason) else ''})"
    else:
        return f"could not reach Jira; verify JIRA_BASE_URL and network access ({reason})"
    return f"{message} after {attempts} attempts" if attempts > 1 else message


def _describe_http_error(error: HTTPError, path: str, attempts: int = 1) -> str:
    """Turn an HTTP error into a message that says what to fix."""
    if 300 <= error.code < 400:
        location = error.headers.get("Location") if error.headers else None
        return (
            f"Jira redirected the request to {location or 'another URL'}; "
            "set JIRA_BASE_URL to the site's canonical https:// URL (credentials are never sent to a redirect target)"
        )
    if error.code == 401:
        message = "Jira rejected the credentials (HTTP 401); check JIRA_EMAIL and JIRA_API_TOKEN, and create a new API token if it has expired or been revoked"
    elif error.code == 403:
        message = (
            f"Jira denied access to {path} (HTTP 403); check that the account has the required permissions. "
            "After repeated failed logins Jira also returns 403 until a CAPTCHA is solved by signing in through a browser"
        )
    elif error.code == 404:
        message = f"Jira returned HTTP 404 for {path}; check that JIRA_BASE_URL is the site root, such as https://your-site.atlassian.net, with no extra path"
    elif error.code == 429:
        message = f"Jira is rate limiting requests to {path} (HTTP 429); try again later"
        retry_after = error.headers.get("Retry-After") if error.headers else None
        if retry_after:
            message += f" (Retry-After: {retry_after})"
    else:
        message = f"Jira returned HTTP {error.code} for {path}"
    if attempts > 1:
        message += f" after {attempts} attempts"
    detail = _jira_error_detail(error)
    return f"{message} (Jira said: {detail})" if detail else message


def _jira_error_detail(error: HTTPError) -> str | None:
    """Extract Jira's errorMessages/errors from an error body, if it has the usual JSON shape."""
    try:
        payload = json.loads(error.read().decode("utf-8"))
    except (AttributeError, OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    messages = payload.get("errorMessages")
    details = [item for item in messages if isinstance(item, str)] if isinstance(messages, list) else []
    errors = payload.get("errors")
    if isinstance(errors, dict):
        details.extend(f"{key}: {value}" for key, value in errors.items() if isinstance(value, str))
    text = "; ".join(details)
    return text[:300] if text else None


# Custom field types whose contexts hold select-list options.
OPTION_FIELD_TYPES = frozenset(
    f"com.atlassian.jira.plugin.system.customfieldtypes:{name}"
    for name in ("select", "multiselect", "radiobuttons", "multicheckboxes", "cascadingselect")
)
PAGE_SIZE = 100


def get_all_pages(connection: JiraConnection, path: str) -> list[Any]:
    """Collect the values of every page of a paginated Jira endpoint (startAt/maxResults/isLast)."""
    values: list[Any] = []
    while True:
        page = connection.get_json(f"{path}?{urlencode({'startAt': len(values), 'maxResults': PAGE_SIZE})}")
        if not isinstance(page, dict) or not isinstance(page.get("values"), list):
            raise JiraError(f"Jira returned an unexpected page for {path}: expected an object with a 'values' array")
        values.extend(page["values"])
        is_last = page.get("isLast")
        if is_last is None:
            total = page.get("total")
            is_last = not isinstance(total, int) or len(values) >= total
        # An empty page can never make progress, whatever isLast says.
        if is_last or not page["values"]:
            return values


def fetch_field_contexts(connection: JiraConnection, field: Field) -> tuple[FieldContext, ...] | None:
    """Fetch a custom field's contexts, with options for select-list fields.

    Returns None when Jira answers HTTP 404 for the field's contexts or for
    one of its contexts' options (no context API, or a context deleted while
    the snapshot ran), so the field is recorded as "not captured" instead of
    as having lost contexts or options.
    """
    field_path = f"/rest/api/3/field/{quote(field.id, safe='')}/context"
    try:
        return tuple(_fetch_context(connection, field, field_path, index, raw) for index, raw in enumerate(get_all_pages(connection, field_path)))
    except JiraError as error:
        if error.status == 404:
            return None
        if error.status == 403:
            raise JiraError(f"{error}. Reading field contexts and options requires the Administer Jira global permission", 403) from error
        raise


def _fetch_context(connection: JiraConnection, field: Field, field_path: str, index: int, raw_context: Any) -> FieldContext:
    options: list[FieldOption] = []
    if field.schema_custom in OPTION_FIELD_TYPES and isinstance(raw_context, dict) and raw_context.get("id") not in (None, ""):
        option_path = f"{field_path}/{quote(str(raw_context['id']), safe='')}/option"
        for option_index, raw_option in enumerate(get_all_pages(connection, option_path)):
            try:
                options.append(FieldOption.from_jira(raw_option))
            except ValueError as error:
                raise JiraError(f"Jira returned an unexpected option at index {option_index} of {option_path}: {error}") from error
    try:
        return FieldContext.from_jira(raw_context, options)
    except ValueError as error:
        raise JiraError(f"Jira returned an unexpected context at index {index} of {field_path}: {error}") from error


def fetch_jira_fields(connection: JiraConnection, include_options: bool = False) -> list[Field]:
    """Fetch and validate every field visible to the connection's account.

    With include_options, also fetch each custom field's contexts and their
    select-list options. That costs at least one extra request per custom field.
    """
    payload = connection.get_json("/rest/api/3/field")
    if not isinstance(payload, list):
        raise RuntimeError(f"Jira returned an unexpected field payload: expected an array, got {json_type_name(payload)}")
    fields = []
    for index, item in enumerate(payload):
        try:
            fields.append(Field.from_jira(item))
        except ValueError as error:
            raise RuntimeError(f"Jira returned an unexpected field entry at index {index}: {error}") from error
    if include_options:
        fields = [replace(field, contexts=fetch_field_contexts(connection, field)) if field.id.startswith("customfield_") else field for field in fields]
    return fields


def fetch_jira_fields_from_environment(include_options: bool = False) -> list[Field]:
    """Fetch field metadata using Jira Cloud basic authentication from env vars."""
    return fetch_jira_fields(JiraConnection.from_environment(), include_options=include_options)
