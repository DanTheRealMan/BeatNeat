"""Duplicates follows who writes: what it refused must not stay once this window may write."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.lazy_pages import build_page
from tests.ui.test_v0775_writer_takeover_window import (
    _confirm,
    _flush,
    _idle,
    _publish,
    _start,
    _window,
)
from tests.ui.test_v08xl_duplicates_refresh import FakeService, _group, _settle

from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def _compared(window: MainWindow, qtbot: Any) -> FakeService:
    """Duplicates with one removable group shown."""

    build_page(window, Workspace.DUPLICATES)
    service = FakeService([_group()])
    controller = window.duplicates_controller
    controller._hooks = replace(controller._hooks, service_factory=lambda: service)
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    workspace = window.duplicates_workspace
    workspace.compare_button.click()
    _settle(qtbot, lambda: workspace.group_model.rowCount() == 1)
    _settle(qtbot, lambda: any(call[0] == "preview" for call in service.calls))
    _settle(qtbot, lambda: not controller.busy())
    return service


def _words(window: MainWindow) -> str:
    """Every sentence the page shows."""

    page = window.duplicates_workspace
    return "\n".join(label.text() for label in page.findChildren(QLabel) if label.isVisibleTo(page))


def _taken_over(
    qtbot: Any, window: MainWindow, threads: Any, transport: Any, tmp_path: Path
) -> None:
    _publish(tmp_path)
    _start(qtbot, window)
    transport.release.set()
    _idle(qtbot, window)
    threads.targets[0]()  # the start-up recovery ends
    _flush(qtbot)
    assert window.database_writer_state == "ready"


def test_a_shown_group_can_be_removed_right_after_writing_was_taken_over(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner, 2 January 2027: "Duplicates still thinks it can't write, even when the writing
    role has been taken over". The group that was shown kept its sentence and its lock."""

    window, _writer, _lease, threads, transport = _window(qtbot, tmp_path)
    _confirm(monkeypatch, "now")
    _compared(window, qtbot)
    comparison = window.duplicates_workspace.comparison
    assert "This window is read-only" in _words(window)

    _taken_over(qtbot, window, threads, transport, tmp_path)

    assert "read-only" not in _words(window)
    assert comparison.view is not None and comparison.view.removable
    assert comparison.remove_button.isEnabled()
    assert window.duplicates_controller._hooks.write_refusal(ask=False) is None


def test_a_refused_click_is_forgotten_once_this_window_writes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, threads, transport = _window(qtbot, tmp_path)
    _confirm(monkeypatch, "now")
    asked: list[str] = []
    monkeypatch.setattr(
        window.writer_lease_controller, "_ask", lambda pending: asked.append(pending.action)
    )
    _compared(window, qtbot)
    page = window.duplicates_workspace
    # Only read-only: the button stays clickable, says why and asks (0.9.7, owner ruling).
    assert page.comparison.remove_button.isEnabled()
    page.comparison.remove_button.click()
    assert asked == ["remove copies"]
    assert page.error_banner.isVisibleTo(page) and "read-only" in page.error_banner.text()

    _taken_over(qtbot, window, threads, transport, tmp_path)

    assert not page.error_banner.isVisibleTo(page) and not page.error_banner.text()
    assert "read-only" not in _words(window)


def test_a_group_that_waited_for_a_job_is_free_when_the_job_ends(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, threads, transport = _window(qtbot, tmp_path)
    _confirm(monkeypatch, "now")
    build_page(window, Workspace.DUPLICATES)
    _taken_over(qtbot, window, threads, transport, tmp_path)
    _compared(window, qtbot)
    page = window.duplicates_workspace
    assert page.comparison.remove_button.isEnabled()
    blocking: list[str | None] = ["scan"]
    monkeypatch.setattr(window, "_blocking_job_key", lambda **_options: blocking[0])
    group = page.selected_group_id()
    assert group is not None
    window.duplicates_controller._show(group)
    assert "finishes" in _words(window) and not page.comparison.remove_button.isEnabled()

    window.job_surface_controller.refresh_job_bars()
    assert not page.comparison.remove_button.isEnabled()
    blocking[0] = None
    window.job_surface_controller.refresh_job_bars()

    assert page.comparison.remove_button.isEnabled()
    assert "Available when" not in _words(window)


def test_a_changed_installation_is_not_asked_about_in_a_circle(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal while this window holds the writing role: telling the pages who writes reads
    the reason again, which tells the pages who writes."""

    window, writer, _lease, threads, transport = _window(qtbot, tmp_path)
    _confirm(monkeypatch, "now")
    build_page(window, Workspace.DUPLICATES)
    _taken_over(qtbot, window, threads, transport, tmp_path)
    _compared(window, qtbot)
    page = window.duplicates_workspace
    monkeypatch.setattr(writer, "check_change", lambda: "BeatNeat was updated.")
    group = page.selected_group_id()
    assert group is not None
    window.duplicates_controller._show(group)
    assert "BeatNeat was updated." in _words(window)
    window.writer_lease_controller.show_database_writer_state()
    assert not page.comparison.remove_button.isEnabled()


def test_the_wikidata_lookup_of_the_shown_song_stops_saying_read_only(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, threads, transport = _window(qtbot, tmp_path)
    _confirm(monkeypatch, "now")
    lookup = window.review_selection_controller._wikidata
    status = window.review_page.review_why_panel.wikidata_release_status
    monkeypatch.setattr(lookup, "_eligible", lambda: True)
    lookup.set_selection("shown")
    assert status.text()

    _taken_over(qtbot, window, threads, transport, tmp_path)

    assert not status.text() and status.isHidden()
