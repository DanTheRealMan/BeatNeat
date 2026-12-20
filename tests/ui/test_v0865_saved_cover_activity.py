"""0.8.65 review: Activity lists the covers still waiting; a file being read costs nothing; and
Keep current artwork counts as it was at the Apply's click.

* An Apply that could not write a saved cover (here: embedding was off) leaves it owed. Activity
  says so above its rows and offers **Write them now…**, which lists the files in one
  confirmation and writes each cover as an Apply's is.
* While research or library processing reads a file, its saved cover waits in memory. Before,
  each look (four a second) read the database again and wrote the status line.
* Keep current artwork is read at the Apply's click. Before, it was read when Review refreshed
  after the write, so a tick or untick made meanwhile decided the saved cover.
* An approval whose chosen cover is shown only as a preview approves the tags at once and saves
  the picture when it arrives, with a bounded wait and Cancel. Before, the download ran inside
  the approval, so a slow source held every Review decision after it.

Invented names only.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from PySide6.QtWidgets import QMessageBox, QPushButton
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_v0865_review_saved_covers import (
    _choose_cover,
    _cover_decisions,
    _embedded,
    _library,
    _picture,
    _row_of,
    _select,
    _state,
    _window,
)
from tests.ui.test_v0865_saved_cover_review_fixes import (
    _approve_with_covers,
    _bulk_apply,
    _settled,
    _waits,
)

from beatneat.ui import activity_wiring, approval_cover_saves
from beatneat.ui import artwork_apply_controller as artwork_apply_module
from beatneat.ui.main_window import MainWindow


def test_activity_lists_the_covers_still_waiting_and_write_them_now_writes_them(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    status = window.review_page.cover_art_metadata_status

    def turn_embedding_off() -> None:
        # Confirm the cover writes first. Turning the setting off before confirmation
        # leaves a saved picture for the next Apply, rather than a write already owed.
        window._user_settings = window._user_settings.model_copy(update={"embed_artwork": False})

    _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=turn_embedding_off)
    qtbot.waitUntil(lambda: "not embedded" in status.text(), timeout=15_000)
    assert all(_waits(session_factory, song) for song in songs)
    assert all(_embedded(song) != _ONE_PIXEL_PNG for song in songs)
    window._user_settings = window._user_settings.model_copy(update={"embed_artwork": True})

    workspace = window.activity_workspace
    window.activity_controller.refresh()
    qtbot.waitUntil(lambda: workspace.saved_covers_banner.isVisibleTo(workspace), timeout=10_000)
    assert workspace.saved_covers_title.text() == "2 confirmed covers are waiting to be written"
    assert workspace.saved_covers_text.text().startswith("one.mp3, two.mp3. ")
    assert workspace.write_saved_covers_button.text() == "Write them now…"

    specs: list[Any] = []

    def confirm(_parent: object, spec: Any, **_options: object) -> bool:
        specs.append(spec)
        return True

    monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
    workspace.write_saved_covers_button.click()

    qtbot.waitUntil(
        lambda: all(_embedded(song) == _ONE_PIXEL_PNG for song in songs), timeout=20_000
    )
    qtbot.waitUntil(lambda: all(_settled(session_factory, song) for song in songs), timeout=10_000)
    (spec,) = specs
    assert [row.track for row in spec.rows] == ["one.mp3", "two.mp3"]
    assert spec.confirm_label == "Write 2 covers"
    window.activity_controller.refresh()
    qtbot.waitUntil(
        lambda: not workspace.saved_covers_banner.isVisibleTo(workspace), timeout=10_000
    )


def test_a_file_being_read_waits_in_memory_and_is_written_once_free(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    # Research starts reading the first file once the Apply has written it (a read during
    # the Apply holds the Apply itself).
    being_read: set[Path] = set()
    original = window._background_processing_conflicts

    def conflicts(paths: tuple[Path, ...]) -> bool:
        return any(path.absolute() in being_read for path in paths) or original(paths)

    monkeypatch.setattr(window, "_background_processing_conflicts", conflicts)
    reads: list[object] = []
    real_read = artwork_apply_module.covers_waiting_after_apply

    def counting(session: Any, paths: Any) -> Any:
        reads.append(paths)
        return real_read(session, paths)

    monkeypatch.setattr(artwork_apply_module, "covers_waiting_after_apply", counting)
    _bulk_apply(
        qtbot, monkeypatch, window, songs, when_noted=lambda: being_read.add(songs[0].absolute())
    )

    controller = window.artwork_apply_controller
    qtbot.waitUntil(lambda: _embedded(songs[1]) == _ONE_PIXEL_PNG, timeout=15_000)
    # The free file's cover write has ended (its outcome is on the status line).
    qtbot.waitUntil(
        lambda: _settled(session_factory, songs[1]) and not controller._saved_cover_write_running,
        timeout=10_000,
    )
    qtbot.waitUntil(lambda: bool(controller._saved_covers_being_read), timeout=5_000)
    looked = len(reads)
    status_writes: list[str] = []
    window.review_page.cover_art_metadata_status.setText("")
    qtbot.wait(1_500)  # six looks at a quarter of a second each
    status_writes.append(window.review_page.cover_art_metadata_status.text())
    assert len(reads) == looked  # no database read while the file is being read
    assert status_writes == [""]
    assert controller._saved_cover_timer.isActive()
    assert _waits(session_factory, songs[0])

    being_read.clear()
    qtbot.waitUntil(lambda: _embedded(songs[0]) == _ONE_PIXEL_PNG, timeout=15_000)
    qtbot.waitUntil(lambda: _settled(session_factory, songs[0]), timeout=10_000)
    assert not controller._saved_covers_being_read


def test_keep_current_artwork_counts_as_it_was_at_the_apply_click(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one",))
    (song,) = songs
    _select(window, (_row_of(window, song),))
    _choose_cover(window)  # a cover is shown for the track
    box = window.review_page.keep_current_artwork_checkbox
    box.setChecked(True)  # and left out at the click
    controller = window.artwork_apply_controller
    original = controller.note_written_paths

    def reviewer_moves_on(paths: Any) -> None:
        # Meanwhile the reviewer unticks the box (on this or another selection) before
        # Review's refresh names the written file.
        box.setChecked(False)
        original(paths)

    monkeypatch.setattr(controller, "note_written_paths", reviewer_moves_on)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    window.findChild(QPushButton, "applySelectedChangesButton").click()

    qtbot.waitUntil(
        lambda: _cover_decisions(session_factory, song)[-1].status == "revoked", timeout=30_000
    )
    assert str(ID3(song).get("TIT2")) == "Quiet Harbour one"
    assert _embedded(song) != _ONE_PIXEL_PNG  # the current cover is kept
    assert not controller._saved_cover_paths


# -- an approval's cover is saved after the approval -----------------------------------------


class _SlowCovers:
    """A cover source that answers only when the test lets it."""

    def __init__(self) -> None:
        self.answer = threading.Event()

    def fetch_full_resolution(self, _discovery: object, _candidate: object) -> Any:
        self.answer.wait(timeout=30)
        return _picture()


def _approve_with_slow_cover(
    qtbot: Any, tmp_path: Path, names: tuple[str, ...] = ("one",)
) -> tuple[Any, list[Path], MainWindow, _SlowCovers]:
    session_factory, songs = _library(tmp_path, names, same_tags=False)
    covers = _SlowCovers()
    window = _window(
        qtbot, session_factory, tmp_path, online=True, artwork_service_factory=lambda _s: covers
    )
    _select(window, (_row_of(window, songs[0]),))
    _choose_cover(window, loaded=False)  # only its preview is loaded
    window.findChild(QPushButton, "approveProposalButton").click()
    return session_factory, songs, window, covers


def test_a_slow_cover_source_never_holds_the_approval_or_the_next_decision(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, songs, window, covers = _approve_with_slow_cover(
        qtbot, tmp_path, ("one", "two")
    )
    try:
        # The tags are approved at once, and the cover is being saved.
        qtbot.waitUntil(lambda: _state(window, songs[0]) == "Approved", timeout=10_000)
        status = window.review_page.review_action_status
        assert status.text() == approval_cover_saves.SAVING
        assert window.approval_cover_saves.job.busy is not None
        assert window.approval_cover_saves.job.busy()
        assert window.approval_cover_saves.job.line().startswith("0 of 1 covers done · 0%")
        assert _cover_decisions(session_factory, songs[0]) == []
        # The next decision goes on while the source has not answered.
        _select(window, (_row_of(window, songs[1]),))
        window.findChild(QPushButton, "approveProposalButton").click()
        qtbot.waitUntil(lambda: _state(window, songs[1]) == "Approved", timeout=10_000)
    finally:
        covers.answer.set()
    qtbot.waitUntil(lambda: _state(window, songs[0]) == "Approved · Cover", timeout=10_000)
    (decision,) = _cover_decisions(session_factory, songs[0])
    assert decision.status == "active"
    assert not window.approval_cover_saves.job.busy()


def test_the_wait_for_an_approvals_cover_is_bounded(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(approval_cover_saves, "WAIT_SECONDS", 0.5)
    session_factory, (song,), window, covers = _approve_with_slow_cover(qtbot, tmp_path)
    try:
        status = window.review_page.review_action_status
        qtbot.waitUntil(lambda: "did not answer within" in status.text(), timeout=10_000)
        assert "not saved" in status.text()
        assert not window.approval_cover_saves.job.busy()
    finally:
        covers.answer.set()
    qtbot.wait(300)  # the late answer is not used
    assert _cover_decisions(session_factory, song) == []
    assert _state(window, song) == "Approved"


def test_cancel_saves_no_cover_and_the_approval_stands(qtbot: Any, tmp_path: Path) -> None:
    session_factory, (song,), window, covers = _approve_with_slow_cover(qtbot, tmp_path)
    saves = window.approval_cover_saves
    try:
        qtbot.waitUntil(lambda: saves.job.can_cancel(), timeout=10_000)
        assert saves.job.cancel()
        assert window.review_page.review_action_status.text() == approval_cover_saves.CANCELLED
        assert not saves.job.busy()
    finally:
        covers.answer.set()
    qtbot.wait(300)
    assert _cover_decisions(session_factory, song) == []
    assert _state(window, song) == "Approved"
