"""0.8.17: Use the album's main cover on N tracks… in the Albums view.

The details panel offers it for a Mixed covers album (its one amber button, counting the odd
tracks from the album's plan); the selection bar for several albums; the pre-review is the one
structured write confirmation (the main cover large with its size and source, each odd track with
its current thumbnail and a checkbox, problems first, one amber button that counts the checked
tracks); the write goes through the existing cover write and the completion message offers Undo.
A synthetic library in temporary folders only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QItemSelection, QItemSelectionModel
from PySide6.QtWidgets import QMessageBox
from tests.unit.automation.cover_facts_support import picture, track

from beatneat.application import album_index
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.ui.albums_controller import AlbumsController
from beatneat.ui.main_window import MainWindow
from beatneat.ui.mixed_covers_flow import mixed_covers_spec, write_label
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import WriteConfirmationPanel

MAIN = picture(600, seed=1)
OTHER = picture(500, seed=7)


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    music = tmp_path / "Music"
    for number in (1, 2, 3):
        track(music / "Glasshouse" / f"0{number}.mp3", title=f"Song {number}", cover=MAIN)
    track(music / "Glasshouse" / "04.mp3", title="Song 4", cover=OTHER)
    track(music / "Other" / "01.mp3", title="Solo", album="Other", cover=MAIN)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    backups = tmp_path / "backups"
    backups.mkdir()
    service.update_settings({"embed_artwork": True, "backup_directory": str(backups)})
    service.add_root(music)
    service.scan(roots=[music])
    album_index.clear_album_caches()
    try:
        yield service, music
    finally:
        service.close()
        album_index.clear_album_caches()


def _window(qtbot: Any, service: AutomationService) -> MainWindow:
    window = MainWindow(service.session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    return window


def _open_albums(qtbot: Any, window: MainWindow) -> AlbumsController:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_workspace.albums_view_button.click()
    controller = window.albums_controller
    qtbot.waitUntil(
        lambda: controller.index is not None and controller.facts.loaded and not controller.reading,
        timeout=20_000,
    )
    controller.set_filter("all")
    return controller


def _select(controller: AlbumsController, title: str) -> None:
    model = controller.view.model
    row = next(row for row, entry in enumerate(model.rows) if entry.title == title)
    chosen = QItemSelection(model.index(row, 0), model.index(row, model.columnCount() - 1))
    selection = controller.view.grid.selectionModel()
    selection.select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)
    selection.setCurrentIndex(model.index(row, 0), QItemSelectionModel.SelectionFlag.NoUpdate)


def _cover(path: Path) -> bytes | None:
    cover = read_media_embedded_front_cover(path)
    return None if cover is None else bytes(cover.data)


def test_the_details_panel_offers_the_fix_and_the_write_is_confirmed_once(
    qtbot: Any, library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    odd = music / "Glasshouse" / "04.mp3"
    asked: list[str] = []

    def answer(_parent: object, title: str, text: str, *_args: object) -> object:
        asked.append(f"{title}\n{text}")
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    window = _window(qtbot, service)
    window.show()
    qtbot.waitExposed(window)
    try:
        controller = _open_albums(qtbot, window)
        view = window.albums_view
        _select(controller, "Glasshouse")
        view.set_details_visible(True)
        controller._current_changed()
        button = view.details.main_cover_button
        qtbot.waitUntil(
            lambda: button.text() == "Use the album's main cover on 1 track…", timeout=20_000
        )
        from beatneat.ui.albums_view import badge_word

        assert (
            badge_word(view.model.states(view.model.entry(view.grid.currentIndex().row()).key))
            == "Mixed"
        )
        songs = view.album_track_list
        assert all(not songs.item(i).icon().isNull() for i in range(4))
        assert sum("Most common" in songs.item(i).text() for i in range(4)) == 3
        assert "Use this one for all" in view.main_cover_button.text()
        assert button.isVisible() and button.isEnabled()
        assert button.property("kind") == "write"
        # An album with one picture offers nothing.
        _select(controller, "Other")
        controller._current_changed()
        assert not view.details.main_cover_button.isVisibleTo(view.details)
        # The selection bar offers it only for Mixed covers albums.
        assert not view.main_cover_button.isEnabled()
        _select(controller, "Glasshouse")
        controller._current_changed()
        assert view.main_cover_button.isEnabled()
        qtbot.waitUntil(lambda: button.isEnabled(), timeout=20_000)
        button.click()
        flow = controller.main_covers
        assert flow is not None
        qtbot.waitUntil(lambda: flow.last_result is not None and not flow.busy, timeout=30_000)
        # One confirmation, naming the action with its count, the cover's size and the track.
        assert len(asked) == 1
        assert asked[0].startswith("Write the cover to 1 track")
        assert "600 \u00d7 600 px" in asked[0] and "[x] Song 4 (04.mp3)" in asked[0]
        assert flow.last_result["tracks_written"] == 1
        assert _cover(odd) == MAIN
        assert any("glasshouse" in key for key in controller.applied)
    finally:
        window.close()


def test_the_completion_message_undoes_the_write(
    qtbot: Any, library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    odd = music / "Glasshouse" / "04.mp3"
    before = odd.read_bytes()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    window = _window(qtbot, service)
    try:
        controller = _open_albums(qtbot, window)
        flow = controller.main_covers
        assert flow is not None
        announced: list[Any] = []
        flow.host = type(flow.host)(
            **{
                **{name: getattr(flow.host, name) for name in flow.host.__dataclass_fields__},
                "announce": lambda title, detail, undo: announced.append((title, undo)),
            }
        )
        key = next(entry.key for entry in controller.index.albums if entry.title == "Glasshouse")
        assert flow.start([key])
        qtbot.waitUntil(lambda: flow.last_result is not None and not flow.busy, timeout=30_000)
        ((title, undo),) = announced
        assert title == "Wrote the album's main cover to 1 track" and undo is not None
        undo()
        qtbot.waitUntil(lambda: not flow.busy and len(announced) == 2, timeout=30_000)
        assert odd.read_bytes() == before
    finally:
        window.close()


def _preview() -> dict[str, Any]:
    return {
        "albums": [
            {
                "key": "k",
                "album": "Glasshouse",
                "album_artist": "Juniper Vale",
                "tracks": 4,
                "status": "offered",
                "main_cover": {
                    "source_path": r"M:\Music\Main Library\Juniper Vale\Glasshouse\01.mp3",
                    "width": 1200,
                    "height": 1200,
                    "bytes": 412_000,
                    "tracks": 2,
                    "renditions": 2,
                },
                "odd_tracks": [
                    {
                        "record_id": 7,
                        "path": r"M:\Music\Device Copies\F01\ABCD.mp3",
                        "title": "Song 3",
                        "picture": {"width": 500, "height": 500},
                        "protection": None,
                        "checked": True,
                        "why": "It carries another picture (500 x 500 px).",
                        "current": True,
                    },
                    {
                        "record_id": 8,
                        "path": r"M:\Music\Main Library\Juniper Vale\Glasshouse\04.mp3",
                        "title": "Song 4",
                        "picture": {"width": 900, "height": 900},
                        "protection": "reviewed",
                        "checked": False,
                        "why": "It carries another picture. Its cover is a reviewed cover.",
                        "current": True,
                    },
                ],
            },
            {
                "key": "va",
                "album": "Summer Hits",
                "status": "skipped",
                "skipped": "compilation",
                "why": "A compilation.",
            },
        ],
        "tracks_left_out": 0,
        "confirmation_id": "c",
    }


def test_the_confirmation_shows_the_cover_large_and_problem_rows_first(qtbot: Any) -> None:
    spec = mixed_covers_spec(_preview(), {})
    assert spec is not None
    assert spec.title == "Write the cover to 1 track" and spec.kind == "write"
    (section,) = spec.cover_sections
    assert "1,200 \u00d7 1,200 px" in section.cover.caption
    assert "from 01.mp3" in section.cover.caption and "largest copy" in section.cover.caption
    # The protected track is a problem row: first, unchecked.
    first, second = section.ordered()
    assert first.key == "8" and first.flagged and not first.checked
    assert second.key == "7" and second.checked
    assert any("1 album left out" in problem for problem in spec.problems)
    assert any("reviewed, kept, waiting or stand-in" in problem for problem in spec.problems)
    panel = WriteConfirmationPanel(spec)
    qtbot.addWidget(panel)
    assert panel.confirm_button.text() == "Write the cover to 1 track"
    assert panel.confirm_button.property("kind") == "write"
    panel.choice_boxes["8"].setChecked(True)
    assert panel.confirm_button.text() == write_label(2) == "Write the cover to 2 tracks"
    assert panel.chosen_keys() == {"7", "8"}
    panel.choice_boxes["7"].setChecked(False)
    panel.choice_boxes["8"].setChecked(False)
    assert not panel.confirm_button.isEnabled()
    assert not panel.table.isVisibleTo(panel)


def test_mixed_covers_uses_the_current_writer_explanation(qtbot: Any, tmp_path: Path) -> None:
    from dataclasses import replace

    from tests.ui.test_v0775_writer_takeover_window import MCP_SERVER_KIND, SERVER
    from tests.ui.test_v0775_writer_takeover_window import _window as writer_window

    from beatneat.ui.mixed_covers_flow import window_host

    window, *_ = writer_window(qtbot, tmp_path, replace(SERVER, kind=MCP_SERVER_KIND))
    reason = window_host(window).write_blocker([])
    assert reason and "Close the AI app" in reason and "Take over writing" not in reason


def test_nothing_offered_makes_no_confirmation() -> None:
    preview = _preview()
    preview["albums"] = preview["albums"][1:]
    assert mixed_covers_spec(preview, {}) is None


def test_the_buttons_and_the_note_hold_at_large_text(
    qtbot: Any, library: tuple[AutomationService, Path]
) -> None:
    service, _music = library
    window = _window(qtbot, service)
    try:
        controller = _open_albums(qtbot, window)
        details = window.albums_view.details
        details.set_main_cover("none", 0, "No clear main cover: two pictures tie.")
        assert details.main_cover_note.text().startswith("No clear main cover")
        assert not details.main_cover_button.isEnabled()
        details.set_main_cover("better", 0, "Its main cover is only 200 x 200 px.")
        assert details.main_cover_button.text() == "Find a better cover…"
        assert details.main_cover_button.property("mainCoverAction") == "choose_cover"
        details.set_main_cover("offer", 12)
        assert details.main_cover_button.text() == "Use the album's main cover on 12 tracks…"
        assert details.main_cover_button.property("mainCoverAction") == "main_cover_album"
        assert controller.main_covers is not None
    finally:
        window.close()
