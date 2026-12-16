"""0.8.61: Duplicates' comparison has Start, Pause, Continue and Cancel.

Pause holds the comparison after the groups in progress and keeps its progress; Continue picks
up at the next group, also in a new window (a restart); Start asks "Continue from group N of M"
or Start over (asked again); Cancel asks, then discards the progress. Driven against a fake
service that keeps a checkpoint the way ``library.duplicates.audit`` does.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton
from tests.ui.lazy_pages import build_page
from tests.ui.test_v08xl_duplicates_refresh import FakeService, _group, _settle

from beatneat.application.job_progress import percent_of
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import duplicates_compare_dialogs as dialogs
from beatneat.ui.job_choices import answer_with
from beatneat.ui.job_controls import JobControlBar
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

TOTAL = 400
SETTINGS_REASON = (
    "The comparison settings changed since it started (Settings > Duplicates), so the groups "
    "compared so far were ranked another way."
)


class _PausableService(FakeService):
    """A comparison of ``TOTAL`` look-alike groups that holds at a group boundary when asked
    (``pause_requested``) and keeps its progress, as the real checkpoint does. 0.8.64
    (T1017b): a Cancel (``cancel_requested``) ends it at the next group and it discards its own
    progress (``set_aside: "cancelled"``), as the real comparison does."""

    def __init__(self, groups: list[dict[str, Any]], *, done: int = 0) -> None:
        super().__init__(groups)
        self.done = done
        self.exists = done > 0
        self.reason: str | None = None
        self.compared: list[int] = []
        self.gate = threading.Event()
        self.gate.set()

    def status(self) -> dict[str, Any]:
        if not self.exists:
            return {"exists": False, "running": False, "can_continue": False}
        return {
            "exists": True,
            "running": False,
            "paused": True,
            "interrupted": False,
            "groups_done": self.done,
            "groups_total": TOTAL,
            "percent": percent_of(self.done, TOTAL),
            "paused_at": "2026-11-27T16:10:00+00:00",
            "active_seconds": 12.0,
            "can_continue": self.reason is None,
            "cannot_continue": None if self.reason is None else "settings_changed",
            "reason": self.reason,
        }

    def _page(self, **extra: Any) -> dict[str, Any]:
        return {
            "items": [],
            "offset": 0,
            "next_offset": None,
            "compared": False,
            "stale": False,
            "matching": 0,
            "summary": {"patterns": []},
            "checkpoint": self.status(),
            **extra,
        }

    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("audit", options))
        patterns = options.get("patterns")
        if patterns == "checkpoint":
            if options.get("control") == "cancel":
                self.exists, self.done = False, 0
            return {"checkpoint": self.status()}
        if patterns == "saved":
            return self._page()
        start = 0
        if options.get("from_checkpoint") == "continue":
            if not self.exists or self.reason is not None:
                raise ValueError(f"The paused comparison can't continue: {self.reason}")
            start = self.done
        self.exists, self.done = True, start
        progress, pause = options["progress"], options["pause_requested"]
        cancel = options.get("cancel_requested") or (lambda: False)
        progress(start, TOTAL, "Look-alike groups compared.")
        for index in range(start, TOTAL):
            self.gate.wait(5)
            if cancel():
                self.exists, self.done = False, 0
                return self._page(checkpoint={**self.status(), "set_aside": "cancelled"})
            if pause():
                return self._page(paused=True, checkpoint={**self.status(), "paused": True})
            self.compared.append(index)
            self.done = index + 1
            if self.done % 25 == 0 or self.done == TOTAL:  # as run_audit reports
                progress(self.done, TOTAL, "Look-alike groups compared.")
            time.sleep(0.001)
        self.exists, self.done = False, 0
        return {
            **self._page(),
            "items": [dict(group) for group in self.groups],
            "compared": True,
            "paused": False,
            "matching": len(self.groups),
            "comparison_id": "c" * 32,
            "compared_at": "2026-11-27T16:20:00+00:00",
            "checkpoint": {**self.status(), "continued_from": start or None},
        }


class _Answers:
    """The questions Start and Cancel ask, answered by the test."""

    def __init__(self) -> None:
        self.choice = "continue"
        self.start_over = True
        self.cancel = True
        self.asked: list[tuple[str, Mapping[str, Any]]] = []

    def choose(self, status: Mapping[str, Any]) -> str:
        self.asked.append(("choose", status))
        return self.choice

    def confirm_start_over(self, status: Mapping[str, Any]) -> bool:
        self.asked.append(("start_over", status))
        return self.start_over

    def confirm_cancel(self, status: Mapping[str, Any]) -> bool:
        self.asked.append(("cancel", status))
        return self.cancel


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    window.resize(1440, 900)
    build_page(window, Workspace.DUPLICATES)
    return window


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = _window(qtbot, tmp_path)
    yield window
    window.close()


def _use(window: MainWindow, service: _PausableService, answers: _Answers) -> None:
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks,
        service_factory=lambda: service,
        persistent_compare=True,
        ask_paused_comparison=answers.choose,
        confirm_start_over=answers.confirm_start_over,
        confirm_cancel=answers.confirm_cancel,
    )
    window.navigation.setCurrentRow(Workspace.DUPLICATES)


def _compares(service: _PausableService) -> list[dict[str, Any]]:
    return [options for name, options in service.calls if options.get("patterns") == "compare"]


def _bar(window: MainWindow) -> JobControlBar:
    bar = window.duplicates_controller.compare_job.bar
    assert isinstance(bar, JobControlBar)
    bar.refresh()
    return bar


def test_pause_then_continue_compares_every_group_once_and_counts_on(
    window: MainWindow, qtbot: Any
) -> None:
    service = _PausableService([_group()])
    answers = _Answers()
    _use(window, service, answers)
    controller = window.duplicates_controller
    workspace = window.duplicates_workspace
    _settle(qtbot, lambda: not controller.busy())

    workspace.compare_again_button.click()
    _settle(qtbot, lambda: service.done >= 60)
    job = controller.compare_job
    assert job.progress.total == TOTAL
    bar = _bar(window)
    # 0.8.61 (job controls): Pause, Continue and Cancel; no Stop.
    assert bar.pause_button.isEnabled() and bar.cancel_button.isEnabled()
    assert not hasattr(bar, "stop_button")
    service.gate.clear()
    bar.pause_button.click()
    assert job.shown_state() == "pausing"
    service.gate.set()
    _settle(qtbot, lambda: not controller._comparing())
    _settle(qtbot, lambda: not controller.busy() or job.state == "paused")

    paused_at = service.done
    assert 60 <= paused_at < TOTAL
    assert job.state == "paused" and job.can_continue()
    # 0.8.61 (job controls): the shared line, "X of Y … done · N% · … left".
    assert job.line().startswith(
        f"Paused · {paused_at:,} of {TOTAL:,} groups of copies done · "
        f"{percent_of(paused_at, TOTAL)}%"
    )
    assert "groups of copies" in job.line()
    assert "Comparison paused" in workspace.status_label.text()
    assert workspace.compare_again_button.text().endswith("…")
    bar = _bar(window)
    # The shared Cancel discards the paused comparison (the header has no Cancel of its own).
    assert bar.continue_button.isEnabled() and bar.cancel_button.isEnabled()
    assert workspace.findChild(QPushButton, "duplicatesCancelCompareButton") is None

    bar.continue_button.click()
    _settle(qtbot, lambda: len(_compares(service)) == 2)
    # Counted on from the groups compared before the pause, at the rate measured before it.
    _settle(qtbot, lambda: job.progress.total == TOTAL and job.progress.done > paused_at)
    assert job.progress.carried_seconds == pytest.approx(12.0)
    _settle(qtbot, lambda: not controller.busy())

    assert _compares(service)[1]["from_checkpoint"] == "continue"
    assert service.compared == list(range(TOTAL))
    assert workspace.group_model.rowCount() == 1
    assert not job.can_continue() and not job.active() and not job.can_cancel()


def test_a_new_window_offers_continue_from_the_saved_checkpoint(qtbot: Any, tmp_path: Path) -> None:
    """A restart: the next window reads the paused comparison and continues it."""

    service = _PausableService([_group()], done=120)
    answers = _Answers()
    window = _window(qtbot, tmp_path)
    try:
        _use(window, service, answers)
        controller = window.duplicates_controller
        workspace = window.duplicates_workspace
        controller.load_saved()
        _settle(qtbot, lambda: controller.compare_job.state == "paused")
        _settle(qtbot, lambda: not controller._slots["audit"].thread)

        job = controller.compare_job
        assert (
            job.line()
            == "Paused · 120 of 400 groups of copies done · 30% · 280 groups of copies left"
        )
        assert job.can_continue()
        assert "Comparison paused at" in workspace.status_label.text()
        assert "120 of 400 groups of copies done · 30 %" in workspace.status_label.text()

        workspace.compare_button.click()
        _settle(qtbot, lambda: len(_compares(service)) == 1)
        _settle(qtbot, lambda: not controller.busy())

        assert [kind for kind, _status in answers.asked] == ["choose"]
        assert answers.asked[0][1]["groups_done"] == 120
        assert _compares(service)[0]["from_checkpoint"] == "continue"
        assert service.compared == list(range(120, TOTAL))
        assert workspace.group_model.rowCount() == 1
    finally:
        window.close()


def test_changed_settings_say_why_and_offer_start_over(window: MainWindow, qtbot: Any) -> None:
    service = _PausableService([_group()], done=80)
    service.reason = SETTINGS_REASON
    answers = _Answers()
    answers.choice = "start_over"
    _use(window, service, answers)
    controller = window.duplicates_controller
    workspace = window.duplicates_workspace
    controller.load_saved()
    _settle(qtbot, lambda: not controller.busy())

    # It can't continue: no Continue in the job controls, and the status line says why.
    assert not controller.compare_job.can_continue()
    assert workspace.status_label.text() == (
        f"A paused comparison can't continue: {SETTINGS_REASON} Compare copies starts over."
    )

    workspace.compare_button.click()
    _settle(qtbot, lambda: len(_compares(service)) == 1)
    _settle(qtbot, lambda: not controller.busy())

    # The question itself names the reason and its only choice is Start over.
    assert [kind for kind, _status in answers.asked] == ["choose"]
    assert answers.asked[0][1]["reason"] == SETTINGS_REASON
    assert _compares(service)[0]["from_checkpoint"] == "start_over"
    assert service.compared == list(range(TOTAL))


def test_start_over_asks_again_before_it_discards_the_progress(
    window: MainWindow, qtbot: Any
) -> None:
    service = _PausableService([_group()], done=200)
    answers = _Answers()
    answers.choice = "start_over"
    answers.start_over = False
    _use(window, service, answers)
    controller = window.duplicates_controller
    workspace = window.duplicates_workspace
    _settle(qtbot, lambda: not controller.busy())

    workspace.compare_again_button.click()
    _settle(qtbot, lambda: len(answers.asked) == 2)
    _settle(qtbot, lambda: not controller.busy())

    assert [kind for kind, _status in answers.asked] == ["choose", "start_over"]
    assert _compares(service) == [] and service.done == 200

    answers.asked.clear()
    answers.start_over = True
    workspace.compare_again_button.click()
    _settle(qtbot, lambda: len(_compares(service)) == 1)
    _settle(qtbot, lambda: not controller.busy())

    assert [kind for kind, _status in answers.asked] == ["choose", "start_over"]
    assert _compares(service)[0]["from_checkpoint"] == "start_over"
    assert service.compared == list(range(TOTAL))


def test_not_now_starts_nothing(window: MainWindow, qtbot: Any) -> None:
    service = _PausableService([_group()], done=40)
    answers = _Answers()
    answers.choice = ""
    _use(window, service, answers)
    controller = window.duplicates_controller
    _settle(qtbot, lambda: not controller.busy())

    window.duplicates_workspace.compare_again_button.click()
    _settle(qtbot, lambda: len(answers.asked) == 1)
    _settle(qtbot, lambda: not controller._slots["audit"].thread)

    assert _compares(service) == [] and service.done == 40


def test_cancel_asks_then_discards_the_paused_comparison(window: MainWindow, qtbot: Any) -> None:
    service = _PausableService([_group()], done=150)
    answers = _Answers()
    answers.cancel = False
    _use(window, service, answers)
    controller = window.duplicates_controller
    workspace = window.duplicates_workspace
    controller.load_saved()
    _settle(qtbot, lambda: controller.compare_job.state == "paused")
    _settle(qtbot, lambda: not controller._slots["audit"].thread)

    # 0.8.61 (job controls): the shared Cancel asks (job_choices), then discards it.
    with answer_with(cancel=False) as asked:
        _bar(window).cancel_button.click()
    assert len(asked) == 1 and "150" in f"{asked[0].text} {asked[0].detail}"
    assert service.exists and controller.compare_job.can_continue()

    with answer_with(cancel=True):
        _bar(window).cancel_button.click()
    _settle(qtbot, lambda: not service.exists)
    # 0.8.64 (T1017f): the Cancel is sent on the control worker, whose answer the window shows
    # once it arrives (after the service has forgotten the comparison): wait for every worker.
    _settle(qtbot, lambda: not controller.busy())

    assert any(options.get("control") == "cancel" for _name, options in service.calls)
    assert workspace.status_label.text().startswith(
        "The comparison was cancelled and its progress discarded; nothing was changed."
    )
    assert not controller.compare_job.can_continue() and not controller.compare_job.active()
    assert not controller.compare_job.can_cancel()


def test_cancel_while_comparing_ends_it_and_discards_its_progress(
    window: MainWindow, qtbot: Any
) -> None:
    service = _PausableService([_group()])
    answers = _Answers()
    _use(window, service, answers)
    controller = window.duplicates_controller
    workspace = window.duplicates_workspace
    _settle(qtbot, lambda: not controller.busy())
    workspace.compare_again_button.click()
    _settle(qtbot, lambda: service.done >= 30)

    with answer_with(cancel=True) as asked:
        _bar(window).cancel_button.click()
    _settle(qtbot, lambda: not service.exists)
    _settle(qtbot, lambda: not controller.busy())

    assert len(asked) == 1 and f"{TOTAL:,}" in f"{asked[0].text} {asked[0].detail}"
    # 0.8.64 (T1017b): the comparison discarded its own progress; nothing is discarded after.
    # T1017e: the one Cancel sent names the running segment (the nonce the window gave it).
    sent = [options for _name, options in service.calls if options.get("control") == "cancel"]
    segments = {options.get("segment") for options in _compares(service)}
    assert len(sent) == 1 and sent[0].get("segment") in segments, sent
    assert service.done == 0 and len(service.compared) < TOTAL
    assert "cancelled and its progress discarded" in workspace.status_label.text()


def test_closing_the_window_pauses_the_comparison(qtbot: Any, tmp_path: Path) -> None:
    service = _PausableService([_group()])
    window = _window(qtbot, tmp_path)
    _use(window, service, _Answers())
    controller = window.duplicates_controller
    _settle(qtbot, lambda: not controller.busy())
    window.duplicates_workspace.compare_again_button.click()
    _settle(qtbot, lambda: service.done >= 20)

    controller.shutdown()
    _settle(qtbot, lambda: not controller._comparing())
    window.close()

    assert service.exists and 20 <= service.done < TOTAL


def test_the_questions_default_to_keeping_the_progress(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Continue is the default; Start over and Cancel default to keeping the progress."""

    shown: list[tuple[str, str, list[str]]] = []

    def exec_(box: QMessageBox) -> int:
        shown.append((box.windowTitle(), box.text(), [button.text() for button in box.buttons()]))
        default = box.defaultButton()
        assert default is not None
        default.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    status = _PausableService([], done=4_000).status() | {"groups_total": 12_000, "percent": 33}

    assert dialogs.ask_paused_comparison(None, status) == "continue"
    assert dialogs.confirm_start_over(None, status) is False
    assert dialogs.confirm_cancel(None, status) is False
    assert dialogs.ask_paused_comparison(None, {**status, "can_continue": False}) == ""

    title, text, buttons = shown[0]
    assert title == "Continue the paused comparison?"
    assert text == (
        "A comparison of the library's copies paused at 4,000 of 12,000 groups of copies done "
        "· 33 %."
    )
    assert "Continue from group 4,001 of 12,000" in buttons and "Start over…" in buttons
    assert shown[1][0] == "Start the comparison over?"
    assert shown[2][0] == "Cancel the comparison?"
    assert "Pause keeps it instead." in shown[2][1]
    assert shown[3][0] == "The paused comparison can't continue"
