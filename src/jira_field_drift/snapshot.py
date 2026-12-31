"""Snapshot serialization and Jira Cloud field retrieval."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener

from .models import Field, duplicate_field_ids, json_type_name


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


def write_snapshot(path: Path, fields: list[Field]) -> None:
    """Write deterministic, minimal field metadata to a JSON file."""
    payload = {"version": 1, "fields": [field.to_dict() for field in sorted(fields, key=lambda item: item.id)]}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_snapshot(path: Path) -> list[Field]:
    """Read a version-1 snapshot, rejecting malformed data early.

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
    if version != 1 or isinstance(version, bool):
        raise ValueError(f"{path} is not a jira-field-drift version 1 snapshot (version: {json.dumps(version)})")
    if not isinstance(payload.get("fields"), list):
        raise ValueError(f"{path} is not a jira-field-drift version 1 snapshot: 'fields' must be an array")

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
        credentials = base64.b64encode(f"{email}:{token}".encode("utf-8")).decode("ascii")
        return cls(base_url=base_url, authorization=f"Basic {credentials}")

    def get_json(self, path: str) -> Any:
        """GET a REST API path such as /rest/api/3/field and decode its JSON body."""
        request = Request(f"{self.base_url}{path}", headers={"Accept": "application/json", "Authorization": self.authorization})
        try:
            with _urlopen(request, timeout=30) as response:
                body = response.read()
                content_type = response.headers.get("Content-Type") or "unknown"
        except HTTPError as error:
            raise RuntimeError(_describe_http_error(error, path)) from error
        except URLError as error:
            raise RuntimeError("could not reach Jira; verify JIRA_BASE_URL and network access") from error

        try:
            return json.loads(body.decode("utf-8"))
        except ValueError as error:
            # Typically an HTML login, SSO or proxy page rather than the REST API.
            raise RuntimeError(
                f"Jira returned a response that is not JSON (Content-Type: {content_type}); "
                "verify that JIRA_BASE_URL is the Jira site URL and that no proxy or login page intercepts API requests"
            ) from error


def _describe_http_error(error: HTTPError, path: str) -> str:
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
    else:
        message = f"Jira returned HTTP {error.code} for {path}"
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


def fetch_jira_fields(connection: JiraConnection) -> list[Field]:
    """Fetch and validate every field visible to the connection's account."""
    payload = connection.get_json("/rest/api/3/field")
    if not isinstance(payload, list):
        raise RuntimeError(f"Jira returned an unexpected field payload: expected an array, got {json_type_name(payload)}")
    fields = []
    for index, item in enumerate(payload):
        try:
            fields.append(Field.from_jira(item))
        except ValueError as error:
            raise RuntimeError(f"Jira returned an unexpected field entry at index {index}: {error}") from error
    return fields


def fetch_jira_fields_from_environment() -> list[Field]:
    """Fetch field metadata using Jira Cloud basic authentication from env vars."""
    return fetch_jira_fields(JiraConnection.from_environment())
