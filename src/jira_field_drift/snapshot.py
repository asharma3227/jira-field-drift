"""Snapshot serialization and Jira Cloud field retrieval."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .models import Field


def write_snapshot(path: Path, fields: list[Field]) -> None:
    """Write deterministic, minimal field metadata to a JSON file."""
    payload = {"version": 1, "fields": [field.to_dict() for field in sorted(fields, key=lambda item: item.id)]}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_snapshot(path: Path) -> list[Field]:
    """Read a version-1 snapshot, rejecting malformed data early."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("version") != 1 or not isinstance(payload.get("fields"), list):
        raise ValueError(f"{path} is not a jira-field-drift version 1 snapshot")
    return [Field.from_snapshot(item) for item in payload["fields"]]


def fetch_jira_fields_from_environment() -> list[Field]:
    """Fetch field metadata using Jira Cloud basic authentication from env vars."""
    base_url = os.environ.get("JIRA_BASE_URL", "").rstrip("/")
    email = os.environ.get("JIRA_EMAIL", "")
    token = os.environ.get("JIRA_API_TOKEN", "")
    missing = [name for name, value in (("JIRA_BASE_URL", base_url), ("JIRA_EMAIL", email), ("JIRA_API_TOKEN", token)) if not value]
    if missing:
        raise ValueError(f"missing required environment variable(s): {', '.join(missing)}")

    credentials = base64.b64encode(f"{email}:{token}".encode("utf-8")).decode("ascii")
    request = Request(
        f"{base_url}/rest/api/3/field",
        headers={"Accept": "application/json", "Authorization": f"Basic {credentials}"},
    )
    try:
        with urlopen(request, timeout=30) as response:  # noqa: S310 - URL comes from explicit user configuration
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise RuntimeError(f"Jira returned HTTP {error.code}; verify the site URL and API permissions") from error
    except URLError as error:
        raise RuntimeError("could not reach Jira; verify JIRA_BASE_URL and network access") from error

    if not isinstance(payload, list):
        raise RuntimeError("Jira returned an unexpected field payload")
    return [Field.from_jira(item) for item in payload]
