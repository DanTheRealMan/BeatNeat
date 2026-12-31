"""Fingerprint look-alikes says what runs once, and stops saying it when it ends (0.9.10): after
No, after a Cancel and after an error. The page of 0.9.9 kept "Checking the recovery folder's
free space…" twice for good. Synthetic files only."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.look_alikes_pages import (
    answer,
    check_look_alikes,
    keep_settings,
    mark_others,
    said,
    seed_look_alikes,
)

from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.exact_duplicate_service import ExactDuplicateAnalysisService
from beatneat.automation.service import AutomationService
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.look_alikes_page import LookAlikesPage
from beatneat.ui.main_window import MainWindow

_WAIT = 30_000


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> MainWindow:
    songs = [[tmp_path / "Music" / place / f"{n}.mp3" for place in ("A", "B")] for n in range(2)]
    seed_look_alikes(factory, songs)
    made = MainWindow(factory)
    qtbot.addWidget(made)
    keep_settings(made, backup_directory=str(tmp_path / "Recovery"))
    monkeypatch.setattr(made, "_show_operation_warning", lambda *_words: None)
    made.show()
    return made


def _fails(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> None:
    def broken(*_args: object, **_more: object) -> Any:
        raise RuntimeError("the disk did not answer")

    monkeypatch.setattr(owner, name, broken)


def _words(page: LookAlikesPage) -> Counter[str]:
    """The sentences that stand on the page, without the copies and the list."""

    apart = (page.group, page.table)
    return Counter(
        label.text()
        for label in page.findChildren(QLabel)
        if label.isVisibleTo(page)
        and len(label.text()) > 20  # a sentence, not a tag such as "Changes files"
        and not any(part.isAncestorOf(label) for part in apart)
    )


def _said_once(window: MainWindow, page: LookAlikesPage) -> None:
    """No sentence stands twice: neither on the page, nor there and in the window's own line."""

    words = _words(page)
    if window.status_label.isVisibleTo(window) and len(window.status_label.text()) > 20:
        words[window.status_label.text()] += 1
    assert [text for text, times in words.items() if times > 1] == []


def _is_quiet(window: MainWindow, page: LookAlikesPage) -> None:
    assert page.run.kind == "" and page.run_line.isHidden()
    _said_once(window, page)
    words = _words(page)
    assert [text for text in words if text.rstrip().endswith(("…", "..."))] == []
    assert not window.status_label.text().endswith(("…", "..."))
    assert window.shell.running_jobs() == ()


def _question_breaks(monkeypatch: pytest.MonkeyPatch, _page: LookAlikesPage) -> None:
    from beatneat.ui import look_alikes_question

    _fails(monkeypatch, look_alikes_question, "removal_question")


_ENDS: dict[str, tuple[Callable[[pytest.MonkeyPatch, LookAlikesPage], None], str]] = {
    "No": (lambda patch, _page: None, "Nothing was moved."),
    "the plan fails": (
        lambda patch, _page: _fails(patch, AutomationService, "preview_duplicate_copies_removal"),
        "the disk did not answer",
    ),
    "the question fails": (_question_breaks, "the disk did not answer"),
}


@pytest.mark.parametrize("end", list(_ENDS))
def test_the_planning_line_ends_before_anything_moved(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, end: str
) -> None:
    page = check_look_alikes(window)
    marked = mark_others(page)
    _is_quiet(window, page)
    prepare, words = _ENDS[end]
    prepare(monkeypatch, page)
    answer(monkeypatch, yes=False)
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: bool(said(page)), timeout=_WAIT)
    assert words in said(page)
    _is_quiet(window, page)
    # The choices stay, and the page works on.
    assert page.marked_copies() == marked and all(path.exists() for path in marked)
    assert page.bar.apply_button.isEnabled()


@pytest.mark.parametrize("fails", [False, True], ids=["done", "error"])
def test_the_removal_line_is_said_once_and_ends(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    page = check_look_alikes(window)
    marked = mark_others(page)
    answer(monkeypatch)
    started, release = Event(), Event()
    real = AutomationService.execute_duplicate_copies_removal

    def held(self: Any, *args: Any, **more: Any) -> Any:
        started.set()
        assert release.wait(20)
        if fails:
            raise RuntimeError("the disk did not answer")
        return real(self, *args, **more)

    monkeypatch.setattr(AutomationService, "execute_duplicate_copies_removal", held)
    page.bar.apply_button.click()
    qtbot.waitUntil(started.is_set, timeout=_WAIT)
    assert page.run.kind == "remove" and page.run_line.isVisibleTo(page)
    _said_once(window, page)
    release.set()
    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=_WAIT)
    _is_quiet(window, page)
    assert all(path.exists() is fails for path in marked)


@pytest.mark.parametrize("fails", [False, True], ids=["No", "error"])
def test_the_line_of_undo_ends(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    page = check_look_alikes(window)
    marked = mark_others(page)
    answer(monkeypatch)
    page.bar.apply_button.click()
    qtbot.waitUntil(lambda: page.run.kind == "" and page.undoable == len(marked), timeout=_WAIT)
    answer(monkeypatch, yes=False)
    started, release = Event(), Event()
    real = AutomationService.preview_recovery_restore

    def held(self: Any, *args: Any, **more: Any) -> Any:
        started.set()
        assert release.wait(20)
        if fails:
            raise RuntimeError("the disk did not answer")
        return real(self, *args, **more)

    monkeypatch.setattr(AutomationService, "preview_recovery_restore", held)
    page._say("")
    page.bar.undo_button.click()
    qtbot.waitUntil(started.is_set, timeout=_WAIT)
    _said_once(window, page)
    release.set()
    qtbot.waitUntil(
        lambda: bool(said(page)) and not window.library_delete_controller.job.active(),
        timeout=_WAIT,
    )
    _is_quiet(window, page)
    assert "Nothing was put back." in said(page)
    assert ("the disk did not answer" in said(page)) is fails
    assert page.undoable == len(marked) and page.bar.undo_button.isEnabled()


def test_the_lines_of_a_check_and_of_the_byte_check_end_with_an_error(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = check_look_alikes(window)
    page.open_group(page.model.listed()[0])
    _fails(monkeypatch, ExactDuplicateAnalysisService, "classify")
    page.group.bytes_button.click()
    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=_WAIT)
    _is_quiet(window, page)
    page.show_list()
    _fails(monkeypatch, DuplicateAnalysisService, "list_look_alikes")
    page.summary.check_button.click()
    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=_WAIT)
    assert "the disk did not answer" in said(page)
    _is_quiet(window, page)
