"""v0.7.72 (part A): scheduled update checks on every interface, and the API server's scheduler.

``system.update_status`` reads the shared state (``update-check-state.json``) without contacting
GitHub, through the catalog, the dispatch, MCP, HTTP and the CLI; ``system.update_check`` checks
the saved release channel and records its outcome; ``settings.update`` validates the two new
settings; the API server runs due checks on a daemon thread that defers while draining, never
takes the writer lease and stops on shutdown. Every check is a fake (no network).
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from mcp import Client

import beatneat.automation.service as service_module
from beatneat import cli
from beatneat.application.update_check import UpdateCheckResult
from beatneat.application.update_schedule import (
    STATE_FILE_NAME,
    UpdateCheckScheduler,
    UpdateCheckStateStore,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths
from beatneat.providers.http import ProviderHttpError

pytestmark = pytest.mark.allow_loopback

TOKEN = "update-status-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_PAGE = "https://github.com/DanTheRealMan/beatneat/releases/tag/"


def _newer_prerelease() -> UpdateCheckResult:
    return UpdateCheckResult(
        status="prerelease_available",
        current_version="0.7.71",
        latest_version="9.9.9",
        release_url=f"{_PAGE}v9.9.9",
        summary="A newer pre-release v9.9.9 is available.",
        prerelease=True,
        channel="prerelease",
    )


class FakeChecker:
    """Replaces ``ReleaseUpdateChecker`` in the service: records the channel, never connects."""

    channels: ClassVar[list[str]] = []
    # 0.7.72 part C: the token source each checker was given (None: no token configured).
    token_sources: ClassVar[list[object]] = []
    outcome: ClassVar[UpdateCheckResult | Exception] = _newer_prerelease()

    def __init__(
        self,
        requester: object = None,
        *,
        releases: str = "prerelease",
        github_token: object = None,
    ) -> None:
        self.releases = releases
        type(self).channels.append(releases)
        type(self).token_sources.append(github_token)

    def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> UpdateCheckResult:
        outcome = type(self).outcome
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def fake_checker(monkeypatch: pytest.MonkeyPatch) -> type[FakeChecker]:
    FakeChecker.channels = []
    FakeChecker.token_sources = []
    FakeChecker.outcome = _newer_prerelease()
    monkeypatch.setattr(service_module, "ReleaseUpdateChecker", FakeChecker)
    return FakeChecker


@pytest.fixture
def paths(tmp_path: Path) -> AppPaths:
    return AppPaths.from_base(tmp_path / "app")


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


# 0.7.95: 30 s, not 5 s. The scheduler's first check records into the state file (written
# with an fsync); on the loaded CI runners one fsync waited longer than 5 s (v0.7.94 run).
def _until(predicate: Callable[[], bool], seconds: float = 30.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def _record(paths: AppPaths, *, hours_ago: float = 1.0) -> None:
    UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME).record_success(
        "prerelease",
        _newer_prerelease(),
        at=datetime.now(UTC) - timedelta(hours=hours_ago),
        trigger="scheduled",
    )


def test_the_catalog_declares_a_read_only_status_and_the_network_check() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    status = catalog["system.update_status"]
    assert not (status.uses_network or status.mutates_database or status.mutates_media)
    assert "without contacting GitHub" in status.summary
    check = catalog["system.update_check"]
    assert check.uses_network and "update_check_releases" in check.summary


def test_every_interface_reads_the_update_status(
    service: AutomationService,
    paths: AppPaths,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _record(paths)

    direct = service.update_status()
    assert direct["schedule"] == "daily" and direct["releases"] == "prerelease"
    assert direct["last_result"]["status"] == "prerelease_available"
    assert direct["newer_release"]["version"] == "9.9.9"
    assert direct["newer_release"]["installer_offered"] is False
    assert direct["update_available"] is False
    assert direct["next_check_reason"] == "interval"
    assert direct["scheduler"]["running"] is False
    assert direct["state"] == "ok"

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.get("/v1/system/update-status", headers=HEADERS)
        assert response.status_code == 200
        assert response.json()["last_result"] == direct["last_result"]
        assert client.get("/v1/system/update-status").status_code == 401
        generic = client.post(
            "/v1/operations/system.update_status", json={"arguments": {}}, headers=HEADERS
        )
        assert generic.status_code == 200
        assert generic.json()["newer_release"] == direct["newer_release"]

    tool = _mcp(create_mcp_server(service), "system_update_status", {})
    assert not tool.is_error
    assert tool.structured_content["newer_release"] == direct["newer_release"]

    assert service.invoke("system.update_status", {})["last_check_at"] == direct["last_check_at"]

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    assert cli.main(["automation", "call", "system.update_status"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["newer_release"] == direct["newer_release"]
    assert cli.main(["update-check", "--status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["newer_release"] == direct["newer_release"]
    assert status["scheduler"]["running"] is False


def test_system_update_check_uses_the_saved_channel_and_records_the_outcome(
    service: AutomationService, paths: AppPaths, fake_checker: type[FakeChecker]
) -> None:
    result = service.invoke("system.update_check", {})
    assert result["status"] == "prerelease_available"
    assert fake_checker.channels == ["prerelease"]
    record = UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME).load().record("prerelease")
    assert record.trigger == "manual" and record.result is not None

    service.update_settings({"update_check_releases": "final"})
    fake_checker.outcome = ProviderHttpError("down", status=503, retryable=True)
    with pytest.raises(ProviderHttpError):
        service.check_for_update()
    assert fake_checker.channels == ["prerelease", "final"]
    final = UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME).load().record("final")
    assert final.failures == 1 and final.failure is not None and "503" in final.failure


def test_the_terminal_command_checks_the_saved_channel_or_its_option(
    paths: AppPaths,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import beatneat.application.update_check as update_check_module

    seen: list[str] = []

    class TerminalChecker(FakeChecker):
        def __init__(
            self,
            requester: object = None,
            *,
            releases: str = "prerelease",
            github_token: object = None,
        ) -> None:
            seen.append(releases)

    FakeChecker.outcome = _newer_prerelease()
    monkeypatch.setattr(update_check_module, "ReleaseUpdateChecker", TerminalChecker)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    assert cli.main(["update-check"]) == 0
    output = capsys.readouterr().out
    assert "update status: prerelease_available" in output
    assert f"release page: {_PAGE}v9.9.9" in output
    assert cli.main(["update-check", "--releases", "final"]) == 0
    assert seen == ["prerelease", "final"]
    record = UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME).load().record("final")
    assert record.trigger == "manual"

    FakeChecker.outcome = ProviderHttpError("down", status=None, retryable=True)
    assert cli.main(["update-check"]) == 2
    assert "update check: unavailable" in capsys.readouterr().err
    failed = UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME).load().record("prerelease")
    assert failed.failures == 1


def test_settings_update_validates_the_update_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS).json()
        assert (current["update_check_schedule"], current["update_check_releases"]) == (
            "daily",
            "prerelease",
        )
        for changes in (
            {"update_check_schedule": "hourly"},
            {"update_check_schedule": None},
            {"update_check_releases": "beta"},
        ):
            refused = client.patch("/v1/settings", json={"changes": changes}, headers=HEADERS)
            assert refused.status_code == 400, changes
        accepted = client.patch(
            "/v1/settings",
            json={"changes": {"update_check_schedule": "weekly", "update_check_releases": "final"}},
            headers=HEADERS,
        )
        assert accepted.status_code == 200
    server = create_mcp_server(service)
    assert _mcp(server, "settings_update", {"changes": {"update_check_schedule": "never"}}).is_error
    updated = service.invoke("settings.update", {"changes": {"update_check_schedule": "startup"}})
    assert updated["update_check_schedule"] == "startup"
    assert service.update_status()["releases"] == "final"


def test_the_api_server_scheduler_runs_a_due_check_and_stops_on_close(
    paths: AppPaths, fake_checker: type[FakeChecker], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AutomationService, "update_check_start_delay_seconds", 0.0)
    service = AutomationService.open(paths)
    reports: list[str] = []
    try:
        scheduler = service.start_update_scheduler(report=reports.append)
        assert service.start_update_scheduler() is scheduler  # one per service
        store = UpdateCheckStateStore(paths.data_dir / STATE_FILE_NAME)
        assert _until(lambda: store.load().record("prerelease").trigger == "scheduled")
        status = service.update_status()
        assert status["scheduler"]["running"] is True
        assert status["scheduler"]["where"] == "api_server"
        assert status["next_check_reason"] == "interval"
        assert reports and "pre-release v9.9.9" in reports[0]
        # The scheduler never takes the writer lease.
        assert service.writer_lease is None
    finally:
        service.close()
    assert not scheduler.running
    assert fake_checker.channels == ["prerelease"]


def test_a_draining_server_defers_scheduled_checks(
    paths: AppPaths, fake_checker: type[FakeChecker], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AutomationService, "update_check_start_delay_seconds", 0.0)
    service = AutomationService.open(paths)
    service.writer_readiness = SimpleNamespace(draining=True)
    try:
        scheduler = service.start_update_scheduler()
        assert _until(lambda: scheduler.status()["last_outcome"] is not None)
        assert scheduler.status()["last_outcome"] == "deferred while the server drains"
        assert fake_checker.channels == []
    finally:
        assert service.stop_update_scheduler(timeout=5)
        service.close()


def test_a_short_lived_server_never_checks(
    paths: AppPaths, fake_checker: type[FakeChecker], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first decision waits 30 seconds after start; stopping earlier checks nothing."""

    assert AutomationService.update_check_start_delay_seconds == 30.0
    waiting = threading.Event()
    delays: list[float | None] = []
    start_scheduler = UpdateCheckScheduler.start

    def observe_start(scheduler: UpdateCheckScheduler) -> None:
        wait_for_wake = scheduler._wake.wait

        def observe_wait(timeout: float | None = None) -> bool:
            delays.append(timeout)
            waiting.set()
            return wait_for_wake(timeout)

        monkeypatch.setattr(scheduler._wake, "wait", observe_wait)
        start_scheduler(scheduler)

    monkeypatch.setattr(UpdateCheckScheduler, "start", observe_start)
    service = AutomationService.open(paths)
    try:
        scheduler = service.start_update_scheduler()
        assert waiting.wait(30)
    finally:
        service.close()
    assert delays == [30.0]
    assert scheduler._thread is not None and not scheduler._thread.is_alive()
    assert fake_checker.channels == []


def test_the_api_command_starts_the_scheduler_and_stops_it_at_exit(
    paths: AppPaths, fake_checker: type[FakeChecker], monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    monkeypatch.setenv("BEATNEAT_API_TOKEN", TOKEN)
    seen: dict[str, Any] = {}

    def fake_run(server: Any) -> None:
        with TestClient(server.config.app) as client:
            seen["status"] = client.get("/v1/system/update-status", headers=HEADERS).json()

    monkeypatch.setattr(uvicorn.Server, "run", fake_run)
    stopped: list[bool] = []
    original_stop = AutomationService.stop_update_scheduler

    def recording_stop(self: AutomationService, *, timeout: float = 5.0) -> bool:
        result = original_stop(self, timeout=timeout)
        stopped.append(self.update_scheduler is not None and not self.update_scheduler.running)
        return result

    monkeypatch.setattr(AutomationService, "stop_update_scheduler", recording_stop)

    assert cli.main(["automation", "api", "--port", "8797"]) == 0

    assert seen["status"]["scheduler"]["running"] is True
    assert stopped and all(stopped)
    assert fake_checker.channels == []  # the 30-second start delay: no check in a short run
