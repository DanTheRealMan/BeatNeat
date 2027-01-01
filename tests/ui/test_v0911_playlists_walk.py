"""0.9.11: what a walk through the Playlists page found, with the real writers and a made-up
Plex: the words and ways on after what a person does there."""

from __future__ import annotations

import errno
import os
import re
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.ui.playlists_page_fakes import ready
from tests.ui.plex_playlist_page import PlaylistService, playlist_page
from tests.ui.test_v0911_playlists_page import actions, said
from tests.ui.test_v0911_playlists_together import _page
from tests.ui.test_v0911_playlists_together import desk as desk  # the fixture

from beatneat.application.playlist_index import playlist_index_for
from beatneat.application.program_activity import read_program_changes
from beatneat.domain.playlist_arrange import PictureMark, PlaylistPicture
from beatneat.domain.scope import ScanRoot
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.playlist_copy_dialog import PlaylistCopyDialog
from beatneat.ui.playlist_picker import COLUMN_NAME
from beatneat.ui.playlist_picture import PlaylistPictureView
from beatneat.ui.playlists_page import PlaylistsPage
from beatneat.ui.program_undo import undo_answer, undo_arguments, undo_question
from beatneat.ui.theme import stylesheet_for_theme

SONGS = b"#EXTM3U\r\nA/one.mp3\r\nB/two.mp3\r\nA/one.mp3\r\nC/three.mp3\r\n"


def _file(desk: Any, tmp_path: Path, name: str, data: bytes = SONGS) -> Path:
    path = tmp_path / "Music" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    playlist_index_for(desk.service.session_factory).refresh([ScanRoot(path.parent)])
    return path


def _open(qtbot: Any, page: PlaylistsPage, playlist: str, *, repeats: bool = False) -> None:
    page.open_playlists([playlist])
    ready(qtbot, page)
    page.panel.repeats.setChecked(repeats)
    ready(qtbot, page)


def _listed(page: PlaylistsPage) -> list[str]:
    return [str(row["name"]) for row in page.picker.model.rows]


def test_a_new_playlist_file_stands_in_the_list_and_leaves_it_with_undo(
    qtbot: Any, desk: Any, tmp_path: Path
) -> None:
    drive = _file(desk, tmp_path, "Drive.m3u8")
    page, _asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"file:{drive}", repeats=True)
    page.copy_button.click()
    ready(qtbot, page)
    assert _listed(page) == ["Drive", "Drive (arranged)"], said(page)
    page.bar.undo_button.click()
    ready(qtbot, page)
    # Not "is as it was before": it is gone.
    assert said(page) == "The new playlist Drive (arranged) is gone again."
    assert _listed(page) == ["Drive"]


def test_a_refused_undo_is_not_offered_again_on_the_same_card(
    qtbot: Any, desk: Any, tmp_path: Path
) -> None:
    drive = _file(desk, tmp_path, "Drive.m3u8")
    page, _asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"file:{drive}", repeats=True)
    page.bar.apply_button.click()
    ready(qtbot, page)
    drive.write_bytes(drive.read_bytes() + b"D/four.mp3\r\n")
    page.bar.undo_button.click()
    ready(qtbot, page)
    assert page.outcome.tone == "danger" and actions(page) == ["Open History"]
    assert "You can arrange it again as it is now." in said(page)
    # The page shows it as it is now, so that can be done at once.
    assert [entry["title"] for entry in page._playlists[0].entries][-1] == "four"


def test_an_empty_playlist_file_is_empty_and_not_broken(
    qtbot: Any, desk: Any, tmp_path: Path
) -> None:
    empty = _file(desk, tmp_path, "Empty.m3u8", b"#EXTM3U\r\n")
    page, _asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"file:{empty}", repeats=True)
    assert said(page) == "" and page.panel.name.text() == "Empty"
    assert page.bar.why_label.text() == "This playlist has no songs."
    assert not page.bar.apply_button.isEnabled() and not page.copy_button.isVisible()


def test_a_playlist_that_is_gone_leaves_the_list_at_once(
    qtbot: Any, desk: Any, tmp_path: Path
) -> None:
    _file(desk, tmp_path, "Stays.m3u8")
    gone = _file(desk, tmp_path, "Gone.m3u8")
    page, _asked = _page(qtbot, desk.service)
    assert _listed(page) == ["Gone", "Stays"]
    gone.unlink()
    _open(qtbot, page, f"file:{gone}")
    assert said(page) == "Gone: This playlist is no longer there."
    assert _listed(page) == ["Stays"] and page.summary.headline_label.text() == "1 playlist"
    page.read_list()
    ready(qtbot, page)
    assert _listed(page) == ["Stays"]


def test_a_missing_recovery_folder_leads_to_its_setting(
    qtbot: Any, desk: Any, tmp_path: Path
) -> None:
    drive = _file(desk, tmp_path, "Drive.m3u8")
    desk.service.update_settings({"backup_directory": str(drive.parent / "Recovery")})
    page, asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"file:{drive}", repeats=True)
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert not asked.specs and actions(page) == ["Open Settings"], said(page)
    with qtbot.waitSignal(page.settings_requested) as opened:
        page.outcome.buttons[0].click()
    assert opened.args == ["backup_directory"]


def test_every_switch_says_what_it_does(qtbot: Any, desk: Any, tmp_path: Path) -> None:
    page, _asked = _page(qtbot, desk.service)
    panel = page.panel
    assert panel.spread_note.text() == "Keeps songs by the same artist apart."
    panel.field.setCurrentIndex(panel.field.findData("genre"))
    assert panel.spread_note.text() == "Keeps songs of the same kind apart."
    panel.show_field("artist")
    assert panel.spread_note.text() == "Keeps songs by the same artist apart."


def test_a_share_that_is_off_is_named(qtbot: Any, desk: Any, tmp_path: Path) -> None:
    drive = _file(desk, tmp_path, "Drive.m3u8")
    page, asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"file:{drive}", repeats=True)
    drive.parent.rename(tmp_path / "Off")
    page.bar.apply_button.click()
    ready(qtbot, page)
    off = "BeatNeat can't reach the folder of this playlist"
    assert not asked.specs and off in said(page) and str(drive.parent) in said(page)
    _open(qtbot, page, f"file:{drive}")
    assert said(page).startswith(f"Drive: {off}")
    # Read again: the card was about before.
    (tmp_path / "Off").rename(drive.parent)
    page.summary.check_button.click()
    ready(qtbot, page)
    assert said(page) == "" and _listed(page) == ["Drive"]


def test_history_is_offered_only_when_something_stands_there(
    qtbot: Any, desk: Any, tmp_path: Path
) -> None:
    key = desk.plex.add("Evening", ["1", "2", "1", "3"])
    page, _asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"plex:{key}", repeats=True)
    confirm = page._confirm

    def yes(parent: Any, spec: Any) -> bool:
        desk.plex.arm((1, "down"))  # Plex goes away right after the answer
        return confirm(parent, spec)

    page._confirm = yes
    page.bar.apply_button.click()
    ready(qtbot, page)
    assert "Nothing was changed." in said(page) and actions(page) == []
    assert page.arranged.changes == []


def test_a_repeat_that_is_kept_in_place_is_not_none(qtbot: Any, desk: Any, tmp_path: Path) -> None:
    drive = _file(desk, tmp_path, "Drive.m3u8")
    page, _asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"file:{drive}", repeats=True)
    assert page.panel.repeats_count.text() == "1 repeat"
    page.one.songs.kept.emit(page._playlists[0].entries[2]["entry"], True)
    ready(qtbot, page)
    assert page.panel.repeats_count.text() == "1 repeat kept in place"


def test_activity_says_that_undo_removes_a_new_playlist_file(
    qtbot: Any, desk: Any, tmp_path: Path
) -> None:
    drive = _file(desk, tmp_path, "Drive.m3u8")
    page, _asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"file:{drive}", repeats=True)
    page.copy_button.click()
    ready(qtbot, page)
    change = read_program_changes(desk.service.session_factory, limit=5)[0]
    question = undo_question(change)
    assert question.title == "Remove this new playlist file?"
    assert "Undo removes an unchanged new playlist" in question.steps[0]
    operation = change.undo_operation
    assert operation is not None
    answer = undo_answer(
        change, desk.service.invoke(operation, undo_arguments(operation, change.change_id))
    )
    assert answer.text.startswith("The new playlist file was removed.")
    assert not Path(change.name).exists() and drive.read_bytes() == SONGS


def test_a_file_that_could_not_be_saved_can_be_saved_with_a_second_click(
    qtbot: Any, desk: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drive, folder = _file(desk, tmp_path, "Drive.m3u8"), tmp_path / "Lists"
    # A copy in another directory has to resolve the relative entries.
    from beatneat.audio.synthetic_media import mpeg_frames

    for relative in ("A/one.mp3", "B/two.mp3", "C/three.mp3"):
        song = drive.parent / relative
        song.parent.mkdir(exist_ok=True)
        song.write_bytes(mpeg_frames(layer=3, frames=400, kbps=128))
    page, _asked = _page(qtbot, desk.service)
    _open(qtbot, page, f"file:{drive}", repeats=True)

    def settled(window: PlaylistCopyDialog) -> None:
        qtbot.waitUntil(
            lambda: not (window._timer.isActive() or window._runner.busy), timeout=20_000
        )

    def use(window: PlaylistCopyDialog) -> None:
        window.show()
        card = window.outcome.message_label
        if os.name == "nt":  # Other systems take this name.
            window.path.setText(str(folder / "What?.m3u8"))
            settled(window)
            assert card.text().startswith("A file can't have the name What?.m3u8.")
        window.path.setText(str(folder / "Drive.m3u8"))
        settled(window)
        assert "is not there" in card.text() and not window.write_button.isEnabled()
        # The person makes the folder and comes back.
        folder.mkdir()
        QApplication.sendEvent(window, QEvent(QEvent.Type.WindowActivate))
        settled(window)
        assert window.outcome.isHidden() and window.write_button.isEnabled(), card.text()

        def full(_file: int) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        with monkeypatch.context() as patch:
            patch.setattr(os, "fsync", full)
            window.write_button.click()
            qtbot.waitUntil(lambda: window._refused is not None, timeout=20_000)
        settled(window)
        full_drive = r"(Drive [A-Z]:|The drive for the destination folder) is full\. "
        assert re.match(full_drive, card.text()) and card.text().endswith(" Nothing changed.")
        assert window.outcome.isVisible() and list(folder.iterdir()) == []
        window.write_button.click()
        settled(window)
        assert window.written is not None and window.outcome.tone == "ok"

    page._run_copy = use
    page._export("file")
    assert (folder / "Drive.m3u8").exists()


def test_the_keys_go_on_where_the_page_goes_on(qtbot: Any, desk: Any, tmp_path: Path) -> None:
    drive = _file(desk, tmp_path, "Drive.m3u8")
    page, _asked = _page(qtbot, desk.service)
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    table = page.picker.table
    table.setFocus()
    table.setCurrentIndex(page.picker.filter.index(0, COLUMN_NAME))
    QTest.keyClick(table, Qt.Key.Key_Return)
    ready(qtbot, page)
    assert page.focusWidget() is page.panel.repeats
    page.activateWindow()
    qtbot.waitUntil(page.panel.repeats.hasFocus)
    page.panel.others.setFocus()
    QTest.keyClick(page.panel.others, Qt.Key.Key_Space)
    assert table.hasFocus()
    # The button under the list is off while the playlist is read.
    table.tick(0)
    page.arrange_button.setFocus()
    QTest.keyClick(page.arrange_button, Qt.Key.Key_Space)
    ready(qtbot, page)
    assert page._playlists[0].ref == f"file:{drive}" and page.focusWidget() is page.panel.repeats


def test_the_button_is_called_what_stands_on_it(qtbot: Any, desk: Any) -> None:
    page, _asked = _page(qtbot, desk.service)
    button = page.summary.check_button
    assert button.accessibleName() == button.text() == "Read again"


def test_the_picture_stands_beside_the_switches_in_a_window_1080_wide(
    qtbot: Any, desk: Any, tmp_path: Path
) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    old = app.styleSheet()
    register_bundled_fonts()
    app.setStyleSheet(stylesheet_for_theme("light", "medium"))
    try:
        drive = _file(desk, tmp_path, "Drive.m3u8")
        page, _asked = _page(qtbot, desk.service)
        page.resize(852, 612)  # what the menu and the lines around leave of 1080 x 720
        _open(qtbot, page, f"file:{drive}", repeats=True)
        qtbot.waitUntil(lambda: page.arrange_body.wide, timeout=5_000)
        card = page.one.card
        assert card.mapTo(page, card.rect().topLeft()).x() > page.panel.width()
        assert page.minimumSizeHint().width() <= 852
    finally:
        app.setStyleSheet(old)


def test_the_small_pictures_of_several_playlists_say_which_row_is_new(qtbot: Any) -> None:
    marks = tuple(PictureMark(place, False, False, False) for place in (0, 1, 0))
    view = PlaylistPictureView(small=True)
    qtbot.addWidget(view)
    view.resize(400, 60)
    view.set_picture(PlaylistPicture(("One", "Two"), marks, marks), after=False)
    alone = view._room.left()
    view.set_picture(PlaylistPicture(("One", "Two"), marks, marks), after=True)
    assert alone == 0 and view._room.left() >= view.fontMetrics().horizontalAdvance("After")


def test_the_headings_of_build_have_no_gap_for_songs_picked_in_library(qtbot: Any) -> None:
    page, _service = playlist_page(
        qtbot, PlaylistService(), paths=(Path("Library/01 Lantern Song.mp3"),), from_selection=True
    )
    assert (page.order_heading.text(), page.save_heading.text()) == ("3 · Order", "1 · Destination")
    page.source.buttons["rules"].click()
    assert (page.order_heading.text(), page.save_heading.text()) == ("4 · Order", "1 · Destination")
