"""Desktop for Check matched tracks against MusicBrainz (0.8.61): the Tools entry, the window's
overview and estimate, and a check that outlives its window: start, close the window, the run
still runs, reopen, Pause and Continue; a status poll never disables the controls. Over a fake
service (no network, no file)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from beatneat.automation.musicbrainz_recheck_runs import RECHECK_START
from beatneat.ui.musicbrainz_recheck_dialog import (
    MusicBrainzRecheckDialog,
    overview_text,
    run_text,
)
from beatneat.ui.operation_run_job import OperationRunJob
from beatneat.ui.tool_catalog import TOOLS_BY_KEY, tool_steps
from beatneat.ui.tool_run import READ_ONLY_STEP_NAMES, STEP_CHOOSE, STEP_RUN

_RUN = "r" * 32
_LIBRARY = {
    "run_id": None,
    "status": None,
    "match_age": "90_days",
    "lookups_enabled": True,
    "destination": {"service": "musicbrainz.org", "requests_per_second": 1.0},
    "library": {"matched_count": 1234, "due_count": 456},
}


class _Runs:
    background = False
    stops = 0

    def stop(self) -> None:
        self.stops += 1


class FakeService:
    """The run calls of ``OperationRunJob``: one check that runs until it is paused."""

    def __init__(self) -> None:
        self.operation_runs = _Runs()
        self.calls: list[str] = []
        self.run: dict[str, Any] = {}

    def derived_writes_allowed(self) -> bool:
        return True

    def set_run(self, status: str, **controls: bool) -> dict[str, Any]:
        self.run = {
            "run_id": _RUN,
            "operation": RECHECK_START,
            "status": status,
            "progress": {"done": 45, "total": 456, "percent": 10.0, "eta_seconds": 120.0},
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
        return self.set_run("cancelled", resume=True)


class _Call(QObject):
    """``OperationCall`` with canned status answers, delivered at once."""

    succeeded = Signal(str, object)
    failed = Signal(str, str)
    busy_changed = Signal(bool)

    def __init__(self, answer: dict[str, Any]) -> None:
        super().__init__()
        self.answer = answer
        self.calls: list[dict[str, Any]] = []
        self.busy = False

    def call(self, operation: str, arguments: dict[str, Any]) -> bool:
        self.calls.append(dict(arguments))
        self.succeeded.emit(operation, dict(self.answer))
        return True


def _job(service: FakeService) -> OperationRunJob:
    return OperationRunJob(
        None,  # type: ignore[arg-type]
        lambda: service,  # type: ignore[arg-type,return-value]
        RECHECK_START,
        key="musicbrainz_recheck",
        label="Checking matched tracks against MusicBrainz",
    )


def test_the_tool_is_listed_as_a_read_only_tag_tool_with_its_own_help() -> None:
    from beatneat.ui.help_topics import help_topic

    entry = TOOLS_BY_KEY["musicbrainz_recheck"]
    assert entry.name == "Check matched tracks against MusicBrainz"
    assert entry.group == "tags" and entry.opens == "dialog" and entry.writes is False
    assert tool_steps("musicbrainz_recheck") == READ_ONLY_STEP_NAMES
    assert help_topic(entry.help_topic).topic_id == "musicbrainz-recheck"


def test_the_overview_estimate_and_run_sentences_are_plain() -> None:
    assert overview_text(_LIBRARY) == (
        "1,234 tracks are matched to MusicBrainz; 456 are due (matches older than 90 days). "
        "Requests go to musicbrainz.org at 1 request per second: about 8 min."
    )
    mirror = {**_LIBRARY, "destination": {"service": "mirror", "requests_per_second": 10}}
    assert "your MusicBrainz mirror at 10 requests per second: less than a minute" in (
        overview_text(mirror)
    )
    assert run_text({"status": None}) == "No check has run yet."
    assert run_text(
        {
            "status": "paused",
            "stop_reason": "musicbrainz_unavailable",
            "result": {"checked_count": 3, "due_count": 9, "proposed_count": 1},
        }
    ) == (
        "MusicBrainz is not answering, so the check paused. Continue when it answers again. "
        "Checked 3 of 9; 1 proposal waits in Review."
    )
    # Stop keeps the run for Continue (paused, stop_reason stopped): it says stopped.
    assert run_text({"status": "paused", "stop_reason": "stopped"}) == (
        "The check was stopped. Continue checks the tracks left."
    )
    # The run paused itself because its writer went (a closing window, a writer change).
    assert run_text({"status": "paused", "stop_reason": "writer_unavailable"}) == (
        "The check paused because the Library's writer changed. Continue goes on with the "
        "tracks left."
    )


def test_the_check_outlives_its_window_and_reopening_shows_it(qtbot: Any) -> None:
    service = FakeService()
    job = _job(service)
    counts = _Call(_LIBRARY)
    proposals = _Call({"run_id": _RUN, "items": [{"path": "C:/Library/a.mp3"}]})
    dialog = MusicBrainzRecheckDialog(job, counts, proposals)  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.start_button.isEnabled(), timeout=5_000)
    assert "1,234 tracks are matched" in dialog.overview.text()
    assert dialog.steps.current == STEP_CHOOSE
    assert not dialog.pause_button.isEnabled()

    dialog.start_button.click()
    qtbot.waitUntil(lambda: dialog.pause_button.isEnabled(), timeout=5_000)
    assert service.calls[0] == f"submit {RECHECK_START} {{'scope': {{'library': True}}}}"
    assert dialog.steps.current == STEP_RUN
    assert dialog.progress.value() == 10
    assert dialog.close_button.isEnabled()

    # Closing hides the window; the check (its job, which Home lists) runs on.
    dialog.close_button.click()
    assert not dialog.isVisible()
    assert job.active and job.run["status"] == "running"
    qtbot.waitUntil(lambda: "get" in service.calls, timeout=5_000)

    # Reopened, the window shows the running check; a status poll never disables Pause.
    dialog.show()
    assert dialog.isVisible() and dialog.pause_button.isEnabled()
    assert not dialog.start_button.isEnabled()
    job.poll()
    assert not job.command_pending
    assert dialog.pause_button.isEnabled()
    changed: list[object] = []
    dialog.proposals_changed.connect(changed.append)
    dialog.pause_button.click()
    qtbot.waitUntil(lambda: dialog.continue_button.isEnabled(), timeout=5_000)
    assert "pause" in service.calls
    assert job.run["status"] == "paused"
    # The pause ended the segment: Review gets the new proposals, and the counts are read again.
    assert proposals.calls[-1]["proposed_only"] is True
    assert proposals.calls[-1]["include_library"] is False
    assert changed and str(changed[-1][0]).endswith("a.mp3")  # type: ignore[index]
    assert dialog.review_button.isEnabled()

    dialog.continue_button.click()
    qtbot.waitUntil(lambda: dialog.pause_button.isEnabled(), timeout=5_000)
    assert service.calls.count("resume") == 1
    job.shutdown()
    dialog.shutdown()


def test_a_check_an_earlier_session_left_paused_is_followed_and_continued(qtbot: Any) -> None:
    service = FakeService()
    service.set_run("paused", cancel=True, resume=True)
    job = _job(service)
    counts = _Call(
        {
            **_LIBRARY,
            "run_id": _RUN,
            "status": "paused",
            "counts": {"checked_count": 45, "due_count": 456, "proposed_count": 3},
        }
    )
    dialog = MusicBrainzRecheckDialog(job, counts, _Call({"run_id": _RUN, "items": []}))  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.continue_button.isEnabled(), timeout=5_000)
    assert job.run["run_id"] == _RUN
    assert not dialog.start_button.isEnabled()
    dialog.continue_button.click()
    qtbot.waitUntil(lambda: "resume" in service.calls, timeout=5_000)
    job.shutdown()
    dialog.shutdown()


class _LiveRuns(_Runs):
    """A run of this window's own service (``pause_live`` / ``wait_live``)."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def pause_live(self, run_id: str) -> bool:
        self.asked.append(f"pause {run_id}")
        return True

    def wait_live(self, run_id: str, seconds: float) -> bool:
        self.asked.append(f"wait {run_id} {seconds}")
        return True


def test_closing_pauses_a_check_of_the_window_s_own_service_and_waits_for_it(qtbot: Any) -> None:
    service = FakeService()
    service.operation_runs = _LiveRuns()
    job = _job(service)
    job.start({"scope": {"library": True}})
    qtbot.waitUntil(lambda: job.run.get("status") == "running", timeout=5_000)
    assert job.pause_for_close(3.0) is True
    assert service.operation_runs.asked == [f"pause {_RUN}", f"wait {_RUN} 3.0"]
    job.shutdown()


def test_controls_go_where_the_writer_is_now() -> None:
    from beatneat.automation.desktop_server import DesktopServer
    from beatneat.ui.operation_run_job import _where_now

    local = FakeService()
    server = object.__new__(DesktopServer)
    # This window writes again (Take over writing): Continue goes to its own service.
    assert _where_now(server, lambda: local, lambda: server) is local  # type: ignore[arg-type]
    # This window lost the writer to the server: its controls go to the server.
    reader = FakeService()
    reader.derived_writes_allowed = lambda: False  # type: ignore[method-assign]
    assert _where_now(reader, lambda: reader, lambda: server) is server  # type: ignore[arg-type]
    # A writer nowhere: the run's own service keeps the call (and its refusal).
    assert _where_now(reader, lambda: reader, lambda: None) is reader  # type: ignore[arg-type]


class _SlowCall(_Call):
    """A call still running when the next one is asked for."""

    def __init__(self, answer: dict[str, Any]) -> None:
        super().__init__(answer)
        self.waiting: list[str] = []

    def call(self, operation: str, arguments: dict[str, Any]) -> bool:
        if self.busy:
            return False
        self.calls.append(dict(arguments))
        self.busy = True
        self.waiting.append(operation)
        return True

    def finish(self) -> None:
        self.busy = False
        self.succeeded.emit(self.waiting.pop(0), dict(self.answer))


def test_a_read_asked_for_during_one_is_queued_not_dropped(qtbot: Any) -> None:
    service = FakeService()
    service.set_run("running", pause=True, cancel=True)
    job = _job(service)
    job.run = dict(service.run)
    counts = _SlowCall(_LIBRARY)
    proposals = _SlowCall({"run_id": _RUN, "items": [{"path": "C:/Library/a.mp3"}]})
    dialog = MusicBrainzRecheckDialog(job, counts, proposals)  # type: ignore[arg-type]
    qtbot.addWidget(dialog)
    dialog.refresh_counts()
    dialog.refresh_counts()  # while the first runs
    dialog._read_proposals()
    dialog._read_proposals()  # the check ended during the read
    assert len(counts.calls) == 1 and len(proposals.calls) == 1
    counts.finish()
    proposals.finish()
    qtbot.waitUntil(lambda: len(counts.calls) == 2 and len(proposals.calls) == 2, timeout=5_000)
    # The follow-up read starts after the first one's proposals.
    assert proposals.calls[1]["offset"] == 1
    job.shutdown()
    dialog.shutdown()


def test_a_paused_check_of_an_earlier_session_is_followed_at_start(
    qtbot: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    import socket

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.operation_run_repository import OperationRunRepository
    from beatneat.ui.main_window import MainWindow

    stored = "c" * 32  # an operation run id is 32 hex digits
    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with sessions.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=stored,
            operation=RECHECK_START,
            lane="research",
            status="running",
            transport="desktop",
            arguments={"scope": {"library": True}},
            items=[],
            owner=f"{socket.gethostname()}:4194300:ended",
            owner_process_id=4194300,
        )
    attached: list[str] = []
    monkeypatch.setattr(
        OperationRunJob, "attach", lambda job, run_id: attached.append(run_id) or True
    )
    window = MainWindow(sessions)
    qtbot.addWidget(window)
    try:
        window.tools_wiring.follow_paused_musicbrainz_check()
        qtbot.waitUntil(lambda: attached == [stored], timeout=10_000)
        # The window's job is registered, so Home and the activity strip list the check.
        assert "musicbrainz_recheck" in {job.key for job in window.tool_jobs()}
    finally:
        window.close()


def test_draft_check_uses_document_counts_and_leaves_the_mirror_unnamed(qtbot: Any) -> None:
    from beatneat.messages import display_number, load_catalog, using_catalog

    service = FakeService()
    status = {
        **_LIBRARY,
        "destination": {"service": "mirror", "requests_per_second": 2.5},
        "lookups_enabled": False,
    }
    for language in ("de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            dialog = MusicBrainzRecheckDialog(_job(service), _Call(status), _Call({}))
            qtbot.addWidget(dialog)
            dialog.show()
            qtbot.waitUntil(lambda dialog=dialog: "456" in dialog.overview.text())
            assert dialog.windowTitle() != TOOLS_BY_KEY["musicbrainz_recheck"].name
            assert "musicbrainz.org" not in dialog.overview.text()
            assert "MusicBrainz" in dialog.overview.text()
            assert display_number(1234) in dialog.overview.text()
            assert "2,5" in dialog.overview.text() and "3 min" in dialog.overview.text()
            assert dialog.start_button.accessibleName() == dialog.start_button.text()
            assert not dialog.start_button.isEnabled()
            assert dialog.continue_button.text() != "Continue"
            assert "Check matched" not in dialog.start_button.text()
            assert "No check" not in dialog.status.text()
            for reason in ("stopped", "musicbrainz_unavailable", "writer_unavailable"):
                run = {
                    "status": "paused",
                    "stop_reason": reason,
                    "counts": {"checked_count": 100, "due_count": 456, "proposed_count": 1},
                }
                text = run_text(run)
                assert "100" in text and "456" in text and "1" in text
                assert "proposal waits" not in text and "Continue checks" not in text
            dialog.close()
    assert not service.calls
