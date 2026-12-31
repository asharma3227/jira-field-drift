"""Shared fixtures: a scripted stand-in for the Jira REST API."""

from __future__ import annotations

import json
from email.message import Message
from typing import Any, Callable
from urllib.request import Request

import pytest

from jira_field_drift import snapshot


class FakeResponse:
    def __init__(self, body: bytes, content_type: str, read_error: Exception | None = None) -> None:
        self._body = body
        self._read_error = read_error
        self.headers = Message()
        self.headers["Content-Type"] = content_type

    def read(self) -> bytes:
        if self._read_error is not None:
            raise self._read_error
        return self._body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None


BASE_URL = "https://your-site.atlassian.net"


class FakeJira:
    """Replays queued responses (or raises queued exceptions) and records every request.

    Responses registered with route() answer one exact path (including the
    query string); anything else is answered from the respond()/fail() queue.
    """

    def __init__(self) -> None:
        self._queue: list[Callable[[Request], FakeResponse]] = []
        self._routes: dict[str, Any] = {}
        self.requests: list[Request] = []
        self.sleeps: list[float] = []

    def route(self, path: str, payload: Any = None, *, error: Exception | None = None) -> None:
        self._routes[path] = error if error is not None else payload

    @property
    def paths(self) -> list[str]:
        return [request.full_url[len(BASE_URL):] for request in self.requests]

    def respond(self, payload: Any = None, *, body: bytes | None = None, content_type: str = "application/json") -> None:
        data = body if body is not None else json.dumps(payload).encode("utf-8")
        self._queue.append(lambda request: FakeResponse(data, content_type))

    def fail_read(self, error: Exception) -> None:
        """Answer with headers, then fail while the body is read (as timeouts and dropped connections do)."""
        self._queue.append(lambda request: FakeResponse(b"", "application/json", read_error=error))

    def fail(self, error: Exception) -> None:
        def raise_error(request: Request) -> FakeResponse:
            raise error

        self._queue.append(raise_error)

    def __call__(self, request: Request, timeout: float) -> FakeResponse:
        self.requests.append(request)
        path = request.full_url[len(BASE_URL):]
        if path in self._routes:
            answer = self._routes[path]
            if isinstance(answer, Exception):
                raise answer
            return FakeResponse(json.dumps(answer).encode("utf-8"), "application/json")
        if not self._queue:
            raise AssertionError(f"unexpected request: {request.full_url}")
        return self._queue.pop(0)(request)


@pytest.fixture
def jira_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIRA_BASE_URL", BASE_URL)
    monkeypatch.setenv("JIRA_EMAIL", "you@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "secret-token")


@pytest.fixture
def fake_jira(monkeypatch: pytest.MonkeyPatch) -> FakeJira:
    jira = FakeJira()
    monkeypatch.setattr(snapshot, "_urlopen", jira)
    # Record retry back-off instead of actually sleeping.
    monkeypatch.setattr(snapshot, "_sleep", jira.sleeps.append)
    return jira
