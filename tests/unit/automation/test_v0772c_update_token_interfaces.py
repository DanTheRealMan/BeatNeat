"""v0.7.72 (part C): every interface checks with the GitHub token the same way, and never shows it.

``system.update_check`` (dispatch, HTTP, MCP, ``automation call``), the API server's scheduler and
``beatneat update-check`` resolve ``github_credential_ref`` through the one resolver path and
send the token to ``api.github.com`` only; ``system.update_status`` (and ``update-check
--status``) reports ``authenticated`` and never the token; a token that cannot be used is a
failure that names its cause (HTTP 502/503, never a 500). The credential store is an in-memory
``keyring`` module and GitHub a fake; nothing leaves the process.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import types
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
    GITHUB_CREDENTIAL_REFERENCE,
    JsonRequester,
    ReleaseUpdateChecker,
    UpdateCheckError,
)
from beatneat.application.update_schedule import STATE_FILE_NAME, UpdateCheckStateStore
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths
from beatneat.providers.http import HttpRequest, ProviderHttpError

GITHUB_TOKEN = "github_pat_TESTONLY_" + "z9Y8x7" * 10
API_TOKEN = "update-token-interfaces"
HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}
_PAGE = "https://github.com/DanTheRealMan/beatneat/releases/tag/"


class PasswordDeleteError(Exception):
    pass


def _install_keyring(
    monkeypatch: pytest.MonkeyPatch, values: dict[tuple[str, str], str]
) -> list[tuple[str, str]]:
    reads: list[tuple[str, str]] = []

    def get_password(service: str, username: str) -> str | None:
        reads.append((service, username))
        return values.get((service, username))

    errors = types.ModuleType("keyring.errors")
    errors.PasswordDeleteError = PasswordDeleteError  # type: ignore[attr-defined]
    module = types.ModuleType("keyring")
    module.get_password = get_password  # type: ignore[attr-defined]
    module.errors = errors  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "keyring", module)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    return reads


class PrivateGitHub:
    """A private repository: 404 without this token, the release list with it."""

    def __init__(self, error: ProviderHttpError | None = None) -> None:
        self.error = error
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        raise AssertionError("the pre-release channel reads only the list")

    def request_json_array(self, request: HttpRequest) -> list[object]:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if request.headers.get("Authorization") != f"Bearer {GITHUB_TOKEN}":
            raise ProviderHttpError("Provider returned HTTP 404.", status=404, retryable=False)
        return [
            {
                "tag_name": "v9.9.9",
                "html_url": _PAGE + "v9.9.9",
                "draft": False,
                "prerelease": True,
                "immutable": False,
                "assets": [],
            }
        ]


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> PrivateGitHub:
    """The real checker, wired to the fake GitHub, wherever an interface builds one."""

    fake = PrivateGitHub()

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


def _clean(*values: object) -> None:
    for value in values:
        text = value if isinstance(value, str) else json.dumps(value, default=repr)
        assert GITHUB_TOKEN not in text


def _state_text(paths: AppPaths) -> str:
    return (paths.data_dir / STATE_FILE_NAME).read_text(encoding="utf-8")


def test_the_catalog_names_the_token_path() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    assert "github_credential_ref" in catalog["system.update_check"].summary
    assert "api.github.com only" in catalog["system.update_check"].summary
    assert "authenticated" in catalog["system.update_status"].summary


def test_without_a_reference_the_check_is_anonymous_and_says_the_repository_is_private(
    service: AutomationService, github: PrivateGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _install_keyring(monkeypatch, {("mp3-cleaner", "github"): GITHUB_TOKEN})

    result = service.invoke("system.update_check", {})

    assert result["status"] == "no_release" and result["authenticated"] is False
    assert "the repository may be private" in result["summary"]
    assert "Authorization" not in github.requests[0].headers
    assert reads == []  # no reference: the credential store is never read
    assert service.update_status()["authenticated"] is False


@pytest.mark.allow_loopback
def test_system_update_check_sends_the_token_and_every_interface_reports_only_authenticated(
    service: AutomationService,
    paths: AppPaths,
    github: PrivateGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reads = _install_keyring(monkeypatch, {("mp3-cleaner", "github"): GITHUB_TOKEN})
    service.update_settings({"github_credential_ref": GITHUB_CREDENTIAL_REFERENCE})

    result = service.invoke("system.update_check", {})

    assert result["status"] == "prerelease_available" and result["authenticated"] is True
    assert result["release_url"] == _PAGE + "v9.9.9" and result["installer_url"] is None
    assert reads == [("mp3-cleaner", "github")]
    assert github.requests[0].headers["Authorization"] == f"Bearer {GITHUB_TOKEN}"
    status = service.update_status()
    assert status["authenticated"] is True
    assert status["last_result"]["authenticated"] is True
    _clean(result, status, _state_text(paths))

    with TestClient(create_api_app(service, api_token=API_TOKEN)) as client:
        http_status = client.get("/v1/system/update-status", headers=HEADERS).json()
        generic = client.post(
            "/v1/operations/system.update_check", json={"arguments": {}}, headers=HEADERS
        )
        settings = client.get("/v1/settings", headers=HEADERS).json()
    assert http_status["authenticated"] is True and generic.status_code == 200
    # Settings carry the reference, never the token.
    assert settings["github_credential_ref"] == GITHUB_CREDENTIAL_REFERENCE
    _clean(http_status, generic.text, settings)

    server = create_mcp_server(service)
    tool = _mcp(server, "system_update_status", {})
    assert not tool.is_error and tool.structured_content["authenticated"] is True
    _clean(tool.structured_content)

    assert cli.main(["update-check", "--status"]) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out)["authenticated"] is True
    assert cli.main(["update-check"]) == 0
    printed = capsys.readouterr()
    assert "github token sent: yes" in printed.out
    assert "update status: prerelease_available" in printed.out
    assert cli.main(["automation", "call", "system.update_check"]) == 0
    printed_call = capsys.readouterr()
    assert json.loads(printed_call.out)["authenticated"] is True
    _clean(printed.out, printed.err, printed_call.out, printed_call.err, _state_text(paths))
    assert all(
        request.headers.get("Authorization") == f"Bearer {GITHUB_TOKEN}"
        for request in github.requests
    )


@pytest.mark.allow_loopback
def test_a_token_that_cannot_be_read_names_the_cause_on_every_interface(
    service: AutomationService,
    paths: AppPaths,
    github: PrivateGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_keyring(monkeypatch, {})  # a reference, but nothing stored behind it
    service.update_settings({"github_credential_ref": GITHUB_CREDENTIAL_REFERENCE})

    with pytest.raises(UpdateCheckError) as raised:
        service.invoke("system.update_check", {})
    assert raised.value.kind == "credential_missing"
    assert github.requests == []  # never an anonymous check in its place
    failure = service.update_status()["last_failure"]
    assert failure["kind"].endswith("[credential_missing]")
    assert failure["cause"].startswith("No GitHub token is stored")

    with TestClient(create_api_app(service, api_token=API_TOKEN)) as client:
        response = client.post(
            "/v1/operations/system.update_check", json={"arguments": {}}, headers=HEADERS
        )
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "update_check_credential_missing"
    assert "No GitHub token is stored" in response.json()["detail"]["message"]

    server = create_mcp_server(service)
    tool = _mcp(server, "operation_call", {"operation": "system.update_check", "arguments": {}})
    # The MCP SDK reports a failed tool without its text (as for every operation); the cause
    # is in the shared state, which system_update_status reads.
    assert tool.is_error
    status = _mcp(server, "system_update_status", {})
    assert status.structured_content["last_failure"]["cause"].startswith(
        "No GitHub token is stored"
    )

    assert cli.main(["automation", "call", "system.update_check"]) == 2
    assert "No GitHub token is stored" in capsys.readouterr().err
    assert cli.main(["update-check"]) == 2
    error = capsys.readouterr().err
    assert "update check: unavailable" in error and "[credential_missing]" in error


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (ProviderHttpError("x", status=401, retryable=False), 502, "update_check_token_refused"),
        (
            ProviderHttpError("x", status=403, retryable=False, rate_limited=True),
            502,
            "update_check_rate_limited",
        ),
    ],
)
def test_a_refused_token_or_a_rate_limit_is_a_502_with_its_cause(
    service: AutomationService,
    paths: AppPaths,
    github: PrivateGitHub,
    monkeypatch: pytest.MonkeyPatch,
    error: ProviderHttpError,
    status: int,
    code: str,
) -> None:
    _install_keyring(monkeypatch, {("mp3-cleaner", "github"): GITHUB_TOKEN})
    service.update_settings({"github_credential_ref": GITHUB_CREDENTIAL_REFERENCE})
    github.error = error

    with TestClient(create_api_app(service, api_token=API_TOKEN)) as client:
        response = client.post(
            "/v1/operations/system.update_check", json={"arguments": {}}, headers=HEADERS
        )

    assert response.status_code == status
    assert response.json()["detail"]["error"] == code
    _clean(response.text, _state_text(paths), service.update_status())


@pytest.mark.allow_loopback
def test_settings_update_takes_a_reference_never_a_token(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=API_TOKEN)) as client:
        for changes in (
            {"github_credential_ref": GITHUB_TOKEN},
            {"github_credential_ref": "env:GITHUB_TOKEN"},
            {"github_token": GITHUB_TOKEN},
        ):
            refused = client.patch("/v1/settings", json={"changes": changes}, headers=HEADERS)
            assert refused.status_code == 400, changes
            _clean(refused.text)
        accepted = client.patch(
            "/v1/settings",
            json={"changes": {"github_credential_ref": GITHUB_CREDENTIAL_REFERENCE}},
            headers=HEADERS,
        )
        assert accepted.status_code == 200
    with pytest.raises(ValueError, match="Secret values cannot be stored"):
        service.update_settings({"github_token": GITHUB_TOKEN})
    assert _mcp(
        create_mcp_server(service),
        "settings_update",
        {"changes": {"github_credential_ref": GITHUB_TOKEN}},
    ).is_error
    cleared = service.invoke("settings.update", {"changes": {"github_credential_ref": None}})
    assert cleared["github_credential_ref"] is None


def test_the_server_scheduler_checks_with_the_token_and_wakes_on_a_new_reference(
    paths: AppPaths, github: PrivateGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_keyring(monkeypatch, {("mp3-cleaner", "github"): GITHUB_TOKEN})
    monkeypatch.setattr(AutomationService, "update_check_start_delay_seconds", 0.0)
    service = AutomationService.open(paths)
    store = UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME)

    def recorded(authenticated: bool) -> bool:
        result = store.load().record("prerelease").result
        return result is not None and result.authenticated is authenticated

    try:
        scheduler = service.start_update_scheduler()
        assert _until(lambda: recorded(False))  # the anonymous check: a private repository
        woke: list[bool] = []
        original_wake = scheduler.wake
        monkeypatch.setattr(scheduler, "wake", lambda: (woke.append(True), original_wake()))
        service.update_settings({"github_credential_ref": GITHUB_CREDENTIAL_REFERENCE})
        assert woke == [True]
        # A token was added: the anonymous result no longer counts, a check is due at once
        # (this process's minimum gap of one minute between two checks still applies).
        assert _until(
            lambda: (
                scheduler._last_plan is not None and scheduler._last_plan.reason == "token_changed"
            )
        )
    finally:
        service.close()
    assert github.requests and "Authorization" not in github.requests[0].headers


def _until(predicate: Callable[[], bool], seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_the_server_scheduler_sends_the_token_when_one_is_configured(
    paths: AppPaths, github: PrivateGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_keyring(monkeypatch, {("mp3-cleaner", "github"): GITHUB_TOKEN})
    monkeypatch.setattr(AutomationService, "update_check_start_delay_seconds", 0.0)
    service = AutomationService.open(paths)
    service.update_settings({"github_credential_ref": GITHUB_CREDENTIAL_REFERENCE})
    store = UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME)
    try:
        service.start_update_scheduler()
        assert _until(lambda: store.load().record("prerelease").result is not None)
        result = store.load().record("prerelease").result
        assert result is not None and result.authenticated is True
        assert result.status == "prerelease_available"
        assert service.update_status()["scheduler"]["running"] is True
    finally:
        service.close()
    assert github.requests[0].headers["Authorization"] == f"Bearer {GITHUB_TOKEN}"
    _clean(_state_text(paths))
