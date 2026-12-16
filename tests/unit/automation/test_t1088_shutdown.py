"""Synthetic session messages exercise a writer, with no OS or window shutdown."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tests.unit.automation.test_t1088_local_stop import _server

from beatneat.application.session_end import CRITICAL, END, QUERY, SessionEnd
from beatneat.ui.session_end import DesktopPause


def _hold(*, remaining: float = 25.0):
    elapsed = [0.0]
    events = []

    def sleep(seconds):
        elapsed[0] += seconds

    def pause():
        events.append("pause")
        return lambda: events.append("resume")

    hold = SessionEnd(
        pause,
        lambda: int(elapsed[0] < remaining),
        reason=lambda handle, text: events.append((handle, text)),
        sleep=sleep,
        clock=lambda: elapsed[0],
    )
    return hold, elapsed, events


def test_session_query_replies_promptly_and_finishes_at_file_boundary():
    hold, elapsed, events = _hold()
    assert hold.message(81, QUERY, 0, 0) == 1
    assert elapsed[0] == 0 and events == ["pause", (81, "Finishing 1 file")]
    assert hold.message(81, QUERY, 0, 0) == 1
    assert hold.message(81, END, 1, 0) == 0
    assert events[-1] == (81, None) and events.count("pause") == 1
    assert elapsed[0] == pytest.approx(25.0, abs=0.11)


def test_session_end_budget_includes_elapsed_time_and_forced_exit():
    hold, elapsed, events = _hold(remaining=80)
    hold.message(42, QUERY, 0, 0)
    elapsed[0] = 52.0
    hold.message(42, END, 1, 0)
    assert elapsed[0] == pytest.approx(60.0)
    assert events[-1] == (42, None)
    hold, elapsed, events = _hold()
    hold.message(42, QUERY, 0, 0)
    hold.message(42, END, 1, CRITICAL)
    assert elapsed[0] == 0 and events[-1] == (42, None)


def test_cancel_releases_only_this_session_hold_once():
    hold, elapsed, events = _hold()
    hold.message(42, QUERY, 0, 0)
    hold.message(42, END, 0, 0)
    hold.message(42, END, 0, 0)
    assert events == ["pause", (42, "Finishing 1 file"), (42, None), "resume"]
    assert elapsed[0] == 0
    assert hold.message(42, 125, 0, 0) is None


def test_session_pause_keeps_admission_closed_without_committing_a_restart():
    server = _server()
    try:
        cancel = server.stop.hold_for_session_end()
        assert not server.writer.writes_accepted and not server.handoff.reserved
        assert not server.exited.wait(0.04)
        cancel()
        assert server.writer.writes_accepted and not server.exited.is_set()
        server.stop.request(restart=False, pause=False)
        cancel()
        assert server.exited.wait(1)
    finally:
        server.writer.stop_drain_monitor()


def test_existing_drain_keeps_ownership_if_shutdown_is_cancelled():
    server = _server()
    try:
        server.writer.request_drain(exit_when_drained=False)
        server.stop.hold_for_session_end()()
        assert not server.writer.writes_accepted
    finally:
        server.writer.stop_drain_monitor()


def test_window_pause_only_continues_the_same_held_worker_on_cancellation():
    def job(state):
        item = SimpleNamespace(
            state=state,
            controls=SimpleNamespace(writes_files=True),
            active=lambda: True,
            cancellation=object(),
            continue_=Mock(),
        )
        item.can_pause = lambda: item.state == "running"
        item.pause = lambda: setattr(item, "state", "paused") or True
        item.shown_state = lambda: item.state
        return item

    held, other, replaced = job("running"), job("paused"), job("running")
    window = SimpleNamespace(controller_jobs=lambda: [held, other, replaced], tool_jobs=list)
    hook = DesktopPause(window)
    assert hook.writing() == 2
    cancel = hook.pause()
    assert hook.writing() == 0
    replaced.cancellation = object()
    cancel()
    held.continue_.assert_called_once()
    other.continue_.assert_not_called()
    replaced.continue_.assert_not_called()
