"""0.8.64 (T1017e): Duplicates' Cancel names the exact pause, or segment, it was asked about.

The window gives each comparison segment a nonce. A confirmed Cancel is sent to the comparison
at once, naming the running segment or the paused comparison's exact pause (its receipt); the
comparison deletes the progress only while it is still that pause, and answers ``continued`` or
``replaced`` otherwise. A real automation service, and a second one as the automation server, on
a synthetic library:

* A late Cancel (the segment paused and let go, its result not delivered) discards its own pause
  and never another comparison's that paused after it (its result named the other one).
* A Cancel that reaches the comparison after a newer Continue of it leaves that Continue.
* Closing the window right after the Cancel loses nothing; a page read queued meanwhile keeps
  "cancelled" on the status line.
* A question asked while the segment ran still stands once that segment paused.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0861_compare_continue_ui import _Answers, _use
from tests.ui.test_v0861_compare_continue_ui import _window as _duplicates_window
from tests.unit.automation.test_v0861_compare_continue import _library, _open

from beatneat.application.video_tracks import clear_video_track_memory
from beatneat.automation.duplicate_audit_memory import AUDIT_MEMORY
from beatneat.automation.duplicate_compare_checkpoint import ComparisonCheckpoint
from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations
from beatneat.ui import job_choices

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


def _press_cancel(controller: Any) -> bool:
    bar = controller.compare_job.bar
    bar.refresh()
    assert bar.cancel_button.isEnabled()
    return bool(bar.cancel())


def _status(service: Any) -> dict[str, Any]:
    return dict(service.audit_duplicate_copies(patterns="checkpoint")["checkpoint"])


def _pause(service: Any, *, mode: str = "start_over", size: int = 2) -> dict[str, Any]:
    result = service.audit_duplicate_copies(
        patterns="compare", from_checkpoint=mode, max_groups=size
    )
    assert result["paused"], result["checkpoint"]
    return dict(result["checkpoint"])


class _Held:
    """The window's service with steps held: a comparison's result once it returned (and a
    Cancel the window sends, until released)."""

    def __init__(self, service: Any, monkeypatch: pytest.MonkeyPatch, *, size: int = 1) -> None:
        self.real = service.audit_duplicate_copies
        self.returned, self.deliver = threading.Event(), threading.Event()
        self.cancel_sent, self.cancel_go = threading.Event(), threading.Event()
        self.cancel_go.set()
        self.results: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        self.size = size
        monkeypatch.setattr(service, "audit_duplicate_copies", self)

    def __call__(self, **options: Any) -> Any:
        if options.get("patterns") == "compare":
            result = self.real(**{**options, "max_groups": self.size})
            self.results.append(result)
            self.returned.set()
            _wait(self.deliver)
            return result
        if options.get("control") == "cancel":
            self.cancel_sent.set()
            _wait(self.cancel_go)
            answer = self.real(**options)
            self.answers.append(answer)
            return answer
        return self.real(**options)

    def release(self) -> None:
        self.deliver.set()
        self.cancel_go.set()


@pytest.mark.parametrize("cancel_reaches", ["at_once", "after_the_replacement"])
def test_a_late_cancel_never_discards_a_replacement_paused_after_it(
    qtbot: Any,
    tmp_path: Path,
    services: tuple[Any, Any, str],
    monkeypatch: pytest.MonkeyPatch,
    cancel_reaches: str,
) -> None:
    """A (the window's Continue) paused at three groups and let go; Cancel was confirmed before
    its result arrived. The automation server then started over and paused B at four groups.
    A's result named B (it read the status after letting go) and the window discarded B. The
    Cancel names A's segment: it discards A's pause when it reaches the comparison first, and
    is ``replaced`` when B came first; B stays either way.

    0.8.64 (T1017f): a confirmed Cancel is kept on disk at once, and the next comparison to
    start honours it, so "B came first" is B paused before the Cancel was confirmed."""

    desktop, server, saved = services
    first = _pause(desktop)
    held = _Held(desktop, monkeypatch)
    window, controller = _window(qtbot, tmp_path, desktop)
    status = window.duplicates_workspace.status_label
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        replacement: dict[str, Any] | None = None
        if cancel_reaches == "after_the_replacement":
            replacement = _pause(server, size=4)
        with job_choices.answer_with(cancel=True):
            assert _press_cancel(controller)
        qtbot.waitUntil(lambda: bool(held.answers), timeout=_WAIT_MS)
        if replacement is None:
            replacement = _pause(server, size=4)
        assert replacement["checkpoint_id"] != first["checkpoint_id"]
        held.release()
        _finished(qtbot, controller)
        own = held.results[0]["checkpoint"]
        assert own["checkpoint_id"] == first["checkpoint_id"] and own["groups_done"] == 3
        current = _status(desktop)
        assert current["checkpoint_id"] == replacement["checkpoint_id"], current
        assert current["groups_done"] == 4 and current["can_continue"]
        assert desktop.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved
        if cancel_reaches == "at_once":
            assert held.answers[0]["outcome"] == "cancelled"
            assert "cancelled" in status.text()
        else:
            assert held.answers[0]["outcome"] == "replaced"
            assert "nothing was cancelled" in status.text()
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


@pytest.mark.parametrize("newer", ["running", "paused_again"])
def test_a_cancel_reaching_the_comparison_after_a_newer_continue_leaves_it(
    qtbot: Any,
    tmp_path: Path,
    services: tuple[Any, Any, str],
    monkeypatch: pytest.MonkeyPatch,
    newer: str,
) -> None:
    """The window's segment paused at three groups (result held) and Cancel was confirmed; the
    automation server continued the comparison before that Cancel reached it. The window's
    delayed discard cancelled the newer Continue, or deleted its four-group pause. The Cancel
    names the window's own pause: ``continued``, and the newer one stays.

    0.8.64 (T1017f): a confirmed Cancel is kept on disk at once, and a Continue starting after
    that honours it (no checkpoint is left to continue), so "before that Cancel reached it" is
    a Continue that had started, or paused, before the Cancel was confirmed."""

    desktop, server, _saved = services
    first = _pause(desktop)
    held = _Held(desktop, monkeypatch)
    window, controller = _window(qtbot, tmp_path, desktop)
    entered, onward = threading.Event(), threading.Event()
    real_session = DuplicateCopyOperations._comparison_session

    def held_session(ops: Any, store: Any, keys: Any, mode: str, *args: Any, **kw: Any) -> Any:
        session = real_session(ops, store, keys, mode, *args, **kw)
        # Only the automation server's Continue (the window's returned already).
        if newer == "running" and held.returned.is_set() and not entered.is_set():
            entered.set()
            _wait(onward)
        return session

    monkeypatch.setattr(DuplicateCopyOperations, "_comparison_session", held_session)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        with ThreadPoolExecutor(max_workers=1) as executor:
            if newer == "running":
                continued = executor.submit(
                    server.audit_duplicate_copies,
                    patterns="compare",
                    from_checkpoint="continue",
                    max_groups=1,
                )
                _wait(entered)
                with job_choices.answer_with(cancel=True):
                    assert _press_cancel(controller)
                qtbot.waitUntil(lambda: bool(held.answers), timeout=_WAIT_MS)
                held.release()
                _finished(qtbot, controller)
                onward.set()
                assert continued.result(timeout=_WAIT_MS / 1000)["paused"]
            else:
                resumed = _pause(server, mode="continue", size=1)
                assert resumed["checkpoint_id"] == first["checkpoint_id"]
                with job_choices.answer_with(cancel=True):
                    assert _press_cancel(controller)
                qtbot.waitUntil(lambda: bool(held.answers), timeout=_WAIT_MS)
                held.release()
                _finished(qtbot, controller)
        assert held.answers[0]["outcome"] == "continued", held.answers
        current = _status(desktop)
        assert current["groups_done"] == 4 and current["can_continue"], current
        text = window.duplicates_workspace.status_label.text()
        assert "went on since" in text and "nothing was cancelled" in text, text
    finally:
        onward.set()
        held.release()
        _finished(qtbot, controller)
        window.close()


@pytest.mark.parametrize("after_cancel", ["stay_open", "close", "page_read_queued"])
def test_a_late_cancel_is_kept_through_closing_or_a_queued_page_read(
    qtbot: Any,
    tmp_path: Path,
    services: tuple[Any, Any, str],
    monkeypatch: pytest.MonkeyPatch,
    after_cancel: str,
) -> None:
    """The segment returned its pause (result held) and Cancel was confirmed. Closing the
    window then left the three groups for Continue (the discard waited for the result), and a
    page read queued meanwhile wrote over "cancelled". The Cancel is sent as it is confirmed,
    and how it settled stays at the front of the status line."""

    desktop, _server, saved = services
    _pause(desktop)
    held = _Held(desktop, monkeypatch)
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        with job_choices.answer_with(cancel=True):
            assert _press_cancel(controller)
        if after_cancel == "page_read_queued":
            controller._read_saved_filters()
        elif after_cancel == "close":
            window.close()
            assert controller._closed
        held.release()
        _finished(qtbot, controller)
        assert not _status(desktop)["exists"]
        assert desktop.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved
        if after_cancel != "close":
            text = window.duplicates_workspace.status_label.text()
            assert "cancelled" in text.casefold(), text
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_a_question_asked_while_the_segment_ran_stands_once_it_paused(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel's question was opened while the window's Continue ran; that segment's pause
    (three groups) reached the window before the answer. Confirming said the comparison had
    ended and left the pause. The question was about that segment, and its pause goes."""

    desktop, _server, saved = services
    first = _pause(desktop)
    held = _Held(desktop, monkeypatch)
    window, controller = _window(qtbot, tmp_path, desktop)

    def answered_after_the_pause(_parent: Any, _question: Any) -> bool:
        held.release()
        _finished(qtbot, controller)
        assert controller._paused is not None
        assert controller._paused["checkpoint_id"] == first["checkpoint_id"]
        return True

    monkeypatch.setattr(job_choices, "_cancel_answer", answered_after_the_pause)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        assert _press_cancel(controller)
        _finished(qtbot, controller)
        assert not _status(desktop)["exists"]
        assert desktop.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved
        assert "cancelled" in window.duplicates_workspace.status_label.text()
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_a_queued_scan_comparison_waits_for_the_cancel(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scan queued its comparison behind the window's Continue, whose pause was then
    cancelled late: the Cancel reaches the comparison first, so the scan's comparison starts a
    new one (it would otherwise continue the pause the Cancel was about)."""

    desktop, _server, _saved = services
    first = _pause(desktop)
    held = _Held(desktop, monkeypatch)
    order: list[str] = []
    real = held.__call__

    def noted(**options: Any) -> Any:
        if options.get("patterns") == "compare":
            order.append(f"compare {options.get('from_checkpoint')}")
        elif options.get("control") == "cancel":
            order.append("cancel")
        if options.get("patterns") == "compare" and order.count("compare auto"):
            return held.real(**{**options, "max_groups": 1})
        return real(**options)

    monkeypatch.setattr(desktop, "audit_duplicate_copies", noted)
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(held.returned.is_set, timeout=_WAIT_MS)
        controller.refresh_after_scan()
        with job_choices.answer_with(cancel=True):
            assert _press_cancel(controller)
        held.release()
        _finished(qtbot, controller)
        assert order == ["compare continue", "cancel", "compare auto"], order
        current = _status(desktop)
        assert current["checkpoint_id"] != first["checkpoint_id"]
        assert current["groups_done"] == 1 and current["can_continue"]
    finally:
        held.release()
        _finished(qtbot, controller)
        window.close()


def test_a_cancel_of_the_running_segment_is_honoured_by_it(
    qtbot: Any, tmp_path: Path, services: tuple[Any, Any, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control for the ordinary Cancel: confirmed while the segment compares, it names that
    segment and the segment ends cancelled, discarding its own progress."""

    desktop, _server, saved = services
    _pause(desktop)
    entered, onward = threading.Event(), threading.Event()
    real_session = DuplicateCopyOperations._comparison_session
    sent: list[dict[str, Any]] = []
    real = desktop.audit_duplicate_copies

    def recorded(**options: Any) -> Any:
        if options.get("control") == "cancel":
            sent.append(options)
        return real(**options)

    def held_session(ops: Any, store: Any, keys: Any, mode: str, *args: Any, **kw: Any) -> Any:
        session = real_session(ops, store, keys, mode, *args, **kw)
        if not entered.is_set():
            entered.set()
            _wait(onward)
        return session

    monkeypatch.setattr(desktop, "audit_duplicate_copies", recorded)
    monkeypatch.setattr(DuplicateCopyOperations, "_comparison_session", held_session)
    window, controller = _window(qtbot, tmp_path, desktop)
    try:
        controller._start_compare("continue")
        qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
        with job_choices.answer_with(cancel=True):
            assert _press_cancel(controller)
        qtbot.waitUntil(lambda: bool(sent), timeout=_WAIT_MS)
        onward.set()
        _finished(qtbot, controller)
        assert sent[0]["segment"] == controller._segment_nonce
        assert not _status(desktop)["exists"]
        assert not ComparisonCheckpoint(desktop.paths.cache_dir).control_path.exists()
        assert desktop.audit_duplicate_copies(patterns="saved")["comparison_id"] == saved
        assert "cancelled" in window.duplicates_workspace.status_label.text()
    finally:
        onward.set()
        _finished(qtbot, controller)
        window.close()
