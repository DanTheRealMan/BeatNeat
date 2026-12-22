"""0.8.62 (apply-recovery-walk): the desktop side of the 2026-11-29 Bulk Apply.

* Settings' backup usage is never walked again the moment its walk ends (it walked the NAS
  recovery folder back to back for the whole session: a walk of 9-20 minutes was never "current").
* The recovery check's progress names the files counted so far.
* The write confirmation says why its button is disabled, beside the button and in its tooltip;
  its required choice and buttons stay on the screen however long the problems are, at Large
  text; the playlist problem names how many playlists and links to their list; the server
  Apply's confirmation (the browser review's desktop path) shows the same.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget
from tests.ui.test_v0774_background_startup import _backup_folder, _QueueReads
from tests.ui.test_v0774_background_startup import _window as _startup_window

import beatneat.application.recovery_capacity as recovery_capacity
import beatneat.ui.server_review_apply as server_review_apply
from beatneat.application.playlist_file_updates import LEAVE_PLAYLISTS_UNCHANGED
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import backup_controls
from beatneat.ui.main_window import MainWindow
from beatneat.ui.playlist_file_confirmation import (
    playlist_exception_dialog_fields,
    playlist_removal_dialog_fields,
)
from beatneat.ui.review_progress import recovery_detail
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.write_confirmation import (
    SHOW_THE_LIST,
    ChangeRow,
    CoverCandidateOption,
    CoverChoice,
    CoverPicture,
    CoverSection,
    StructuredWriteDialog,
    WriteConfirmationPanel,
    WriteConfirmationSpec,
)

_WAIT_MS = 30_000
_TICK = f"Tick \u201c{LEAVE_PLAYLISTS_UNCHANGED}\u201d to continue"


def _spec(**changes: Any) -> WriteConfirmationSpec:
    spec = WriteConfirmationSpec(
        title="Apply 2 changes",
        summary="Tags change in 2 files.",
        rows=(
            ChangeRow("Afterglow · Neon Atlas", "Album", "Summer Hits", "Afterglow"),
            ChangeRow("Back Roads · The Copper Foxes", "Album date", "2003", "1978"),
        ),
        unchanged=("the audio",),
        steps=("Check each file.", "Back up each file.", "Write and verify."),
        reversibility="Undo restores every file.",
    )
    return replace(spec, **changes)


def _playlist_entries(count: int) -> list[dict[str, str | None]]:
    return [
        {"path": f"C:/Music/Playlists/List {index}.m3u", "reason": "The new path can't be written."}
        for index in range(count)
    ]


def _inside(widget: QWidget, window: QWidget) -> bool:
    """Whether ``widget`` is shown whole inside ``window``'s own rectangle."""

    top_left = widget.mapTo(window, QPoint(0, 0))
    return widget.isVisible() and window.rect().contains(QRect(top_left, widget.size()))


@pytest.fixture
def large_text() -> Iterator[QApplication]:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    previous = application.styleSheet()
    application.setStyleSheet(stylesheet_for_theme("midnight", "large"))
    yield application
    application.setStyleSheet(previous)


# --- Settings' backup usage ------------------------------------------------------------------


def test_a_measurement_that_just_ended_is_not_walked_again_at_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery_capacity.clear_recovery_usage_cache()
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    walks: list[Path] = []
    real_measure = backup_controls.measure_recovery_usage  # type: ignore[attr-defined]

    def measure(path: Path, **options: object) -> object:
        walks.append(path)
        return real_measure(path, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(backup_controls, "measure_recovery_usage", measure)
    window, _factory = _startup_window(qtbot, tmp_path, defer=False, backup_directory=str(root))
    controls = window.backup_controls
    status = window.settings_controls.backup_usage_status
    qtbot.waitUntil(lambda: status.text().startswith("2 files ·"), timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: not controls._backup_usage_runner.busy, timeout=_WAIT_MS)
    walked = len(walks)
    # The walk took longer than ten minutes and a write was journaled while it ran (the
    # Bulk Apply's own activity row): its figures are not "current" when it ends. Before 0.8.62
    # that end started the next walk at once, for the whole session.
    measurement = controls._backup_usage_measurement
    assert measurement is not None and measurement.journal_mark is not None
    controls._backup_usage_measurement = replace(
        measurement, started_monotonic=measurement.started_monotonic - 700.0
    )
    controls._backup_usage_mark_after = tuple(value + 1 for value in measurement.journal_mark)
    controls._on_backup_usage_runner_busy(False)
    qtbot.wait(200)
    assert len(walks) == walked
    assert not controls._backup_usage_runner.busy
    assert status.text().startswith("2 files ·")
    recovery_capacity.clear_recovery_usage_cache()


# --- the recovery check's progress -----------------------------------------------------------


def test_the_recovery_check_names_the_files_counted_so_far(qtbot: Any, tmp_path: Path) -> None:
    assert (
        recovery_detail(2_000, 12_345)
        == "Checking the recovery folder\u2026 12,345 files so far \u00b7 2,000 folders"
    )
    assert recovery_detail(1, None) == "Checking the recovery folder\u2026 1 folder so far"
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(),
    )
    qtbot.addWidget(window)
    controller = window.review_apply_controller
    root = tmp_path / "recovery"
    root.mkdir()
    shown: list[str] = []
    controller.steps.detail.connect(shown.append)
    key = recovery_capacity.recovery_root_key(root)
    with recovery_capacity._USAGE_CACHE_LOCK:
        recovery_capacity._WALK_PROGRESS[key] = 40
        recovery_capacity._WALK_FILES[key] = 900
    try:
        controller._preflight_detail_at = 0.0
        controller._folder_progress(root)(40)
        controller._preflight_detail_at = 0.0
        controller._folder_progress()(40)
    finally:
        with recovery_capacity._USAGE_CACHE_LOCK:
            recovery_capacity._WALK_PROGRESS.pop(key, None)
            recovery_capacity._WALK_FILES.pop(key, None)
    assert shown == [
        "Checking the recovery folder\u2026 900 files so far \u00b7 40 folders",
        "40 folders",
    ]


# --- the write confirmation ------------------------------------------------------------------


def test_a_disabled_write_button_says_why_beside_it_and_in_its_tooltip(qtbot: Any) -> None:
    fields = playlist_exception_dialog_fields(_playlist_entries(1))
    dialog = StructuredWriteDialog(_spec(**fields))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    panel = dialog.panel
    reason = panel.blocked_reason_label
    assert not panel.confirm_button.isEnabled()
    assert panel.blocked_reason() == _TICK
    assert reason.isVisible() and reason.text() == _TICK
    assert panel.confirm_button.toolTip() == _TICK
    # Beside the buttons: on their row, just before Cancel.
    button = panel.confirm_button.geometry()
    beside = reason.geometry()
    assert beside.right() <= panel.cancel_button.geometry().left()
    assert button.top() <= beside.center().y() <= button.bottom()
    assert not panel.key_hint.isVisible()  # Ctrl+Enter does nothing while disabled

    assert panel.acknowledgement_box is not None
    panel.acknowledgement_box.click()
    assert panel.confirm_button.isEnabled()
    assert panel.blocked_reason() == ""
    assert not reason.isVisible() and panel.confirm_button.toolTip() == ""
    assert panel.key_hint.isVisible()


def test_a_cover_confirmation_says_to_pick_a_cover_or_check_a_track(qtbot: Any) -> None:
    picture = CoverPicture(None, "600 x 600 · from the album folder")
    track = CoverChoice("one", "One · Neon Atlas", "Now: no cover")
    tie = CoverSection(
        title="Afterglow",
        cover=CoverPicture(None, "Two covers are tied"),
        choices=(),
        key="afterglow",
        candidates=(
            CoverCandidateOption("front", picture, choices=(track,)),
            CoverCandidateOption("back", picture, choices=(track,)),
        ),
    )
    spec = _spec(rows=(), cover_sections=(tie,), count_label=lambda count: f"Embed {count}")
    tied = WriteConfirmationPanel(spec)
    qtbot.addWidget(tied)
    assert not tied.confirm_button.isEnabled()
    assert tied.blocked_reason() == "Pick at least one cover to continue"
    assert tied.confirm_button.toolTip() == "Pick at least one cover to continue"
    assert tied.pick("afterglow", "front")
    assert tied.confirm_button.isEnabled() and tied.confirm_button.toolTip() == ""

    unchecked = CoverSection(
        title="Back Roads",
        cover=picture,
        choices=(replace(track, key="two", checked=False),),
    )
    plain = WriteConfirmationPanel(replace(spec, cover_sections=(unchecked,)))
    qtbot.addWidget(plain)
    assert plain.blocked_reason() == "Check at least one track to continue"
    assert plain.blocked_reason_label.text() == "Check at least one track to continue"
    plain.choice_boxes["two"].click()
    assert plain.confirm_button.isEnabled() and plain.blocked_reason_label.isHidden()


def test_the_required_choice_and_the_buttons_stay_on_a_small_screen_at_large_text(
    qtbot: Any, large_text: QApplication
) -> None:
    # 32 files, each with a problem, and three playlists that can't be updated: the case of
    # 2026-11-29. The test screen (800 x 600 offscreen) is smaller than 1366 x 768.
    problems = tuple(
        f"Left out: Track {index:02}.mp3: it changed on disk since it was approved. "
        "It stays in Review."
        for index in range(32)
    )
    rows = tuple(ChangeRow(f"Track {index:02}", "Album", "Old", "New") for index in range(32))
    fields = playlist_exception_dialog_fields(_playlist_entries(3), problems)
    dialog = StructuredWriteDialog(_spec(rows=rows, **fields))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    large_text.processEvents()
    screen = dialog.screen().availableGeometry()
    assert dialog.height() <= min(768, screen.height())
    assert dialog.width() <= screen.width()
    panel = dialog.panel
    assert panel.acknowledgement_box is not None
    for widget in (panel.acknowledgement_box, panel.confirm_button, panel.cancel_button):
        assert _inside(widget, dialog), widget.objectName()
    assert _inside(panel.blocked_reason_label, dialog)
    # What does not fit scrolls above them.
    assert panel.body_scroll is not None
    assert panel.body_scroll.verticalScrollBar().maximum() > 0


def test_the_playlist_problem_names_how_many_and_links_to_their_list(qtbot: Any) -> None:
    entries = [
        {"path": "C:/Music/A.m3u", "reason": "The new path can't be written."},
        {"path": "C:/Music/A.m3u", "reason": "Another entry can't be written."},
        {"path": "C:/Music/B.m3u", "reason": "The playlist is read-only."},
    ]
    fields = playlist_exception_dialog_fields(entries, ("Left out: Estuary.mp3.",))
    line = (
        "2 local playlists can't be updated: tick "
        f"\u201c{LEAVE_PLAYLISTS_UNCHANGED}\u201d to apply without changing them."
    )
    assert fields["details_problem"] == line and fields["problems"][-1] == line
    one = playlist_exception_dialog_fields(entries[:1])
    assert one["details_problem"].startswith("1 local playlist can't be updated")
    assert one["details_problem"].endswith("without changing it.")
    dialog = StructuredWriteDialog(_spec(**fields))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    panel = dialog.panel
    label = panel.problems_label
    assert label.textFormat() == Qt.TextFormat.RichText
    assert f'<a href="more">{SHOW_THE_LIST}</a>' in label.text()
    assert "Left out: Estuary.mp3." in label.text()
    assert panel.more_button is not None and panel.extra_details is not None
    assert not panel.extra_details.isVisible()
    label.linkActivated.emit("more")
    assert panel.more_button.isChecked() and panel.extra_details.isVisible()
    assert "C:/Music/B.m3u - The playlist is read-only." in panel.extra_details.toPlainText()
    # A removal that already chose to leave the playlists asks nothing and says so.
    chosen = playlist_removal_dialog_fields(
        {"playlist_problems": entries, "playlist_removal_choice": "leave_playlists"}
    )
    assert chosen["required_acknowledgement"] == ""
    assert chosen["details_problem"] == (
        "2 local playlists can't be updated: as you chose, they stay unchanged."
    )
    assert chosen["problems"] == (chosen["details_problem"],)


def test_the_server_apply_confirmation_gives_the_same_reason(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = SimpleNamespace(path=tmp_path / "Afterglow.mp3")
    manifest = SimpleNamespace(
        source=source,
        backup_path=tmp_path / "recovery" / ("a" * 32) / "Afterglow.mp3",
        managed_values=SimpleNamespace(
            cleared=(), disc_title=None, sort_names=None, song_artists=None, conductor=None
        ),
        companions=(),
        playlist_edits=(),
        takes_files_along=False,
        artwork=None,
    )
    monkeypatch.setattr(
        server_review_apply,
        "inspect_media",
        lambda _path: SimpleNamespace(status="ok", metadata=None),
    )
    monkeypatch.setattr(server_review_apply, "capture_source_identity", lambda _path: source)
    monkeypatch.setattr(
        server_review_apply,
        "apply_change_rows",
        lambda *_args, **_options: (ChangeRow("Afterglow.mp3", "Album", "Old", "New"),),
    )
    monkeypatch.setattr(server_review_apply, "mutation_path_change_kind", lambda _manifest: "none")
    preview = {
        "recovery_capacity": {"allowed": True},
        "playlist_problems": _playlist_entries(2),
    }
    spec = server_review_apply._review_confirmation(
        preview,
        (manifest,),  # type: ignore[arg-type]
        {},
        keeping_current_cover=False,
    )
    assert spec.required_acknowledgement == LEAVE_PLAYLISTS_UNCHANGED
    assert spec.details_problem.startswith("2 local playlists can't be updated")
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert not dialog.panel.confirm_button.isEnabled()
    assert dialog.panel.blocked_reason_label.text() == _TICK
    assert dialog.panel.confirm_button.toolTip() == _TICK
