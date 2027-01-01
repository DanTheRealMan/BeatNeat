"""0.8.62: one close policy for every job a desktop window started.

Closing the window always pauses the runs of its own automation services at their next safe
point (they can't go on without the window), and applies "When you close the window during a
server job" to the runs it started or continued on the automation server: keep them running
there (the provisional default), or send each one Pause. ``DesktopServer`` follows every run it
submits or continues until it sees the run end. Fake operations and a fake server only.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.desktop_server import (
    DesktopServer,
    DesktopServerDisconnected,
    FollowedRuns,
)
from beatneat.automation.lanes import LanePolicy
from beatneat.automation.runs import OperationRunManager
from beatneat.config import DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE, UserSettings
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.close_policy import (
    CloseReport,
    apply_close_policy,
    pause_local_runs,
    pause_server_runs,
)


def _until(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class _Research:
    """``library.deep_research`` that waits at its second track until let go."""

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.reached: list[str] = []

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        hooks = {} if controls is None else controls.hooks("research")
        cancelled = hooks.get("is_cancelled", lambda: False)
        items: list[dict[str, Any]] = []
        skipped: list[str] = []
        for index, path in enumerate(str(item) for item in arguments["paths"]):
            if cancelled():
                skipped.append(path)
                continue
            self.reached.append(path)
            if index == 1:
                assert self.gate.wait(10)
            outcome = {"disposition": "review_required", "run_id": f"r{index}"}
            items.append(outcome)
            if "progress" in hooks:
                hooks["progress"](index, Path(path), outcome)
        return {"items": items, "count": len(items), "cancelled": bool(skipped)}


@pytest.fixture
def manager(tmp_path: Path) -> Any:
    engine = create_database(tmp_path / "inventory.sqlite3")
    research = _Research()
    runs = OperationRunManager(
        engine=engine,
        activity=ActivityRegistry(
            effects={"library.deep_research": "writes database"}, lanes=LanePolicy()
        ),
        invoke=research.invoke,
        catalog=lambda: frozenset({"library.deep_research"}),
        flush_seconds=0.02,
    )
    runs.serve()
    try:
        yield runs, research
    finally:
        research.gate.set()
        runs.stop()
        engine.dispose()


@pytest.mark.parametrize("choice", ["keep_running", "pause"])
def test_closing_pauses_the_windows_own_runs_whatever_the_setting(
    manager: Any, choice: str
) -> None:
    runs, research = manager
    paths = ["C:/Music/a.mp3", "C:/Music/b.mp3", "C:/Music/c.mp3"]
    run_id = runs.submit("library.deep_research", {"paths": paths}, transport="desktop")["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    real = runs.pause_live_runs

    def pause_then_let_go() -> list[str]:
        # The Pause is asked while the second track is in progress; then it finishes.
        asked = real()
        research.gate.set()
        return asked

    runs.pause_live_runs = pause_then_let_go
    report = apply_close_policy(choice, [runs], followed=FollowedRuns(), wait_seconds=10.0)

    assert report.local_paused == [run_id] and not report.local_still_running
    document = runs.document(run_id)
    assert document["status"] == "paused"
    # 0.8.64: the closing window's pause, told apart from the user's Pause ("paused").
    assert document["stop_reason"] == "closing"
    # The third track was not started; Continue goes on from it.
    assert research.reached == paths[:2]
    assert document["controls"]["resume"]


def test_a_pause_asked_in_memory_by_the_user_stays_the_users(manager: Any) -> None:
    runs, research = manager
    paths = ["C:/Music/a.mp3", "C:/Music/b.mp3", "C:/Music/c.mp3"]
    run_id = runs.submit("library.deep_research", {"paths": paths}, transport="desktop")["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    assert runs.pause_live(run_id)
    # The window then closes: the Pause asked first stays the user's.
    assert runs.pause_live_runs() == [run_id]
    research.gate.set()
    assert runs.wait_live(run_id, 10.0)
    document = runs.document(run_id)
    assert (document["status"], document["stop_reason"]) == ("paused", "paused")


def test_a_local_run_that_does_not_reach_its_safe_point_in_time_is_reported(
    manager: Any,
) -> None:
    runs, research = manager
    run_id = runs.submit(
        "library.deep_research",
        {"paths": ["C:/Music/a.mp3", "C:/Music/b.mp3"]},
        transport="desktop",
    )["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    report = CloseReport()
    pause_local_runs([runs], report, wait_seconds=0.0)
    assert report.local_still_running == [run_id] and not report.local_paused


class _Server(DesktopServer):
    """A DesktopServer whose requests go to an in-memory run store (no network)."""

    def __init__(self, followed: FollowedRuns, *, can_pause: bool = True) -> None:
        holder = LeaseHolder(kind="automation API server", process_id=1, holder="here:1:x")
        super().__init__(Path("inventory.sqlite3"), holder, ("127.0.0.1", 9), "x")
        self.followed = followed
        self.status = "running"
        self.can_pause = can_pause
        self.requests: list[tuple[str, str, float | None]] = []

    def _document(self) -> dict[str, Any]:
        return {
            "run_id": "run-1",
            "operation": "library.identify",
            "status": self.status,
            "controls": {"pause": self.can_pause and self.status == "running"},
        }

    def _request(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        self.requests.append((method, path.split("?")[0], timeout))
        if path.endswith("/pause"):
            self.status = "paused"
        return self._document()


def test_desktop_server_follows_the_runs_it_starts_until_they_end() -> None:
    followed = FollowedRuns()
    server = _Server(followed)
    server.submit("library.identify", {"paths": ["a"]})
    assert [run.run_id for run in followed.runs()] == ["run-1"]
    assert followed.runs()[0].can_pause is True
    server.get("run-1")
    assert followed.runs()
    server.status = "completed"
    server.get("run-1")
    assert not followed.runs()

    # A run continued from here is followed too; one only read (another client's) is not.
    server.status = "running"
    server.get("run-1")
    assert not followed.runs()
    server.resume("run-1", None)
    assert [run.run_id for run in followed.runs()] == ["run-1"]


@pytest.mark.parametrize("reply", ["accepted", "lost", "different_run"])
@pytest.mark.parametrize("operation", ["review.apply.bulk_execute", "review.undo"])
def test_closing_pauses_the_exact_confirmed_review_run(
    monkeypatch: pytest.MonkeyPatch, operation: str, reply: str
) -> None:
    followed = FollowedRuns()
    server = _Server(followed)
    server._review_acquisition = 1
    request = server._request
    report = CloseReport()

    def exchange(method: str, path: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        document = request(method, path, *args, **kwargs)
        if path.startswith("/v1/desktop/review/requests/"):
            if method == "POST" and reply == "lost":
                raise DesktopServerDisconnected("Lost the admission reply")
            if method == "POST" and reply == "different_run":
                return document
            document["request_state"] = "started"
        run_id = server.requests[0][1].rsplit("/", 1)[1]
        return {**document, "run_id": run_id, "operation": operation}

    def close(run_id: str) -> None:
        pause_server_runs("pause", report, followed=followed)
        assert report.server_paused == [run_id]

    monkeypatch.setattr(server, "_request", exchange)
    result = server.run_operation(
        operation, {}, progress=lambda *_: None, on_run=close, identified_review=True
    )
    assert result["desktop_paused_run_id"] == report.server_paused[0]
    assert [path for method, path, _ in server.requests if method == "POST"] == [
        f"/v1/desktop/review/requests/{report.server_paused[0]}",
        f"/v1/operations/runs/{report.server_paused[0]}/pause",
    ]
    assert not followed.runs()


def test_review_completed_during_a_disconnect_is_forgotten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    followed = FollowedRuns()
    server = _Server(followed)
    server._review_acquisition = 1

    def exchange(method: str, path: str, *_args: Any) -> dict[str, Any]:
        if path.startswith("/v1/operations/runs/"):
            assert len(followed.runs()) == 1
            raise DesktopServerDisconnected("Lost contact while waiting")
        run_id = path.rsplit("/", 1)[1]
        if method == "POST":
            return {"run_id": run_id, "status": "running"}
        return {"request_state": "started", "run_id": run_id, "status": "completed", "result": {}}

    monkeypatch.setattr(server, "_request", exchange)
    server.run_operation(
        "review.undo",
        {},
        progress=lambda *_: None,
        reconnect_while=lambda: True,
        identified_review=True,
    )
    assert not followed.runs()


def test_pause_it_sends_one_pause_with_a_short_timeout_and_keep_running_sends_none() -> None:
    followed = FollowedRuns()
    server = _Server(followed)
    server.submit("library.identify", {"paths": ["a"]})

    kept = CloseReport()
    pause_server_runs("keep_running", kept, followed=followed, timeout=2.5)
    assert kept.server_kept == ["run-1"] and not kept.server_paused
    assert all(not path.endswith("/pause") for _method, path, _timeout in server.requests)

    server.submit("library.identify", {"paths": ["a"]})
    paused = CloseReport()
    pause_server_runs("pause", paused, followed=followed, timeout=2.5)
    pauses = [request for request in server.requests if request[1].endswith("/pause")]
    assert pauses == [("POST", "/v1/operations/runs/run-1/pause", 2.5)]
    assert paused.server_paused == ["run-1"] and server.status == "paused"
    assert not followed.runs()


def test_a_run_that_cannot_hold_part_way_or_does_not_answer_keeps_running() -> None:
    followed = FollowedRuns()
    one_step = _Server(followed, can_pause=False)
    one_step.submit("library.fingerprint", {"paths": ["a"]})
    report = CloseReport()
    pause_server_runs("pause", report, followed=followed)
    assert report.server_kept == ["run-1"]
    assert all(not path.endswith("/pause") for _method, path, _timeout in one_step.requests)

    silent = _Server(followed)
    silent.submit("library.identify", {"paths": ["a"]})

    def unanswered(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise TimeoutError("no answer")

    silent.pause_for_close = unanswered  # type: ignore[method-assign]
    report = CloseReport()
    pause_server_runs("pause", report, followed=followed)
    assert report.server_unanswered == ["run-1"] and not followed.runs()


def test_the_default_is_one_provisional_constant() -> None:
    assert DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE == "keep_running"
    assert UserSettings().server_job_on_window_close == DEFAULT_SERVER_JOB_ON_WINDOW_CLOSE
    assert UserSettings(server_job_on_window_close="pause").server_job_on_window_close == "pause"
    with pytest.raises(ValueError):
        UserSettings.model_validate({"server_job_on_window_close": "stop"})


def test_user_pause_already_stored_before_close_keeps_its_origin(
    manager: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Codex T1013b: a Pause another client stored before the window closed was saved as the
    # window's ``closing`` when the owner had not read it yet.
    runs, research = manager
    poll_controls = runs._poll_controls
    monkeypatch.setattr(runs, "_poll_controls", lambda: None)
    paths = [str(tmp_path / f"{name}.mp3") for name in ("a", "b", "c")]
    run_id = runs.submit("library.deep_research", {"paths": paths}, transport="desktop")["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    row = runs._require_row(run_id)
    assert runs._request_control(run_id, "pause", row.segment)
    assert runs.pause_live_runs() == [run_id]
    poll_controls()
    research.gate.set()
    assert runs.wait_live(run_id, 10.0)
    saved = runs.document(run_id)
    assert (saved["status"], saved["stop_reason"]) == ("paused", "paused")


def test_continue_never_names_a_schedule(manager: Any, tmp_path: Path) -> None:
    # Codex T1013b: only the schedule that started a run names itself in its arguments.
    runs, research = manager
    paths = [str(tmp_path / f"{name}.mp3") for name in ("a", "b", "c")]
    run_id = runs.submit("library.deep_research", {"paths": paths}, transport="desktop")["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    assert runs.pause_live(run_id)
    research.gate.set()
    assert runs.wait_live(run_id, 10.0)
    with pytest.raises(ValueError, match='There is no argument "_scheduled_by"'):
        runs.resume(run_id, {"_scheduled_by": "overnight_measure"})
    assert runs.document(run_id)["status"] == "paused"


# ---- Codex T1013c -------------------------------------------------------------------------------
def _second_track(manager: Any, tmp_path: Path) -> tuple[Any, Any, str]:
    runs, research = manager
    paths = [str(tmp_path / f"{name}.mp3") for name in ("a", "b", "c")]
    run_id = runs.submit("library.deep_research", {"paths": paths}, transport="desktop")["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    return runs, research, run_id


def _last_finished(runs: Any) -> dict[str, Any]:
    """Activity's last finished run. A run's end reaches Activity just after the run's waiters
    wake, so a slow machine (GitHub's hosted runner) can read it a moment early: wait for it."""

    assert _until(lambda: runs._activity.snapshot()["last_finished"] is not None)
    return runs._activity.snapshot()["last_finished"]  # type: ignore[no-any-return]


def _paused(runs: Any, research: Any, run_id: str) -> dict[str, Any]:
    research.gate.set()
    assert runs.wait_live(run_id, 10.0)
    document = runs.document(run_id)
    assert document["status"] == "paused", document["status"]
    return document  # type: ignore[no-any-return]


@pytest.mark.parametrize("origin", ["schedule_window", "schedule_disabled"])
def test_the_schedules_pause_is_kept_on_the_run_with_its_origin(
    manager: Any, tmp_path: Path, origin: str
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    answer = runs.pause(run_id, origin=origin)
    assert (answer["control"], answer["pause_origin"]) == ("pause", origin)
    document = _paused(runs, research, run_id)
    assert document["stop_reason"] == origin and document["paused_at"]
    assert document["pause_origin"] is None


def test_a_pause_names_only_the_user_or_the_schedule(manager: Any, tmp_path: Path) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    with pytest.raises(ValueError, match="origin"):
        runs.pause(run_id, origin="drain")
    research.gate.set()


@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        ("schedule_disabled", "user", "paused"),  # the user's Pause replaces the schedule's
        ("user", "schedule_window", "paused"),  # the schedule's never replaces the user's
    ],
)
def test_the_users_pause_wins_over_the_schedules_in_this_process(
    manager: Any, tmp_path: Path, first: str, second: str, reason: str
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    runs.pause(run_id, origin=first)
    runs.pause(run_id, origin=second)
    assert _paused(runs, research, run_id)["stop_reason"] == reason


def test_a_pause_stored_by_another_process_keeps_its_origin(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    poll_controls = runs._poll_controls
    monkeypatch.setattr(runs, "_poll_controls", lambda: None)
    segment = runs._require_row(run_id).segment
    assert runs._request_control(run_id, "pause", segment, "schedule_window")
    row = runs._require_row(run_id)
    assert (row.control, row.pause_origin) == ("pause", "schedule_window")
    # Another schedule Pause changes nothing; the run takes the stored one.
    assert not runs._request_control(run_id, "pause", segment, "schedule_disabled")
    poll_controls()
    assert runs.document(run_id)["pause_origin"] == "schedule_window"
    document = _paused(runs, research, run_id)
    assert document["stop_reason"] == "schedule_window"
    assert runs._require_row(run_id).pause_origin is None


def test_a_stored_user_pause_replaces_a_stored_schedule_pause(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    poll_controls = runs._poll_controls
    monkeypatch.setattr(runs, "_poll_controls", lambda: None)
    segment = runs._require_row(run_id).segment
    assert runs._request_control(run_id, "pause", segment, "schedule_disabled")
    poll_controls()
    assert runs._request_control(run_id, "pause", segment, "user")
    assert not runs._request_control(run_id, "pause", segment, "schedule_window")
    poll_controls()
    assert _paused(runs, research, run_id)["stop_reason"] == "paused"


@pytest.mark.parametrize("way_out", ["drain", "closing"])
@pytest.mark.parametrize("stored", ["user", "schedule_window", "schedule_disabled"])
def test_a_writers_way_out_gives_way_to_a_pause_stored_before_it(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, way_out: str, stored: str
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    monkeypatch.setattr(runs, "_poll_controls", lambda: None)
    segment = runs._require_row(run_id).segment
    assert runs._request_control(run_id, "pause", segment, stored)
    if way_out == "drain":
        assert runs.stop_all_for_drain() == [run_id]
    else:
        assert runs.pause_live_runs() == [run_id]
    document = _paused(runs, research, run_id)
    assert document["stop_reason"] == ("paused" if stored == "user" else stored)


def test_a_cancel_stored_before_a_drain_still_wins(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    monkeypatch.setattr(runs, "_poll_controls", lambda: None)
    segment = runs._require_row(run_id).segment
    assert runs._request_control(run_id, "pause", segment, "user")
    assert runs._request_control(run_id, "cancel", segment)
    assert runs.stop_all_for_drain() == [run_id]
    research.gate.set()
    assert runs.wait_live(run_id, 10.0)
    assert runs.document(run_id)["status"] == "cancelled"


# ---- Codex T1013d -------------------------------------------------------------------------------
def test_a_users_pause_accepted_while_the_pause_is_written_wins(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.db.operation_run_repository import OperationRunRepository

    entered, proceed = threading.Event(), threading.Event()
    original = OperationRunRepository.stored_pause_origin

    def held_up(repository: Any, run_id: str, *, segment: int) -> str | None:
        entered.set()
        assert proceed.wait(10)
        return original(repository, run_id, segment=segment)

    monkeypatch.setattr(OperationRunRepository, "stored_pause_origin", held_up)
    runs, research, run_id = _second_track(manager, tmp_path)
    try:
        assert runs.pause(run_id, origin="schedule_window")["pause_origin"] == "schedule_window"
        research.gate.set()
        assert entered.wait(10)
        accepted = runs.pause(run_id)
        assert accepted["outcome"] == "requested" and accepted["pause_origin"] == "user"
    finally:
        proceed.set()
    assert runs.wait_live(run_id, 10.0)
    document = runs.document(run_id)
    assert (document["stop_reason"], document["segments"][-1]["stop_reason"]) == (
        "paused",
        "paused",
    )


def test_a_users_pause_after_the_cutoff_makes_the_schedules_pause_theirs(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.db.operation_run_repository import OperationRunRepository

    runs, research, run_id = _second_track(manager, tmp_path)
    original = OperationRunRepository.update
    answers: list[dict[str, Any]] = []
    asked = threading.Event()

    def update(repository: Any, run: str, **fields: Any) -> None:
        # The pause's own write, after its stop reason was settled: the user's Pause comes now.
        if fields.get("status") == "paused" and not asked.is_set():
            asked.set()
            thread = threading.Thread(target=lambda: answers.append(runs.pause(run_id)))
            thread.start()
            thread.join(0.5)
        original(repository, run, **fields)

    monkeypatch.setattr(OperationRunRepository, "update", update)
    runs.pause(run_id, origin="schedule_window")
    research.gate.set()
    assert runs.wait_live(run_id, 10.0)
    assert _until(lambda: bool(answers))
    assert answers[0]["outcome"] == "paused_by_you"
    document = runs.document(run_id)
    assert (document["stop_reason"], document["segments"][-1]["stop_reason"]) == (
        "paused",
        "paused",
    )


@pytest.mark.parametrize("origin", ["schedule_window", "schedule_disabled"])
def test_pausing_a_run_the_schedule_paused_makes_it_the_users(
    manager: Any, tmp_path: Path, origin: str
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    runs.pause(run_id, origin=origin)
    assert _paused(runs, research, run_id)["stop_reason"] == origin
    answer = runs.pause(run_id)
    assert answer["outcome"] == "paused_by_you"
    assert (answer["stop_reason"], answer["segments"][-1]["stop_reason"]) == ("paused", "paused")
    # A Pause of the user's on their own pause is refused as before.
    with pytest.raises(ValueError, match="already paused"):
        runs.pause(run_id)


def test_the_schedules_continue_and_pause_refuse_a_run_that_moved_on(
    manager: Any, tmp_path: Path
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    with pytest.raises(ValueError, match="moved on"):
        runs.pause(run_id, origin="schedule_window", segment=2)
    runs.pause(run_id, origin="schedule_window")
    document = _paused(runs, research, run_id)
    assert document["segment"] == 1
    with pytest.raises(ValueError, match="moved on"):
        runs.resume(run_id, segment=2, stop_reasons={"schedule_window"})
    with pytest.raises(ValueError, match="moved on"):
        runs.resume(run_id, segment=1, stop_reasons={"schedule_disabled"})
    assert runs.document(run_id)["status"] == "paused"
    assert runs.resume(run_id, segment=1, stop_reasons={"schedule_window"})["segment"] == 2


def test_a_pause_stored_for_a_moved_on_segment_is_refused(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    monkeypatch.setattr(runs, "_live", lambda _run_id: None)
    with pytest.raises(ValueError, match="moved on"):
        runs.pause(run_id, origin="schedule_disabled", segment=5)
    assert runs._require_row(run_id).control is None
    research.gate.set()


def test_the_schedules_continue_refuses_a_run_with_a_users_pause(
    manager: Any, tmp_path: Path
) -> None:
    runs, research, run_id = _second_track(manager, tmp_path)
    runs.pause(run_id)
    _paused(runs, research, run_id)
    with pytest.raises(ValueError, match="paused by you"):
        runs.resume(run_id, segment=1, stop_reasons={"paused"})
    assert runs.document(run_id)["status"] == "paused"


def test_an_interrupted_run_keeps_the_users_pause_it_never_reached(tmp_path: Path) -> None:
    from beatneat.db.operation_run_repository import OperationRunRepository

    engine = create_database(tmp_path / "interrupted.sqlite3")
    try:
        with engine.begin() as connection:
            runs = OperationRunRepository(connection)
            for run_id, origin in (("a" * 32, "user"), ("b" * 32, "schedule_window")):
                runs.insert(
                    run_id=run_id,
                    operation="library.tempo_key.batch.measure",
                    lane="research",
                    status="running",
                    transport="schedule",
                    arguments={},
                    items=[],
                    owner="elsewhere:1:fixture",
                    owner_process_id=1,
                    progress={},
                )
                assert runs.request_control(run_id, "pause", segment=1, origin=origin)
            assert sorted(runs.mark_interrupted(keep_owner="here:2:fixture")) == [
                "a" * 32,
                "b" * 32,
            ]
            users, schedules = runs.get("a" * 32), runs.get("b" * 32)
        assert users is not None and schedules is not None
        assert (users.status, users.control, users.pause_origin) == ("interrupted", None, "user")
        assert (schedules.control, schedules.pause_origin) == (None, None)
    finally:
        engine.dispose()


@pytest.mark.parametrize("by_user", [True, False], ids=["user", "schedule"])
def test_activity_says_a_users_pause_of_a_scheduled_run_waits_for_them(
    manager: Any, tmp_path: Path, by_user: bool
) -> None:
    from beatneat.application.overnight_measure import USER_PAUSE_NOTE
    from beatneat.automation.runs import SCHEDULED_BY

    runs, research = manager
    paths = [str(tmp_path / f"{name}.mp3") for name in ("a", "b", "c")]
    arguments = {"paths": paths, SCHEDULED_BY: "overnight_measure"}
    run_id = runs.submit("library.deep_research", arguments, transport="desktop")["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    if by_user:
        runs.pause(run_id)
    else:
        runs.pause(run_id, origin="schedule_window")
    _paused(runs, research, run_id)
    last = _last_finished(runs)
    assert last["outcome"] == "paused"
    assert last.get("note") == (USER_PAUSE_NOTE if by_user else None)


def test_a_run_of_a_reused_process_number_is_interrupted(manager: Any, tmp_path: Path) -> None:
    import os
    import socket

    from beatneat.db.operation_run_repository import OperationRunRepository

    runs, _research = manager
    run_id = "e" * 32

    def insert(repository: OperationRunRepository) -> None:
        repository.insert(
            run_id=run_id,
            operation="library.tempo_key.batch.measure",
            lane="research",
            status="running",
            transport="schedule",
            arguments={},
            items=[],
            # This process's number, but not one of its run managers: an earlier program.
            owner=f"{socket.gethostname()}:{os.getpid()}:earlier",
            owner_process_id=os.getpid(),
            progress={},
        )

    runs._write(insert)
    document = runs.document(run_id)
    assert (document["status"], document["interrupted_reason"]) == (
        "interrupted",
        "process_ended",
    )


# ---- Codex T1013e -------------------------------------------------------------------------------
@pytest.mark.parametrize("after_decision", [False, True], ids=["before-cutoff", "after-cutoff"])
def test_a_live_pause_of_the_users_is_never_lost_at_the_cutoff(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, after_decision: bool
) -> None:
    from beatneat.automation import runs as runs_module
    from beatneat.automation.runs import SCHEDULED_BY
    from beatneat.db.operation_run_repository import OperationRunRepository

    runs, research = manager
    reached, release = threading.Event(), threading.Event()
    run_id = ""
    if after_decision:
        stronger = runs_module._stronger

        def hold_after_the_decision(origin: str | None, than: str | None) -> bool:
            state = runs._live(run_id)
            if state is not None and state.pause_decided and not reached.is_set():
                reached.set()
                assert release.wait(10)
            return stronger(origin, than)

        monkeypatch.setattr(runs_module, "_stronger", hold_after_the_decision)
    else:
        stored = OperationRunRepository.stored_pause_origin

        def hold_before_the_decision(repository: Any, run: str, *, segment: int) -> str | None:
            reached.set()
            assert release.wait(10)
            return stored(repository, run, segment=segment)

        monkeypatch.setattr(OperationRunRepository, "stored_pause_origin", hold_before_the_decision)
    paths = [str(tmp_path / f"{index}.mp3") for index in range(3)]
    arguments = {"paths": paths, SCHEDULED_BY: "overnight_measure"}
    run_id = runs.submit("library.deep_research", arguments, transport="desktop")["run_id"]
    try:
        assert _until(lambda: len(research.reached) == 2)
        runs.pause(run_id, origin="schedule_window")
        research.gate.set()
        assert reached.wait(10)
        # The desktop's in-memory Pause (no database read or write) is acknowledged.
        assert runs.pause_live(run_id)
    finally:
        release.set()
    assert runs.wait_live(run_id, 10.0)
    runs._settle(run_id)
    document = runs.document(run_id)
    assert (
        document["status"],
        document["stop_reason"],
        document["segments"][-1]["stop_reason"],
    ) == ("paused", "paused", "paused")
    stored = runs._require_row(run_id)
    assert (stored.stop_reason, stored.segments[-1]["stop_reason"]) == ("paused", "paused")


def test_activity_reads_the_users_hold_from_the_run(manager: Any, tmp_path: Path) -> None:
    from beatneat.application.overnight_measure import USER_PAUSE_NOTE
    from beatneat.automation.runs import SCHEDULED_BY

    runs, research = manager
    paths = [str(tmp_path / f"{index}.mp3") for index in range(3)]
    arguments = {"paths": paths, SCHEDULED_BY: "overnight_measure"}
    run_id = runs.submit("library.deep_research", arguments, transport="desktop")["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    runs.pause(run_id, origin="schedule_disabled")
    _paused(runs, research, run_id)
    assert _last_finished(runs).get("note") is None
    # A Pause of the user's after the schedule's: Activity says so, read from the run.
    assert runs.pause(run_id)["outcome"] == "paused_by_you"
    assert runs._activity.snapshot()["last_finished"].get("note") == USER_PAUSE_NOTE


def test_a_run_records_the_writer_lease_it_runs_under(manager: Any, tmp_path: Path) -> None:
    runs, research = manager
    runs.writer_identity = lambda: "fixture-host:1:lease-one"
    runs_id = runs.submit(
        "library.deep_research",
        {"paths": [str(tmp_path / f"{name}.mp3") for name in ("a", "b", "c")]},
        transport="desktop",
    )["run_id"]
    assert _until(lambda: len(research.reached) == 2)
    assert runs._require_row(runs_id).progress["writer"] == "fixture-host:1:lease-one"
    runs.pause(runs_id)
    _paused(runs, research, runs_id)
    runs.writer_identity = lambda: "fixture-host:1:lease-two"
    research.reached.clear()
    runs.resume(runs_id)
    assert runs.wait_live(runs_id, 10.0)
    assert runs._require_row(runs_id).progress["writer"] == "fixture-host:1:lease-two"


def _lease_row(runs: Any, holder: str | None) -> None:
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).isoformat()

    def write(repository: Any) -> None:
        repository.connection.exec_driver_sql("DELETE FROM writer_leases")
        if holder is not None:
            repository.connection.exec_driver_sql(
                "INSERT INTO writer_leases (id, holder, kind, process_id, acquired_at, "
                "heartbeat_at) VALUES (1, ?, 'server', 1, ?, ?)",
                (holder, stamp, stamp),
            )

    runs._write(write)


def test_the_schedules_changes_need_this_process_to_hold_the_lease(
    manager: Any, tmp_path: Path
) -> None:
    import os
    import socket

    runs, research, run_id = _second_track(manager, tmp_path)
    _lease_row(runs, "another-computer:1:lease")
    with runs.fenced(), pytest.raises(ValueError, match="writer lease"):
        runs.pause(run_id, origin="schedule_window", segment=1)
    assert runs.document(run_id)["control"] is None
    runs.pause(run_id, origin="schedule_window")
    _paused(runs, research, run_id)
    with runs.fenced(), pytest.raises(ValueError, match="writer lease"):
        runs.resume(run_id, segment=1, stop_reasons=("schedule_window",))
    assert runs.document(run_id)["status"] == "paused"
    # T1013f: this computer and process number under another lease is not this process's lease.
    runs.writer_identity = lambda: f"{socket.gethostname()}:{os.getpid()}:lease"
    _lease_row(runs, f"{socket.gethostname()}:{os.getpid()}:another-lease")
    with runs.fenced(), pytest.raises(ValueError, match="writer lease"):
        runs.resume(run_id, segment=1, stop_reasons=("schedule_window",))
    assert runs.document(run_id)["status"] == "paused"
    # This process holds it: the schedule's Continue goes ahead.
    _lease_row(runs, f"{socket.gethostname()}:{os.getpid()}:lease")
    research.reached.clear()
    with runs.fenced():
        runs.resume(run_id, segment=1, stop_reasons=("schedule_window",))
    assert runs.wait_live(run_id, 10.0)
    assert runs.document(run_id)["segment"] == 2


# ---- Claude T1013f ------------------------------------------------------------------------------
@pytest.mark.parametrize("way_out", ["closing", "drain"])
def test_a_users_live_pause_after_the_cutoff_wins_over_a_writers_way_out(
    manager: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, way_out: str
) -> None:
    from beatneat.automation import runs as runs_module
    from beatneat.automation.runs import SCHEDULED_BY

    runs, research = manager
    reached, release = threading.Event(), threading.Event()
    run_id = ""
    stronger = runs_module._stronger

    def hold_after_the_decision(origin: str | None, than: str | None) -> bool:
        state = runs._live(run_id)
        if state is not None and state.pause_decided and not reached.is_set():
            reached.set()
            assert release.wait(10)
        return stronger(origin, than)

    monkeypatch.setattr(runs_module, "_stronger", hold_after_the_decision)
    paths = [str(tmp_path / f"{index}.mp3") for index in range(3)]
    arguments = {"paths": paths, SCHEDULED_BY: "overnight_measure"}
    run_id = runs.submit("library.deep_research", arguments, transport="desktop")["run_id"]
    try:
        assert _until(lambda: len(research.reached) == 2)
        if way_out == "closing":
            assert runs.pause_live(run_id, closing=True)
        else:
            assert runs.stop_all_for_drain() == [run_id]
        research.gate.set()
        assert reached.wait(10)
        # Too late for who asked: the user's Pause is carried into the pause being made.
        assert runs.pause_live(run_id)
    finally:
        release.set()
    assert runs.wait_live(run_id, 10.0)
    runs._settle(run_id)
    document = runs.document(run_id)
    assert (document["status"], document["stop_reason"]) == ("paused", "paused")
    assert runs._require_row(run_id).stop_reason == "paused"


def test_a_busy_database_is_waited_out_inside_the_fence(
    manager: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    from beatneat.db.operation_run_repository import OperationRunRepository

    runs, _research = manager
    tries: list[int] = []
    original = OperationRunRepository.lease_holder_locked

    def busy_twice(repository: Any) -> str | None:
        tries.append(1)
        if len(tries) <= 2:
            raise OperationalError("UPDATE writer_leases", {}, Exception("database is locked"))
        return original(repository)

    monkeypatch.setattr(OperationRunRepository, "lease_holder_locked", busy_twice)
    with runs.fenced():
        assert runs._write(lambda _repository: "written") == "written"
    assert len(tries) == 3
