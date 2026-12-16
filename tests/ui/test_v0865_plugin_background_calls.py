"""0.8.65: the plugin windows' background calls run on the shared task runner.

Settings > Plugins ran each call (list, preview, install, enable, remove, the sandbox) on a
``QThread`` of its own: the thread had no parent, so a window's release never found it; its
worker was never deleted on its own thread (PySide's ``retrieveMetaObject`` access violation);
and the answer of a call let go of early reached the next call's callbacks. The calls now run on
``ui/service_task.TaskRunner``, under the ``ui/thread_lifetime`` rules.

Synthetic calls only: no plugin, package or database.
"""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QDialog, QWidget

from beatneat.ui import thread_lifetime
from beatneat.ui.plugin_manager import BackgroundCalls

_WAIT_S = 10


def _gated(gate: threading.Event, answer: object) -> Any:
    def call() -> object:
        assert gate.wait(_WAIT_S), "the test never opened the gate"
        return answer

    return call


def test_an_answer_let_go_of_never_reaches_the_next_call(qtbot: Any) -> None:
    owner = QWidget()
    qtbot.addWidget(owner)
    calls = BackgroundCalls(owner)
    gate = threading.Event()
    answers: list[tuple[str, object]] = []

    assert calls.start(
        _gated(gate, "first"),
        lambda result: answers.append(("first", result)),
        lambda reason: answers.append(("first refused", reason)),
    )
    calls.release()  # its dialog closed while the call ran
    gate.set()
    qtbot.waitUntil(lambda: not calls.busy, timeout=_WAIT_S * 1000)
    assert calls.start(
        lambda: "second",
        lambda result: answers.append(("second", result)),
        lambda reason: answers.append(("second refused", reason)),
    )
    qtbot.waitUntil(lambda: bool(answers) and not calls.busy, timeout=_WAIT_S * 1000)

    assert answers == [("second", "second")]


def test_a_running_call_s_thread_belongs_to_its_window(qtbot: Any) -> None:
    """A window's release (``thread_lifetime.release_threads_before_destruction``) finds the
    threads below it; a thread without a parent it never saw."""

    owner = QWidget()
    qtbot.addWidget(owner)
    calls = BackgroundCalls(owner)
    gate = threading.Event()
    answers: list[object] = []
    assert calls.start(_gated(gate, "listed"), answers.append, answers.append)
    try:
        assert [thread for thread in owner.findChildren(QThread) if thread.isRunning()]
    finally:
        gate.set()
    qtbot.waitUntil(lambda: answers == ["listed"] and not calls.busy, timeout=_WAIT_S * 1000)


def test_a_refusal_reaches_its_own_call_and_the_next_call_may_start_from_it(qtbot: Any) -> None:
    owner = QWidget()
    qtbot.addWidget(owner)
    calls = BackgroundCalls(owner)
    answers: list[tuple[str, object]] = []

    def refuse() -> object:
        raise ValueError("The package is not on the reviewed list.")

    def refused(reason: str) -> None:
        answers.append(("refused", reason))
        # As a dialog does after a refusal: the next preview starts at once.
        assert calls.start(lambda: "again", lambda result: answers.append(("again", result)), str)

    assert calls.start(refuse, lambda result: answers.append(("done", result)), refused)
    qtbot.waitUntil(lambda: len(answers) == 2 and not calls.busy, timeout=_WAIT_S * 1000)

    assert answers == [
        ("refused", "The package is not on the reviewed list."),
        ("again", "again"),
    ]


def test_many_calls_and_windows_that_go_mid_call_leave_nothing_behind(qtbot: Any) -> None:
    """Stress: 60 windows, each with a call that answers, is let go of, or whose window is
    deleted while it runs. Every answer reaches only its own call, a call let go of answers
    nowhere, and no thread or worker is left once the calls have ended."""

    parked_before = thread_lifetime.parked_worker_count()
    detached_before = thread_lifetime.detached_thread_count()
    answers: list[tuple[int, object]] = []
    expected: list[tuple[int, object]] = []
    gates: list[threading.Event] = []
    kept: list[tuple[QDialog, BackgroundCalls]] = []

    for number in range(60):
        window = QDialog()
        calls = BackgroundCalls(window)
        gate = threading.Event()
        gates.append(gate)
        assert calls.start(
            _gated(gate, number),
            lambda result, n=number: answers.append((n, result)),
            lambda reason, n=number: answers.append((n, f"refused: {reason}")),
        )
        if number % 3 == 0:
            expected.append((number, number))  # answers
            kept.append((window, calls))
        elif number % 3 == 1:
            # Let go of while it runs (its dialog closed): it ends a moment later and answers
            # nowhere. (One that outlasts the release's wait: the first test.)
            threading.Timer(0.02, gate.set).start()
            calls.release()
            kept.append((window, calls))
        else:
            # The window is deleted while its call runs; the call ends a moment later.
            threading.Timer(0.02, gate.set).start()
            window.deleteLater()
            qtbot.wait(1)
    for gate in gates:
        gate.set()
    qtbot.waitUntil(lambda: all(not calls.busy for _window, calls in kept), timeout=_WAIT_S * 1000)
    qtbot.waitUntil(lambda: sorted(answers) == expected, timeout=_WAIT_S * 1000)
    qtbot.waitUntil(
        lambda: (
            thread_lifetime.parked_worker_count() <= parked_before
            and thread_lifetime.detached_thread_count() <= detached_before
        ),
        timeout=_WAIT_S * 1000,
    )
    qtbot.wait(50)  # any answer still on its way would arrive now

    assert sorted(answers) == expected
    for window, _calls in kept:
        assert not [thread for thread in window.findChildren(QThread) if thread.isRunning()]
        window.deleteLater()
