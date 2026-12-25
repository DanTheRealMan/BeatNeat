"""0.9.9: the checks and changes of Media servers as real runs: what a window that only reads
sends to the background server, up to the result it reads back."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi
from tests.unit.application.test_kodi_library import SERVER_ROOT, Setup, _setup
from tests.unit.application.test_v099h_kodi_clean import _songs

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.ui.media_servers_page import CheckControls, was_stopped
from beatneat.ui.tool_server_service import ToolServerService

pytestmark = pytest.mark.allow_loopback

CHECK = "media_servers.kodi.clean.preview"


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[tuple[Setup, FakeKodi]]:
    fake = FakeKodi().start()
    fake.library.sources = [SERVER_ROOT + "/"]
    built = _setup(tmp_path, [fake])
    try:
        yield built, fake
    finally:
        built.engine.dispose()
        fake.close()


@pytest.fixture
def service(
    tmp_path: Path, setup: tuple[Setup, FakeKodi], monkeypatch: pytest.MonkeyPatch
) -> Iterator[AutomationService]:
    library = setup[0].library
    kodi = SimpleNamespace(
        preview_clean=library.preview_clean,
        clean=library.clean,
        preview_covers=library.preview_covers,
    )
    monkeypatch.setattr(AutomationService, "_kodi", lambda _self: kodi)
    opened = AutomationService.open(seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-h").app_paths)
    # As in the server: each run on a thread of its own, so Cancel can reach it.
    opened.operation_runs.background = True
    try:
        yield opened
    finally:
        opened.close()


class _Server:
    """The connected server's client, without the network between."""

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.runs: list[dict[str, Any]] = []

    def submit(self, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        return self.service.submit_operation_run(operation, arguments, transport="desktop")

    def run_operation(
        self,
        operation: str,
        arguments: Mapping[str, Any],
        *,
        progress: Callable[[int, int, str], None],
        control: Callable[[], str | None] = lambda: None,
    ) -> dict[str, Any]:
        run_id = self.submit(operation, arguments)["run_id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            run = self.service.get_operation_run(run_id, items_limit=0, wait_seconds=0.1)
            if run["status"] not in {"queued", "running"}:
                self.runs.append(run)
                if run["status"] == "completed":
                    return dict(run["result"])
                assert run["status"] == "cancelled", run
                return {**(run["result"] or {}), "cancelled": True}
            counters = run["progress"] or {}
            progress(counters.get("done") or 0, counters.get("total") or 0, "")
            if control() == "cancel" and run["controls"].get("cancel"):
                self.service.cancel_operation_run(run_id)
        raise AssertionError("The run did not end.")


def test_clean_checks_and_runs_on_the_server(
    service: AutomationService, setup: tuple[Setup, FakeKodi]
) -> None:
    built, fake = setup
    _songs(built, fake, "A", 140, 120)
    server = _Server(service)
    routed = ToolServerService(None, server)  # type: ignore[arg-type]
    controls = CheckControls(lambda *_: None, lambda: False)
    ready = routed.invoke(CHECK, {"device": None, "every_song": True}, controls=controls)
    # Every song by name, not only the first ones.
    assert (ready["status"], ready["count"], len(ready["lines"])) == ("ready", 120, 120)
    done = server.run_operation(
        "media_servers.kodi.clean",
        {"confirmation_id": ready["confirmation_id"]},
        progress=lambda *_: None,
    )
    assert (done["status"], done["removed"]) == ("completed", 120) and fake.cleans == 1


@pytest.mark.parametrize("operation", [CHECK, "media_servers.kodi.covers.preview"])
def test_stop_cancels_the_run(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    started: list[bool] = []

    def slow(*_args: Any, is_cancelled: Any, progress: Any, **_options: Any) -> dict[str, Any]:
        started.append(True)
        deadline = time.monotonic() + 30
        while not is_cancelled() and time.monotonic() < deadline:
            progress(1, 2, "")
            time.sleep(0.02)
        return {"status": "stopped"}

    kodi = service._kodi()
    monkeypatch.setattr(kodi, "preview_clean", slow)
    monkeypatch.setattr(kodi, "preview_covers", slow)
    server = _Server(service)
    routed = ToolServerService(None, server)  # type: ignore[arg-type]
    controls = CheckControls(lambda *_: None, lambda: bool(started))
    arguments = {"folder": "M:/Music"} if operation != CHECK else {"every_song": True}
    result = routed.invoke(operation, arguments, controls=controls)
    assert was_stopped(result)
    (run,) = server.runs
    # Cancelled, never paused: a stopped check starts over, so nothing waits in Activity.
    assert run["status"] == "cancelled"


@pytest.mark.parametrize(
    "operation",
    ["library.playlists.catch_up.undo", "media_servers.jriver.playlists.repair.undo"],
)
def test_an_undo_is_accepted_as_a_run(service: AutomationService, operation: str) -> None:
    """The window follows both as runs. This one names a repair that never was."""

    run_id = service.submit_operation_run(operation, {"operation_id": "a" * 32})["run_id"]
    deadline = time.monotonic() + 60
    run: dict[str, Any] = {"status": "queued"}
    while run["status"] in {"queued", "running"} and time.monotonic() < deadline:
        run = service.get_operation_run(run_id, items_limit=0, wait_seconds=0.1)
    assert run["status"] == "refused", run
