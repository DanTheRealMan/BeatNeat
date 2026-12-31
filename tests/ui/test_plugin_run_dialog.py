"""Plugins that propose, phase 5 part 2: the desktop's Run action.

Settings > Plugins > Installed plugins > Run… opens Run a plugin for the selected enabled
plugin: Start submits ``library.plugins.run`` as an operation run, the shared Pause, Continue
and Cancel act on it, closing the dialog leaves it running, and what it found refreshes Review.
Closing the window pauses a run of the window's own process durably; a run on the automation
server follows ``server_job_on_window_close`` (keep it running by default). Over fake services
(no plugin code, no file).
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QObject, Signal

from beatneat.automation.plugin_runs import PLUGIN_RESULTS, PLUGIN_RUN
from beatneat.config import UserSettings
from beatneat.ui import plugin_run_dialog
from beatneat.ui.operation_run_job import OperationRunJob
from beatneat.ui.plugin_manager import InstalledPluginsPanel
from beatneat.ui.plugin_run_dialog import (
    PluginRunDialog,
    PluginRunWiring,
    contribution_label,
    results_text,
    run_text,
)
from beatneat.ui.server_job_on_close import (
    DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE,
    server_job_on_window_close,
)
from beatneat.ui.tool_server_service import ServerRuns

_RUN = "p" * 32
_PLUGIN = {
    "id": "example-tag-tidy",
    "name": "Example Tag Tidy",
    "version": "1.2.0",
    "state": "enabled",
    "badge": "From a plugin · Example Tag Tidy 1.2.0",
    "permissions": [],
    "contributions": [
        {"kind": "check", "key": "title-spacing", "name": "Titles with doubled spaces"},
        {"kind": "report", "key": "summary", "name": "Title tidiness summary"},
    ],
}


class _Runs:
    background = False

    def __init__(self) -> None:
        self.asked: list[str] = []

    def stop(self) -> None:
        return None

    def pause_live(self, run_id: str) -> bool:
        self.asked.append(f"pause {run_id}")
        return True

    def wait_live(self, run_id: str, seconds: float) -> bool:
        self.asked.append(f"wait {run_id} {seconds}")
        return True


class FakeService:
    """The run calls of ``OperationRunJob``: one plugin run that runs until it is paused."""

    def __init__(self) -> None:
        self.operation_runs = _Runs()
        self.calls: list[str] = []
        self.run: dict[str, Any] = {}

    def derived_writes_allowed(self) -> bool:
        return True

    def set_run(self, status: str, **controls: bool) -> dict[str, Any]:
        self.run = {
            "run_id": _RUN,
            "operation": PLUGIN_RUN,
            "status": status,
            "arguments": {"plugin_id": "example-tag-tidy", "contribution": "title-spacing"},
            "progress": {
                "done": 50,
                "total": 120,
                "percent": 41.7,
                "eta_seconds": 30.0,
                "unit_name": "tracks",
                "line": "50 of 120 tracks done · 42% · about 1 min left",
            },
            "controls": {"pause": False, "cancel": False, "resume": False, **controls},
        }
        return dict(self.run)

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        self.calls.append(f"submit {operation} {arguments}")
        return self.set_run("running", pause=True, cancel=True)

    def get_operation_run(self, run_id: str, *, items_limit: int) -> dict[str, Any]:
        self.calls.append("get")
        return dict(self.run)

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append("pause")
        return self.set_run("paused", cancel=True, resume=True)

    def resume_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append("resume")
        return self.set_run("running", pause=True, cancel=True)

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append("cancel")
        return self.set_run("cancelled")


class _Call(QObject):
    """``OperationCall`` with a canned answer, delivered at once."""

    succeeded = Signal(str, object)
    failed = Signal(str, str)
    busy_changed = Signal(bool)

    def __init__(self, answer: dict[str, Any]) -> None:
        super().__init__()
        self.answer = answer
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.busy = False

    def call(self, operation: str, arguments: dict[str, Any]) -> bool:
        self.calls.append((operation, dict(arguments)))
        self.succeeded.emit(operation, dict(self.answer))
        return True


_RESULTS = {
    "run_id": _RUN,
    "status": "paused",
    "counts": {"findings": 3, "evidence": 0, "proposals_in_review": 2},
    "report": None,
    "failed_batches": [],
    "items": [{"kind": "finding", "path": "C:/Music/Invented Band/Album/001.mp3"}],
}


def _job(service: FakeService) -> OperationRunJob:
    return OperationRunJob(
        None,  # type: ignore[arg-type]
        lambda: service,  # type: ignore[arg-type,return-value]
        PLUGIN_RUN,
        key="plugin_run",
        label="Running a plugin",
        unit="tracks",
    )


def test_the_close_seam_keeps_a_server_job_running_by_default() -> None:
    assert DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE == "keep_running"
    assert server_job_on_window_close(UserSettings()) == "keep_running"
    assert server_job_on_window_close(None) == "keep_running"
    # 0.8.62 integration: the seam reads "When you close the window during a server job".
    paused = UserSettings(server_job_on_window_close="pause")
    assert server_job_on_window_close(paused) == "pause"


def test_the_sentences_are_plain() -> None:
    assert contribution_label(_PLUGIN["contributions"][0]) == "Titles with doubled spaces (check)"
    assert run_text({}) == "No run yet."
    assert run_text({"status": "paused", "stop_reason": "writer_unavailable"}).startswith(
        "The run paused because this window may no longer write"
    )
    assert results_text(_RESULTS) == ("3 findings · 0 evidence items · 2 proposals wait in Review.")
    skipped = {**_RESULTS, "counts": {**_RESULTS["counts"], "skipped_tracks": 1}}
    assert results_text(skipped).endswith(" · 1 track skipped.")
    report = {**_RESULTS, "report": {"csv": "C:/Plugins/runs/x/summary.csv"}}
    assert results_text(report).endswith("The report was saved as summary.csv.")


def test_start_pause_continue_cancel_and_the_run_outlives_the_dialog(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = FakeService()
    job = _job(service)
    results = _Call(_RESULTS)
    selected = ["C:/Music/Invented Band/Album/001.mp3"]
    dialog = PluginRunDialog(job, results, selected_paths=lambda: selected)  # type: ignore[arg-type,return-value]
    qtbot.addWidget(dialog)
    dialog.show_plugin(_PLUGIN)
    dialog.show()
    assert dialog.contribution.count() == 2 and dialog.scope.count() == 2
    assert dialog.start_button.isEnabled() and not dialog.pause_button.isEnabled()
    dialog.scope.setCurrentIndex(1)
    assert dialog.arguments() == {
        "plugin_id": "example-tag-tidy",
        "contribution": "title-spacing",
        "scope": {"paths": selected},
    }
    dialog.scope.setCurrentIndex(0)

    dialog.start_button.click()
    qtbot.waitUntil(lambda: dialog.pause_button.isEnabled(), timeout=5_000)
    assert service.calls[0] == (
        f"submit {PLUGIN_RUN} {{'plugin_id': 'example-tag-tidy', "
        "'contribution': 'title-spacing', 'scope': {'library': True}}"
    )
    assert dialog.progress.value() == 42
    assert "50 of 120 tracks done" in dialog.status.text()
    assert not dialog.start_button.isEnabled()

    # Closing hides the dialog; the run (its job, which Home lists) runs on.
    dialog.close_button.click()
    assert not dialog.isVisible() and job.active
    dialog.show()

    changed: list[object] = []
    dialog.proposals_changed.connect(changed.append)
    dialog.pause_button.click()
    qtbot.waitUntil(lambda: dialog.continue_button.isEnabled(), timeout=5_000)
    assert "pause" in service.calls
    # The pause ended the segment: what it found is read, Review gets its proposals.
    assert results.calls[-1] == (PLUGIN_RESULTS, {"run_id": _RUN, "limit": 256})
    assert "2 proposals wait in Review" in dialog.found.text()
    assert changed and str(changed[-1][0]).endswith("001.mp3")  # type: ignore[index]
    assert dialog.review_button.isEnabled()

    dialog.continue_button.click()
    qtbot.waitUntil(lambda: dialog.pause_button.isEnabled(), timeout=5_000)
    assert service.calls.count("resume") == 1

    # Cancel asks first (the shared question), then discards the run's place.
    asked: list[str] = []

    def confirm(_parent: object, name: str, _run: object, **_keywords: object) -> bool:
        asked.append(name)
        return True

    monkeypatch.setattr("beatneat.ui.job_choices.confirm_run_cancel", confirm)
    dialog.cancel_button.click()
    qtbot.waitUntil(lambda: "cancel" in service.calls, timeout=5_000)
    assert asked == ["Running a plugin"]
    job.shutdown()
    dialog.shutdown()


class _Window(QObject):
    """Just enough of the main window for the wiring."""

    def __init__(self, service: FakeService) -> None:
        super().__init__()
        self.service = service
        self.jobs: list[object] = []
        self.servers: list[object] = []


class _Server:
    def __init__(self) -> None:
        self.controls: list[tuple[str, str]] = []

    def control(self, run_id: str, action: str) -> dict[str, Any]:
        self.controls.append((run_id, action))
        return {"outcome": "requested"}


def _wiring(window: _Window, server: _Server | None = None) -> PluginRunWiring:
    return PluginRunWiring(
        window,
        service_factory=lambda: window.service,
        server_factory=lambda: server,  # type: ignore[arg-type,return-value]
        register_job=window.jobs.append,
        session_factory=lambda: None,
        settings=lambda: UserSettings(),
    )


def test_closing_the_window_pauses_a_run_of_its_own_process_durably(qtbot: Any) -> None:
    service = FakeService()
    window = _Window(service)
    wiring = _wiring(window)
    job = wiring.job()
    assert window.jobs == [job.job]  # Home and the activity strip list it
    job.start({"plugin_id": "example-tag-tidy", "contribution": "title-spacing"})
    qtbot.waitUntil(lambda: job.run.get("status") == "running", timeout=5_000)
    wiring.shutdown()
    assert service.operation_runs.asked == [f"pause {_RUN}", f"wait {_RUN} 5.0"]


def test_a_server_run_follows_the_seam_on_close(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.desktop_server import DesktopServer

    for decision, expected in (("keep_running", []), ("pause", [(_RUN, "pause")])):
        service = FakeService()
        window = _Window(service)
        server = _Server()
        wiring = _wiring(window, server)
        job = wiring.job()
        # The run lives on the automation server (this window only follows it).
        there = object.__new__(DesktopServer)
        job._service = ServerRuns(service, there)  # type: ignore[arg-type]
        job.run = service.set_run("running", pause=True, cancel=True)
        monkeypatch.setattr(
            plugin_run_dialog, "server_job_on_window_close", lambda _settings, d=decision: d
        )
        wiring.shutdown()
        assert server.controls == expected, decision
        # A server run is never waited for here.
        assert service.operation_runs.asked == []


def test_the_manager_offers_run_for_an_enabled_plugin(qtbot: Any) -> None:
    opened: list[dict[str, Any]] = []
    panel = InstalledPluginsPanel(lambda: None, run=lambda plugin: opened.append(dict(plugin)))  # type: ignore[arg-type,return-value]
    qtbot.addWidget(panel.widget)
    panel._listed(
        {
            "plugins_allowed": "reviewed",
            "runtime": {"available": True},
            "plugins": [_PLUGIN, {**_PLUGIN, "id": "other-plugin", "state": "disabled"}],
        }
    )
    run = panel.buttons["run"]
    assert run.text() == "Run…"
    panel.select("example-tag-tidy")
    assert run.isEnabled()
    run.click()
    assert [plugin["id"] for plugin in opened] == ["example-tag-tidy"]
    panel.select("other-plugin")
    assert not run.isEnabled()
    # With Plugins allowed off nothing can run.
    panel._listed({"plugins_allowed": "off", "runtime": {"available": True}, "plugins": [_PLUGIN]})
    panel.select("example-tag-tidy")
    assert not run.isEnabled()
    # Without a Run action (no main window) the button is not shown.
    bare = InstalledPluginsPanel(lambda: None)  # type: ignore[arg-type,return-value]
    qtbot.addWidget(bare.widget)
    assert bare.buttons["run"].isHidden()
