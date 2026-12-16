"""An update check GitHub cannot answer is "unavailable" on every interface (0.8.34, part SC).

Example: while the repository is not public yet, GitHub answers the old address with a redirect
(which the transport refuses) or an error; ``system.update_check`` raised the bare
``ProviderHttpError`` and the HTTP API answered HTTP 500, MCP an error without words. Now the
check is ``UpdateCheckError`` kind ``unavailable`` with a sentence that names what failed: HTTP
503 ``update_check_unavailable``, the same in MCP's tool error, exit 2 with the cause in the
terminal, and the cause in ``system.update_status``. GitHub is a fake; nothing leaves the process.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from mcp import Client

import beatneat.application.update_check as update_check_module
import beatneat.automation.service as service_module
from beatneat import cli
from beatneat.application.update_check import (
    JsonRequester,
    ReleaseUpdateChecker,
    UpdateCheckError,
)
from beatneat.application.update_schedule import STATE_FILE_NAME, failure_kind
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.providers.http import HttpRequest, ProviderHttpError

API_TOKEN = "update-unavailable"
HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}


class FailingGitHub:
    """GitHub that answers every request with one failure."""

    def __init__(self, error: ProviderHttpError) -> None:
        self.error = error
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        raise self.error

    def request_json_array(self, request: HttpRequest) -> list[object]:
        self.requests.append(request)
        raise self.error


def _outage() -> ProviderHttpError:
    return ProviderHttpError("Provider returned HTTP 503.", status=503, retryable=True)


FAILURES: list[tuple[ProviderHttpError, str]] = [
    (_outage(), "GitHub answered HTTP 503: GitHub is unavailable for now"),
    (
        ProviderHttpError("Provider network request failed.", status=None, retryable=True),
        "GitHub could not be reached (no network connection, GitHub did not answer, or the "
        "request was refused before it was sent)",
    ),
    (
        ProviderHttpError(
            "Provider redirect was rejected.", status=301, retryable=False, failure_kind="policy"
        ),
        "GitHub answered with a redirect (HTTP 301), which update checks never follow: the "
        "repository moved or is not public yet",
    ),
    (
        ProviderHttpError("Provider returned HTTP 403.", status=403, retryable=False),
        "GitHub answered HTTP 403: the repository cannot be read (it may not be public yet)",
    ),
    (
        ProviderHttpError(
            "Provider circuit open.", status=None, retryable=True, failure_kind="circuit_breaker"
        ),
        "GitHub's API is paused after repeated failures",
    ),
]


@pytest.mark.parametrize(("error", "cause"), FAILURES)
@pytest.mark.parametrize("releases", ["prerelease", "final"])
def test_a_failed_github_request_is_unavailable_with_its_cause(
    error: ProviderHttpError, cause: str, releases: Any
) -> None:
    checker = ReleaseUpdateChecker(cast(JsonRequester, FailingGitHub(error)), releases=releases)

    with pytest.raises(UpdateCheckError) as raised:
        checker.check(current_version="0.8.34")

    assert raised.value.kind == "unavailable"
    assert str(raised.value) == f"{cause}; the check is tried again later."
    assert raised.value.http_status == 503
    assert raised.value.document() == {
        "error": "update_check_unavailable",
        "message": f"{cause}; the check is tried again later.",
    }
    # The state's failure text: the sentence and its kind, never a URL.
    recorded = failure_kind(raised.value)
    assert recorded.endswith("[unavailable]")
    assert "://" not in recorded and "api.github.com" not in recorded


def test_a_404_a_refusal_and_a_cancelled_check_keep_their_own_answers() -> None:
    not_found = ProviderHttpError("Provider returned HTTP 404.", status=404, retryable=False)
    result = ReleaseUpdateChecker(cast(JsonRequester, FailingGitHub(not_found))).check(
        current_version="0.8.34"
    )
    assert result.status == "no_release"
    limited = ProviderHttpError("x", status=429, retryable=True, rate_limited=True)
    with pytest.raises(UpdateCheckError) as raised:
        ReleaseUpdateChecker(cast(JsonRequester, FailingGitHub(limited))).check()
    assert raised.value.kind == "rate_limited" and raised.value.http_status == 502
    cancelled = ProviderHttpError("x", status=None, retryable=False, failure_kind="cancelled")
    with pytest.raises(ProviderHttpError):
        ReleaseUpdateChecker(cast(JsonRequester, FailingGitHub(cancelled))).check()


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FailingGitHub:
    """The real checker wherever an interface builds one, wired to a GitHub outage."""

    fake = FailingGitHub(_outage())

    class Checker(ReleaseUpdateChecker):
        def __init__(
            self,
            requester: object = None,
            *,
            releases: Any = "prerelease",
            github_token: Callable[[], str | None] | None = None,
        ) -> None:
            super().__init__(
                cast(JsonRequester, fake), releases=releases, github_token=github_token
            )

    monkeypatch.setattr(service_module, "ReleaseUpdateChecker", Checker)
    monkeypatch.setattr(update_check_module, "ReleaseUpdateChecker", Checker)
    return fake


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppPaths:
    result = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: result))
    return result


@pytest.fixture
def service(paths: AppPaths) -> Iterator[AutomationService]:
    opened = AutomationService.open(paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


CAUSE = "GitHub answered HTTP 503: GitHub is unavailable for now; the check is tried again later."


@pytest.mark.allow_loopback
def test_every_interface_reports_the_check_as_unavailable(
    service: AutomationService,
    paths: AppPaths,
    github: FailingGitHub,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The service: the failure is recorded in the shared state with its cause.
    with pytest.raises(UpdateCheckError) as raised:
        service.invoke("system.update_check", {})
    assert raised.value.kind == "unavailable"
    failure = service.update_status()["last_failure"]
    assert failure["kind"] == f"{CAUSE} [unavailable]" and failure["cause"] == CAUSE
    assert (paths.data_dir / STATE_FILE_NAME).is_file()

    # HTTP: 503 update_check_unavailable, never a 500.
    with TestClient(create_api_app(service, api_token=API_TOKEN)) as client:
        response = client.post(
            "/v1/operations/system.update_check", json={"arguments": {}}, headers=HEADERS
        )
    assert response.status_code == 503
    assert response.json()["detail"] == {"error": "update_check_unavailable", "message": CAUSE}

    # MCP: the tool fails with the same status, code and sentence in its text.
    server = create_mcp_server(service)
    tool = _mcp(server, "operation_call", {"operation": "system.update_check", "arguments": {}})
    assert tool.is_error
    text = tool.content[0].text
    detail = json.loads(text.split(": ", 1)[1])
    assert detail == {"status": 503, "error": "update_check_unavailable", "message": CAUSE}
    status = _mcp(server, "system_update_status", {})
    assert status.structured_content["last_failure"]["cause"] == CAUSE

    # The terminal: exit 2 and the cause.
    assert cli.main(["automation", "call", "system.update_check"]) == 2
    assert CAUSE in capsys.readouterr().err
    assert cli.main(["update-check"]) == 2
    assert f"update check: unavailable: {CAUSE} [unavailable]" in capsys.readouterr().err
    assert len(github.requests) >= 4
