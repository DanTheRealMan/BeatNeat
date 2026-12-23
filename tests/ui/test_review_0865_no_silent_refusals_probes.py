"""Reviewer probes for the 0.8.65 no-silent-refusals part (synthetic data, fake jobs only).

Each failing probe is a command that still does nothing and says nothing while something
holds it, or a place where the part changed whether an action runs.
"""

from __future__ import annotations

from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QLabel

# -- helpers ------------------------------------------------------------------------------------


def _window(qtbot: Any, tmp_path: Path) -> Any:
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    return window


def _words(window: Any) -> list[str]:
    """Everything the window could be saying: its labels, status line and its tooltip."""

    texts = [label.text() for label in window.findChildren(QLabel)]
    texts.append(window.status_label.toolTip())
    return texts


# -- Library ------------------------------------------------------------------------------------


def test_library_actions_greyed_by_a_running_job_name_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.library_actions_controller import _SelectionSummary

    window = _window(qtbot, tmp_path)
    controller = window.library_actions_controller
    summary = _SelectionSummary(1, 0, True, None, lambda: frozenset())
    monkeypatch.setattr(controller, "_selection_summary", lambda: summary)
    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: True)
    controller.update_library_actions()
    page = window.library_page
    unexplained = [
        name
        for name in (
            "fingerprint_button",
            "research_selected_button",
            "audio_integrity_button",
            "repair_frames_button",
            "repair_flac_button",
            "identify_button",
        )
        if not getattr(page, name).isEnabled()
        and "Available when" not in getattr(page, name).toolTip()
    ]
    assert unexplained == []


@pytest.mark.parametrize(
    ("job_key", "name"),
    [("scan", "scan"), ("fingerprint", "fingerprinting"), ("identification", "research")],
)
def test_direct_launch_names_the_running_job(
    qtbot: Any, tmp_path: Path, job_key: str, name: str
) -> None:
    from PySide6.QtCore import QThread

    window = _window(qtbot, tmp_path)
    job = next(job for job in window.controller_jobs() if job.key == job_key)
    job.thread = QThread(window)
    try:
        assert window._reject_start_while_busy()
        assert window.status_label.text() == f"Available when the {name} finishes."
        assert window.status_label.toolTip() == window.status_label.text()
    finally:
        job.thread = None


def test_undo_explains_a_scan_started_before_the_click(qtbot: Any, tmp_path: Path) -> None:
    from PySide6.QtCore import QThread

    window = _window(qtbot, tmp_path)
    window._last_file_receipt = object()
    scan = next(job for job in window.controller_jobs() if job.key == "scan")
    scan.thread = QThread(window)
    try:
        controller = window.review_apply_controller
        controller.undo_last_file_changes()
        assert (
            window.review_page.review_action_status.text() == "Undo waits until the scan finishes."
        )
        assert controller.mutation_job.thread is None
    finally:
        scan.thread = None
        window._last_file_receipt = None


def test_second_add_to_musicbrainz_click_says_it_waits(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import musicbrainz_add_release

    started, release = Event(), Event()

    def hold(*_args: object) -> dict[str, object]:
        started.set()
        if not release.wait(5):
            raise RuntimeError("The held page preparation was never released.")
        return {}

    monkeypatch.setattr(musicbrainz_add_release, "prepare_add_release", hold)
    window = _window(qtbot, tmp_path)
    page = window.library_page
    page._albums_add_to_musicbrainz("invented-album-a")
    try:
        qtbot.waitUntil(started.is_set)
        before = _words(window)
        page._albums_add_to_musicbrainz("invented-album-b")
        assert _words(window) != before, "the second album's click did nothing and said nothing"
    finally:
        release.set()
        qtbot.waitUntil(lambda: not page._add_release_runner.busy)


@pytest.mark.parametrize("repair", ("frames", "lossless"))
def test_second_repair_click_says_it_waits(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repair: str
) -> None:
    window = _window(qtbot, tmp_path)
    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: False)
    controller = window.audio_tools_controller
    before = _words(window)
    if repair == "frames":
        controller._frame_phase = "preview"
        controller.repair_selected_truncated_frames()
        controller._frame_phase = ""
    else:
        controller._lossless_phase = "preview"
        controller._start_lossless_repair("flac")
        controller._lossless_phase = ""
    assert _words(window) != before, "a repair already in progress refused the click silently"


# -- Tools result rows: the track context menu ---------------------------------------------------


def test_tool_row_menu_while_the_tool_works_is_not_silent(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.tool_run import ToolRow, ToolRunPage

    window = _window(qtbot, tmp_path)
    page = ToolRunPage(object)
    qtbot.addWidget(page)
    window.track_menu_controller.attach_tool_run(page)
    installer = window.track_menu_controller.installers["toolRun"]
    row = ToolRow("invented-song.flac", ("Invented",), "why", choices=("Invented value",))
    monkeypatch.setattr(page, "_selected_row", lambda: row)
    assert installer.build() is not None  # the menu exists while the tool is idle

    monkeypatch.setattr(ToolRunPage, "busy", property(lambda _page: True))
    before = _words(window)
    menu = installer.build()
    assert menu is not None or _words(window) != before, "right-click did nothing while busy"


# -- Assistant -----------------------------------------------------------------------------------


def test_assistant_apply_held_by_a_running_job_says_so(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    controller = window.review_apply_controller
    monkeypatch.setattr(controller, "_refused", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: True)
    before = _words(window)
    assert controller.start_assistant_apply(object()) is False
    assert _words(window) != before, "the Assistant's Apply was refused without a word"


# -- Settings ------------------------------------------------------------------------------------


def test_settings_save_shortcut_in_safe_mode_is_not_silent(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    workspace = window.settings_workspace
    sequences = {shortcut.key().toString() for shortcut in workspace.findChildren(QShortcut)}
    assert {"Ctrl+Return", "Ctrl+Enter"} <= sequences
    assert "Ctrl+S" not in sequences
    workspace.set_read_only(True)
    before = _words(window)
    workspace._save_from_shortcut()
    assert _words(window) != before, "Saving from the Settings shortcut said nothing"


@pytest.mark.parametrize(
    ("kind", "named_holder"),
    [
        ("automation API server", "the automation server"),
        ("automation MCP server", "Close the AI app that started it"),
        ("desktop app", "Close the other window or work there"),
    ],
)
def test_read_only_actions_name_the_writer_in_the_same_words(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, named_holder: str
) -> None:
    from beatneat.db.writer_lease import LeaseHolder

    window = _window(qtbot, tmp_path)
    lease = window.writer_lease_controller
    writer = SimpleNamespace(
        state="read_only",
        holder_record=LeaseHolder(kind, 123, "test-machine:123:synthetic"),
        check_change=lambda: "The writer lease is held.",
    )
    with monkeypatch.context() as held:
        held.setattr(lease, "_database_writer", writer)
        held.setattr(lease, "show_database_writer_state", lambda: None)
        expected = lease.review_read_only_hint("apply this change")
        assert named_holder in expected and "Take over writing" not in expected
        assert window.track_menu_controller.change_blocker("files") == expected
        assert lease.unrouted_tool_reason() == expected
        reason = window.look_alikes_controller._duplicate_write_refusal(ask=False)
        assert reason == "Not started · " + expected


# -- A message must only add words ---------------------------------------------------------------


def test_folder_artwork_full_size_view_still_opens_during_an_audit(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Released code opened the full-size picture during the page's audit (only the picture
    read blocked it). The part now refuses it with a message: it changed whether it runs."""

    from beatneat.ui.folder_art_panel import FolderArtworkPanel
    from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
    from beatneat.ui.tool_run import AuditOutcome, ToolRunPage

    monkeypatch.setattr(FolderArtworkPanel, "_load_history", lambda _panel: None)
    started, release = Event(), Event()

    class HeldAudit(FolderArtworkTool):
        def audit(self, *_args: Any, **_kwargs: Any) -> AuditOutcome:
            started.set()
            if not release.wait(10):
                raise RuntimeError("The held folder artwork audit never finished.")
            return AuditOutcome((), "No findings", "Read-only", 0)

    page = ToolRunPage(object)
    qtbot.addWidget(page)
    page.open_tool(HeldAudit(), last_audit=None)
    panel = page.picture_panel
    assert isinstance(panel, FolderArtworkPanel)
    reads: list[str] = []
    monkeypatch.setattr(panel._runner, "start", lambda phase, _work: not reads.append(phase))
    page.audit()
    try:
        qtbot.waitUntil(started.is_set)
        panel._review = SimpleNamespace(now=object(), proposed=object())
        panel._view(current=True)
        assert reads == ["full_size"], panel.reason.text()
    finally:
        panel._review = None
        release.set()
        qtbot.waitUntil(lambda: not page.busy)
