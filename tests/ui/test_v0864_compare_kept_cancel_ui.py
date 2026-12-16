"""0.8.64 (T1017f): Duplicates' Cancel is kept first, settles its job, and never waits forever.

A real automation service, and a second one as the automation server, on a synthetic library:

* A Cancel answered after the comparison's result but before its thread ended settles the job
  (it stayed "Cancelling" with the progress gone).
* A Cancel of the window's automatic Continue of a pause it never saw names the comparison the
  service planned for it (it answered ``replaced`` and kept the progress).
* An answer that came before the comparison's result (``continued``, ``replaced``), or a failed
  Cancel, stays on the status line in front of the result and of the page read after it.
* A confirmed Cancel is kept on disk before it is sent: closing the window with one waiting
  behind another loses neither, and one that could not be kept is said plainly.
* The Cancel's worker is bounded: one that never answers is taken back, the window says so, and
  what waited for it goes on.
* With Cancel offered only from a settled pause (the fallback), a Cancel asked while a segment
  runs pauses it first and discards that exact pause.
* 0.8.64 (T1017g): the Cancel is kept in the cache folder at once (no service is built first)
  and sent only once kept; one the watchdog took back never lands; a control on its way without
  it may still apply, and the window says so and what it did not start; the take-back never
  waits on the window; a late Cancel names the comparison the service planned.
* 0.8.64 (T1017h): Cancels confirmed while a take-back settles are all sent, in order; the
  watchdog tests let it run out only once the Cancel was kept and sent.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0861_compare_continue_ui import _Answers, _use
from tests.ui.test_v0861_compare_continue_ui import _window as _duplicates_window
from tests.unit.automation.test_v0861_compare_continue import _library, _open

from beatneat.application.video_tracks import clear_video_track_memory
from beatneat.automation.duplicate_audit_memory import AUDIT_MEMORY
from beatneat.automation.duplicate_compare_checkpoint import ComparisonCheckpoint
from beatneat.ui import duplicates_controller, job_choices, thread_lifetime

_WAIT_MS = 20_000


@pytest.fixture
def services(tmp_path: Path) -> Iterator[tuple[Any, Any, str]]:
    """The window's service, the automation server's, and the comparison saved before."""

    paths, music = _library(tmp_path / "compare")
    desktop = _open(paths, music, scan=True)
    server = _open(paths, music)
    AUDIT_MEMORY.clear()
    clear_video_track_memory()
    try:
        saved = desktop.audit_duplicate_copies(patterns="compare")["comparison_id"]
        yield desktop, server, saved
    finally:
        server.close()
        desktop.close()
        AUDIT_MEMORY.clear()
        clear_video_track_memory()


def _wait(event: threading.Event) -> None:
    assert event.wait(_WAIT_MS / 1000), "the held step was never released"


def _finished(qtbot: Any, controller: Any) -> None:
    qtbot.waitUntil(lambda: not controller.busy(), timeout=_WAIT_MS)


def _window(qtbot: Any, tmp_path: Path, service: Any) -> tuple[Any, Any]:
    window = _duplicates_window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _finished(qtbot, controller)
    return window, controller


def _press_cancel(controller: Any) -> None:
    with job_choices.answer_with(cancel=True):
        bar = controller.compare_job.bar
        bar.refresh()
        assert bar.cancel()


def _status(service: Any) -> dict[str, Any]:
    return dict(service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"])


def _pause(service: Any, *, mode: str = "start_over", size: int = 2) -> dict[str, Any]:
    result = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint=mode, max_groups=size
    )
    assert result["paused"], result["checkpoint"]
    return dict(result["checkpoint"])


class _Held:
    """The window's service with steps held: a comparison's result once it returned, and a
    Cancel the window sends (until released). Keeping a Cancel on disk is never held."""

    def __init__(self, service: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self.real = service.audit_duplicate_copies
        self.returned, self.deliver = threading.Event(), threading.Event()
        self.cancel_sent, self.cancel_go = threading.Event(), threading.Event()
        self.cancel_go.set()
        self.fail_cancel = False
        self.results: list[dict[str, Any]] = []
        self.sent: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        monkeypatch.setattr(service, "audit_duplicate_copies", self)

    def __call__(self, **options: Any) -> Any:
        if options.get("patterns") == "compare":
            result = self.real(**{**options, "max_groups": 1})
            self.results.append(result)
            self.returned.set()
            _wait(self.deliver)
            return result
        if options.get("control") == "cancel":
            self.sent.append(options)
            self.cancel_sent.set()
            _wait(self.cancel_go)
            if self.fail_cancel:
                raise ValueError("Synthetic refusal of the control read.")
            answer = self.real(**options)
            self.answers.append(answer)
            return answer
        return self.real(**options)

    def release(self) -> None:
        self.deliver.set()
        self.cancel_go.set()


def _intents(service: Any) -> list[str]:
    folder = ComparisonCheckpoint(service.paths.cache_dir).intents_path
    return sorted(path.name for path in folder.glob("*.json")) if folder.is_dir() else []


def test_a_cancel_answered_after_the_result_but_before_its_thread_ended_settles_the_job(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop, server, _saved = services
    _pause(server)
    held = _Held(desktop, monkeypatch)
    held.cancel_go.clear()
    thread_may_end = threading.Event()
    real_run = duplicates_controller._Job.run

    def run_then_wait(job: Any) -> None:
        real_run(job)
        if job._kind == "audit" and held.returned.is_set():
            _wait(thread_may_end)

    monkeypatch.setattr(duplicates_controller._Job, "run", run_then_wait)
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        _press_cancel(controller)
        held.deliver.set()
        qtbot.waitUntil(lambda: controller._awaiting_answer is not None, timeout=_WAIT_MS)
        held.cancel_go.set()
        qtbot.waitUntil(lambda: controller._slots["control"].thread is None, timeout=_WAIT_MS)

        assert held.answers[0]["outcome"] == "cancelled"
        assert controller._awaiting_answer is None  # settled at once, its thread still ending
        thread_may_end.set()
        _finished(qtbot, controller)
        assert controller.compare_job.state not in {"running", "cancelling"}
        assert not _status(server)["exists"]
        assert "cancelled" in window.duplicates_workspace.status_label.text()
    finally:
        thread_may_end.set()
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_cancel_of_an_automatic_continue_names_the_comparison_the_service_planned(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop, server, saved = services
    held = _Held(desktop, monkeypatch)
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        assert controller._paused is None
        first = _pause(server)  # paused after the window's last read: it never saw it
        controller.refresh_after_scan()
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        nonce = controller._segment_nonce
        assert controller._segment_plans[nonce] == first["checkpoint_id"]

        _press_cancel(controller)
        qtbot.waitUntil(lambda: controller._slots["control"].thread is None, timeout=_WAIT_MS)
        held.release()
        _finished(qtbot, controller)

        assert held.sent[0]["checkpoint_id"] == first["checkpoint_id"]
        assert held.sent[0]["segment"] == nonce and held.sent[0]["intent"]
        assert held.answers[0]["outcome"] == "cancelled"
        assert not _status(server)["exists"]
        assert desktop.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


@pytest.mark.parametrize("first_came", ["continued", "replaced", "a_failure"])
def test_an_answer_before_the_result_stays_in_front_of_the_result_and_the_page(
    qtbot: Any,
    tmp_path: Path,
    services: tuple[Any, Any, str],
    monkeypatch: pytest.MonkeyPatch,
    first_came: str,
) -> None:
    desktop, server, _saved = services
    _pause(server)
    held = _Held(desktop, monkeypatch)
    window, controller = _window(qtbot, tmp_path, desktop)
    status = window.duplicates_workspace.status_label
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        if first_came == "continued":
            _pause(server, mode="continue", size=1)
        elif first_came == "replaced":
            _pause(server, size=4)
        else:
            held.fail_cancel = True
        _press_cancel(controller)
        qtbot.waitUntil(lambda: controller._slots["control"].thread is None, timeout=_WAIT_MS)
        held.release()
        _finished(qtbot, controller)

        words = "could not be discarded" if first_came == "a_failure" else "nothing was cancelled"
        assert words in status.text(), status.text()
        assert _status(server)["groups_done"] == (3 if first_came == "a_failure" else 4)
        assert _intents(desktop) == []  # a failed Cancel is taken back, never left to act later
        controller._read_saved_filters()
        _finished(qtbot, controller)
        assert words in status.text(), status.text()
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_closing_with_a_cancel_waiting_behind_another_loses_neither(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop, server, saved = services
    first = _pause(server)
    held = _Held(desktop, monkeypatch)
    held.cancel_go.clear()
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        assert controller._paused["checkpoint_id"] == first["checkpoint_id"]
        _press_cancel(controller)
        later = _pause(server, size=4)  # its start honoured the first Cancel (kept first)
        controller._read_saved_filters()
        qtbot.waitUntil(lambda: controller._slots["audit"].thread is None, timeout=_WAIT_MS)
        assert controller._paused["checkpoint_id"] == later["checkpoint_id"]
        _press_cancel(controller)  # waits behind the first one's control
        window.close()
        assert controller._closed

        assert not _status(server)["exists"]  # the next look honoured the second one
        assert desktop.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_closing_says_plainly_when_a_confirmed_cancel_could_not_be_kept(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop, server, _saved = services
    _pause(server)
    held = _Held(desktop, monkeypatch)
    held.cancel_go.clear()

    def refuse(_store: Any, **_named: Any) -> str:
        raise OSError("the cache folder refused the write")

    # 0.8.64 (T1017g): the window keeps it in the cache folder itself (no service is built).
    monkeypatch.setattr(ComparisonCheckpoint, "record_intent", refuse)
    said: list[str] = []
    monkeypatch.setattr(
        duplicates_controller, "close_notice", lambda _parent, text: said.append(text)
    )
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        _press_cancel(controller)
        window.close()

        assert said == [duplicates_controller.CANCEL_NOT_KEPT]
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_a_cancel_whose_worker_never_answers_is_taken_back_and_queued_work_goes_on(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop, server, _saved = services
    first = _pause(server)
    held = _Held(desktop, monkeypatch)
    held.cancel_go.clear()
    held.deliver.set()
    window, controller = _window(qtbot, tmp_path, desktop)
    said: list[str] = []
    real_status = window.duplicates_workspace.set_status

    def spy(text: str, *, error: str | None = None) -> None:
        said.append(text)
        real_status(text, error=error)

    monkeypatch.setattr(window.duplicates_workspace, "set_status", spy)
    try:
        _press_cancel(controller)
        qtbot.waitUntil(held.cancel_sent.is_set, timeout=_WAIT_MS)
        controller._start_compare("continue")  # waits for the Cancel's answer
        assert controller._after_cancel is not None
        # 0.8.64 (T1017h): the watchdog runs out only once the Cancel was kept and sent (a
        # 300 ms watchdog could run out while the kept Cancel was still being written).
        assert "intent" in held.sent[0]
        watch = controller._control_watch
        assert watch is not None and watch.isActive()
        watch.setInterval(300)
        watch.start()

        qtbot.waitUntil(lambda: bool(held.results), timeout=_WAIT_MS)
        _finished(qtbot, controller)

        assert any(duplicates_controller.CANCEL_UNCONFIRMED in text for text in said), said
        assert _intents(desktop) == []  # taken back: it never discards later
        current = _status(server)
        assert current["checkpoint_id"] == first["checkpoint_id"] and current["groups_done"] == 3
        held.cancel_go.set()  # the late answer changes nothing
        qtbot.waitUntil(lambda: bool(held.answers), timeout=_WAIT_MS)
        assert held.answers[0]["outcome"] == "withdrawn"
        assert _status(server)["groups_done"] == 3
    finally:
        held.release()
        qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=_WAIT_MS)
        _finished(qtbot, controller)
        window.close()


def test_with_cancel_only_from_a_pause_a_running_segment_pauses_first(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop, server, saved = services
    _pause(server)
    held = _Held(desktop, monkeypatch)
    monkeypatch.setattr(duplicates_controller, "CANCEL_WHILE_RUNNING", False)
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        _press_cancel(controller)
        assert held.sent == [] and controller._pause.is_set()
        held.release()
        _finished(qtbot, controller)

        own = held.results[0]["checkpoint"]
        assert held.sent[0]["segment"] == own["segment_id"]
        assert held.sent[0]["groups_done"] == own["groups_done"] == 3
        assert held.answers[0]["outcome"] == "cancelled"
        assert not _status(server)["exists"]
        assert "cancelled" in window.duplicates_workspace.status_label.text()
        assert desktop.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


# ---- 0.8.64 (T1017g) ---------------------------------------------------------------------------


def _said(window: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every status line the window shows from now on."""

    said: list[str] = []
    real_status = window.duplicates_workspace.set_status

    def spy(text: str, *, error: str | None = None) -> None:
        said.append(text)
        real_status(text, error=error)

    monkeypatch.setattr(window.duplicates_workspace, "set_status", spy)
    return said


class _SlowKeep:
    """Keeping the window's Cancel in the cache folder lands only when released (a slow
    disk); the comparison's own kept Cancels are not held."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.real = ComparisonCheckpoint.record_intent
        self.started, self.go, self.landed = threading.Event(), threading.Event(), threading.Event()
        self.kept: list[str] = []
        slow = self

        def record(store: ComparisonCheckpoint, **named: Any) -> str:
            if named.get("still_wanted") is None:
                return slow.real(store, **named)
            slow.started.set()
            _wait(slow.go)
            try:
                intent = slow.real(store, **named)
                slow.kept.append(intent)
                return intent
            finally:
                slow.landed.set()

        monkeypatch.setattr(ComparisonCheckpoint, "record_intent", record)


def test_a_late_cancel_of_an_automatic_continue_after_the_server_started_over_reaches_it(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window saw pause A; the server started over (B) and paused; the window's automatic
    Continue went on with B. Its Cancel named A, the pause it knew, and answered ``replaced``."""

    desktop, server, saved = services
    first = _pause(server)
    held = _Held(desktop, monkeypatch)
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        assert controller._paused["checkpoint_id"] == first["checkpoint_id"]
        second = _pause(server, size=2)  # start over: a comparison the window never saw
        controller.refresh_after_scan()
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        assert controller._segment_plans[controller._segment_nonce] == second["checkpoint_id"]

        _press_cancel(controller)
        qtbot.waitUntil(lambda: controller._slots["control"].thread is None, timeout=_WAIT_MS)
        held.release()
        _finished(qtbot, controller)

        assert held.sent[0]["checkpoint_id"] == second["checkpoint_id"]
        assert held.answers[0]["outcome"] == "cancelled"
        assert not _status(server)["exists"]
        assert desktop.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_a_cancel_is_never_sent_while_it_is_being_kept(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its sender waited KEEP_CANCEL_SECONDS for it and then sent the control without it: the
    control failed, the window said the progress stayed, and the Cancel that landed afterwards
    was never taken back (the next look discarded the pause)."""

    desktop, server, _saved = services
    first = _pause(server)
    held = _Held(desktop, monkeypatch)
    held.fail_cancel = True
    window, controller = _window(qtbot, tmp_path, desktop)
    slow = _SlowKeep(monkeypatch)
    monkeypatch.setattr(duplicates_controller, "KEEP_CANCEL_SECONDS", 0.2)
    said = _said(window, monkeypatch)
    try:
        _press_cancel(controller)
        _wait(slow.started)
        qtbot.wait(600)  # three times the sender's old wait
        assert held.sent == []
        slow.go.set()
        qtbot.waitUntil(lambda: controller._slots["control"].thread is None, timeout=_WAIT_MS)

        assert held.sent[0]["intent"] == slow.kept[0]
        assert any(duplicates_controller.CANCEL_FAILED in text for text in said), said
        assert _intents(desktop) == []  # taken back
        after = _status(server)  # a later look
        assert after["exists"] and after["groups_done"] == first["groups_done"]
    finally:
        slow.go.set()
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_a_cancel_the_watchdog_took_back_while_it_was_being_kept_never_lands(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop, server, _saved = services
    first = _pause(server)
    held = _Held(desktop, monkeypatch)
    window, controller = _window(qtbot, tmp_path, desktop)
    slow = _SlowKeep(monkeypatch)
    monkeypatch.setattr(duplicates_controller, "CONTROL_WATCHDOG_MS", 500)
    said = _said(window, monkeypatch)
    try:
        _press_cancel(controller)
        qtbot.waitUntil(
            lambda: any(duplicates_controller.CANCEL_UNCONFIRMED in text for text in said),
            timeout=_WAIT_MS,
        )
        assert held.sent == []
        assert _status(server)["exists"]  # as the window says

        slow.go.set()  # it would land now
        _wait(slow.landed)
        qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=_WAIT_MS)
        _finished(qtbot, controller)

        assert held.sent == [] and slow.kept == [] and _intents(desktop) == []
        after = _status(server)
        assert after["exists"] and after["groups_done"] == first["groups_done"]
    finally:
        slow.go.set()
        held.release()
        qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=_WAIT_MS)
        _finished(qtbot, controller)
        window.close()


def test_a_control_on_its_way_without_its_cancel_may_still_apply_and_says_what_was_not_started(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing could keep the Cancel, so its control went alone, and the watchdog stopped
    waiting for it: the window said "still paused" although the control could still discard
    the progress, and the comparison waiting for the answer was dropped without a word."""

    desktop, server, _saved = services
    _pause(server)
    held = _Held(desktop, monkeypatch)
    held.cancel_go.clear()
    held.deliver.set()
    window, controller = _window(qtbot, tmp_path, desktop)

    def refuse(_store: Any, **_named: Any) -> str:
        raise OSError("the cache folder refused the write")

    monkeypatch.setattr(ComparisonCheckpoint, "record_intent", refuse)
    said = _said(window, monkeypatch)
    try:
        _press_cancel(controller)
        qtbot.waitUntil(held.cancel_sent.is_set, timeout=_WAIT_MS)
        assert "intent" not in held.sent[0]  # nothing kept it: the control went alone
        controller._start_compare("continue")  # waits for the Cancel's answer
        assert controller._after_cancel is not None
        watch = controller._control_watch  # it runs out now, with the control on its way
        assert watch is not None and watch.isActive()
        watch.setInterval(300)
        watch.start()

        qtbot.waitUntil(
            lambda: any(duplicates_controller.CANCEL_MAY_APPLY in text for text in said),
            timeout=_WAIT_MS,
        )
        _finished(qtbot, controller)

        shown = [text for text in said if duplicates_controller.CANCEL_MAY_APPLY in text]
        assert duplicates_controller.NEXT_NOT_STARTED in shown[-1]
        assert not any(duplicates_controller.CANCEL_UNCONFIRMED in text for text in said)
        assert controller._after_cancel is None and held.results == []  # never run blindly
        held.cancel_go.set()  # the control on its way applies, as the window said it might
        qtbot.waitUntil(lambda: bool(held.answers), timeout=_WAIT_MS)
        assert held.answers[0]["outcome"] == "cancelled"
    finally:
        held.release()
        qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=_WAIT_MS)
        _finished(qtbot, controller)
        window.close()


def test_the_watchdogs_take_back_never_waits_on_the_window(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It was joined on the GUI thread for up to KEEP_CANCEL_SECONDS. It runs on its own now,
    and when it has had its time, what became of the Cancel is said to be not known."""

    desktop, server, _saved = services
    _pause(server)
    held = _Held(desktop, monkeypatch)
    held.cancel_go.clear()
    window, controller = _window(qtbot, tmp_path, desktop)
    blocked = threading.Event()
    real_take_back = duplicates_controller._KeptCancel.take_back

    def stuck(kept: Any, seconds: float) -> Any:
        _wait(blocked)
        return real_take_back(kept, seconds)

    monkeypatch.setattr(duplicates_controller._KeptCancel, "take_back", stuck)
    monkeypatch.setattr(duplicates_controller, "CONTROL_WATCHDOG_MS", 300)
    monkeypatch.setattr(duplicates_controller, "KEEP_CANCEL_SECONDS", 0.2)
    monkeypatch.setattr(duplicates_controller, "TAKE_BACK_GRACE_MS", 1_500)
    spent: list[float] = []
    real_timed_out = controller._control_timed_out

    def timed(*args: Any) -> None:
        started = time.monotonic()
        real_timed_out(*args)
        spent.append(time.monotonic() - started)

    monkeypatch.setattr(controller, "_control_timed_out", timed)
    said = _said(window, monkeypatch)
    try:
        _press_cancel(controller)
        qtbot.waitUntil(lambda: bool(spent), timeout=_WAIT_MS)
        assert spent[0] < 0.5
        assert controller._cancel_in_flight() and controller.busy()  # being settled

        qtbot.waitUntil(
            lambda: any(duplicates_controller.CANCEL_MAY_APPLY in text for text in said),
            timeout=_WAIT_MS,
        )
        assert not controller._cancel_in_flight()
    finally:
        blocked.set()
        held.release()
        qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=_WAIT_MS)
        _finished(qtbot, controller)
        window.close()


def test_closing_right_after_cancel_never_waits_for_a_slow_service(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kept Cancel was written only after the service factory built a whole service
    (about 2 s on a production-size library): closing said it could not be saved, and the
    Cancel was delivered moments later."""

    desktop, server, _saved = services
    first = _pause(server)
    told: list[str] = []
    monkeypatch.setattr(
        duplicates_controller, "close_notice", lambda _parent, text: told.append(text)
    )
    window, controller = _window(qtbot, tmp_path, desktop)

    def slow_factory() -> Any:
        time.sleep(2.5)  # a production-size service construction
        return desktop

    controller._hooks = dataclasses.replace(controller._hooks, service_factory=slow_factory)
    try:
        assert controller._paused["checkpoint_id"] == first["checkpoint_id"]
        _press_cancel(controller)
        # Kept at once: before the slow service (2.5 s) would have been built.
        qtbot.waitUntil(lambda: bool(_intents(desktop)), timeout=2_000)
        window.close()
        assert controller._closed and told == []

        qtbot.waitUntil(lambda: controller._slots["control"].thread is None, timeout=_WAIT_MS)
        assert not _status(server)["exists"]  # delivered (or honoured by this look)
    finally:
        _finished(qtbot, controller)
        window.close()


# ---- 0.8.64 (T1017h) ---------------------------------------------------------------------------


def test_cancels_confirmed_while_a_take_back_settles_are_all_sent(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Cancel confirmed while the watchdog's take-back was being settled replaced the one
    waiting already: that one was never sent from the window, and its answer never shown."""

    desktop, server, _saved = services
    first = _pause(server)
    held = _Held(desktop, monkeypatch)
    held.cancel_go.clear()
    window, controller = _window(qtbot, tmp_path, desktop)
    blocked = threading.Event()
    real_take_back = duplicates_controller._KeptCancel.take_back

    def stuck(kept: Any, seconds: float) -> Any:
        _wait(blocked)
        return real_take_back(kept, seconds)

    monkeypatch.setattr(duplicates_controller._KeptCancel, "take_back", stuck)
    monkeypatch.setattr(duplicates_controller, "TAKE_BACK_GRACE_MS", 20_000)
    receipt = {
        "checkpoint_id": first["checkpoint_id"],
        "segment": first["segment_id"],
        "groups_done": first["groups_done"],
    }
    try:
        _press_cancel(controller)
        qtbot.waitUntil(held.cancel_sent.is_set, timeout=_WAIT_MS)
        watch = controller._control_watch
        assert watch is not None
        watch.setInterval(10)
        watch.start()
        qtbot.waitUntil(lambda: controller._taking_back is not None, timeout=_WAIT_MS)
        controller._send_cancel("second", **receipt)
        controller._send_cancel("third", **receipt)
        blocked.set()  # the take-back answers: what waited for it goes on, in order

        qtbot.waitUntil(lambda: len(held.sent) == 2, timeout=_WAIT_MS)
        held.cancel_go.set()
        qtbot.waitUntil(lambda: len(held.sent) == 3, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=_WAIT_MS)
        _finished(qtbot, controller)

        assert [options.get("intent") is not None for options in held.sent] == [True] * 3
        assert controller._cancel_answers.get("second") is not None
        assert controller._cancel_answers.get("third") is not None
        assert not _status(server)["exists"]  # the second one discarded the pause
    finally:
        blocked.set()
        held.release()
        qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=_WAIT_MS)
        _finished(qtbot, controller)
        window.close()
