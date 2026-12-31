"""0.9.10: who chooses a folder with a few files gets a line for each of them.

A file that is right has a green check mark, one that the tool has nothing to do with says so, and
a folder without a song of the library is named. A larger folder and the whole library list as
before.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLineEdit
from tests.ui import test_v0910p_repair_files as repairs
from tests.ui import test_v099a_release_ids as ids
from tests.ui import test_v099b_earlier_writes as writes
from tests.ui import test_v099b_other_format as formats
from tests.ui import test_v099h_media_servers as servers
from tests.ui.tool_pages import apply, audit, folder_holds, idle, open_page, row_of
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_v0762_plex_artist_repair import _library, write_mp3
from tests.unit.automation.test_v08xd_audio_repairs import _service

from beatneat.application.folder_tracks import tracks_in_folder
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.ui.content_mismatch_tool import ContentMismatchTool
from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool
from beatneat.ui.missing_albums_tool import names_of
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_changes import CHANGE_ROLE, CellNote
from beatneat.ui.tool_run import ToolRunPage

ALBUM = "M:/Music/Paper Moons"
UNWRITTEN = f"{ALBUM}/02 Never Written.mp3"
RIGHT = "Everything is right"


def look_in(qtbot: Any, service: Any, tool: Any, folder: str = ALBUM) -> ToolRunPage:
    page, _specs = open_page(qtbot, service, tool)
    page.set_filter_values({"folder": folder})
    box = page.findChild(QLineEdit, "toolRunFilter_folder")
    before = page._check_number
    box.returnPressed.emit()
    idle(qtbot, page, lambda: page._check_number > before)
    return page


def heading(page: ToolRunPage) -> str:
    assert page._view is not None
    return str(page._view.shell.summary.headline_label.text())


def chips_shown(page: ToolRunPage) -> list[str]:
    assert page._view is not None
    buttons = page._view.chips["show"].buttons.values()
    return [" ".join(button.text().split()) for button in buttons if not button.isHidden()]


def last_cells(page: ToolRunPage) -> dict[str, str]:
    return {row.cells[0]: row.cells[-1] for row in page.rows}


def test_release_ids_lists_every_file_of_a_folder(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder_holds(monkeypatch, ids._KEPT["path"], ids._FINE["path"], UNWRITTEN)
    page = look_in(qtbot, ids._Service([ids._KEPT, ids._FINE]), ReleaseIdsTool())
    assert last_cells(page) == {
        "03 Lantern Song.mp3": page.rows[0].cells[-1],
        "01 Cinder.mp3": RIGHT,
        "02 Never Written.mp3": "Not written by BeatNeat",
    }
    assert heading(page) == ("3 files checked: 1 to repair, 1 is right, 1 not written by BeatNeat.")
    assert chips_shown(page) == ["All 3", "To repair 1", "Already right 1"]
    assert page.table.item(1, 3).data(CHANGE_ROLE) == CellNote("right", RIGHT)
    assert page.adapter.why(page.rows[2]).text.startswith("BeatNeat never wrote this file")
    assert [row.key for row in page.checked_rows()] == [ids._KEPT["path"]]
    apply(qtbot, page, [ids._KEPT["path"]])
    assert "01 Cinder.mp3" in last_cells(page)


def test_a_folder_where_all_is_right_says_so(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    folder_holds(monkeypatch, ids._FINE["path"])
    page = look_in(qtbot, ids._Service([ids._FINE]), ReleaseIdsTool())
    assert heading(page) == "01 Cinder.mp3: everything is right."
    assert not page.apply_button.isEnabled()


CHECKS = [
    lambda: (ids._Service([]), ReleaseIdsTool()),
    lambda: (writes._Service([]), CreditsTool()),
    lambda: (writes._Service([]), CommentFramesTool()),
    lambda: (formats._Service([]), ContentMismatchTool()),
]


@pytest.mark.parametrize("make", CHECKS)
def test_a_folder_that_is_not_there_is_named(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, make: Any
) -> None:
    folder_holds(monkeypatch)
    nope = str(tmp_path / "nope")
    page = look_in(qtbot, *make(), folder=nope)
    assert heading(page) == f"{nope} isn't there."
    [row] = page.rows
    assert row.answer == "absent" and row.cells[-1] == "No such folder"
    assert "whether its drive is connected" in page.adapter.why(row).text


@pytest.mark.parametrize("make", CHECKS)
def test_a_folder_without_a_song_says_so(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, make: Any
) -> None:
    folder_holds(monkeypatch)
    page = look_in(qtbot, *make(), folder=str(tmp_path))
    assert heading(page) == f"Your library has no song in \u201c{tmp_path}\u201d."
    assert page.rows[0].cells[-1] == "No song of your library"


@pytest.fixture
def songs(tmp_path: Path) -> dict[str, Path]:
    return repairs._songs(tmp_path)


@pytest.fixture
def opened(tmp_path: Path, songs: dict[str, Path]) -> Iterator[Any]:
    service = _service(tmp_path)
    yield service
    service.close()


needs_ffmpeg = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")


@needs_ffmpeg
def test_repair_files_lists_every_selected_file(
    qtbot: Any, songs: dict[str, Path], opened: Any
) -> None:
    page, _specs = repairs._page(
        qtbot, opened, repairs._tool(opened, songs["fine"], songs["padding"]), repairs.SELECTED
    )
    audit(qtbot, page, 2)
    assert {row.key: row.answer for row in page.rows} == {
        str(songs["fine"]): "right",
        str(songs["padding"]): "",
    }
    assert heading(page) == "2 files checked: 1 to repair, 1 is right."
    assert chips_shown(page)[0] == "All 2"
    fine = row_of(page, str(songs["fine"]))
    mark = page.table.item(fine, page.table.columnCount() - 1).data(CHANGE_ROLE)
    assert isinstance(mark, CellNote) and mark.kind == "right"
    assert [row.key for row in page.checked_rows()] == [str(songs["padding"])]


@needs_ffmpeg
def test_repair_files_answers_for_a_folder(
    qtbot: Any, tmp_path: Path, songs: dict[str, Path], opened: Any
) -> None:
    page, _specs = repairs._page(qtbot, opened, repairs._tool(opened), repairs.PLACE)
    page.set_filter_values({"folder": str(tmp_path / "Music")})
    audit(qtbot, page, len(songs))
    assert chips_shown(page)[0] == f"All {len(songs)}"

    page.set_filter_values({"folder": str(tmp_path / "nope")})
    audit(qtbot, page, 1)
    assert heading(page) == f"{tmp_path / 'nope'} isn't there."
    assert page.rows[0].answer == "absent"


def test_media_servers_say_that_a_folder_is_not_there(qtbot: Any, tmp_path: Path) -> None:
    def elsewhere(arguments: dict[str, Any]) -> dict[str, Any]:
        found = servers._refresh_preview(arguments)
        return {**found, "items": [], "in_other_folders": len(servers.RECEIPTS)}

    service = servers._Service(**{"media_servers.refresh.preview": elsewhere})
    page, _specs = servers._open(qtbot, service, servers.REFRESH)
    servers._choose(page, scope="folder", scope_value=str(tmp_path / "nope"))
    audit(qtbot, page, 0)
    assert page.headline_label.text() == f"{tmp_path / 'nope'} isn't there."
    servers._choose(page, scope="folder", scope_value=str(tmp_path))
    audit(qtbot, page, 0)
    assert page.headline_label.text() == "No recent write changed a file in this folder"


def test_media_servers_list_every_write_of_a_folder(qtbot: Any, tmp_path: Path) -> None:
    page, _specs = servers._open(qtbot, servers._Service(), servers.REFRESH)
    servers._choose(page, scope="folder", scope_value=str(tmp_path))
    audit(qtbot, page, 2)
    assert chips_shown(page)[0] == "All 2" and len(page.rows) == 2


def test_a_folder_that_beatneat_never_wrote_says_so(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder_holds(monkeypatch, UNWRITTEN)
    page = look_in(qtbot, ids._Service([]), ReleaseIdsTool())
    assert heading(page) == "BeatNeat wrote no file here"
    assert last_cells(page) == {"02 Never Written.mp3": "Not written by BeatNeat"}


def test_copied_comments_calls_a_file_without_one_right(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fine = "M:/Music/Glass Orchard/12 Vale.mp3"
    folder_holds(monkeypatch, writes._COPIED["path"], fine)
    page = look_in(qtbot, writes._Service([writes._COPIED]), CommentFramesTool())
    assert heading(page) == "2 files checked: 1 to repair, 1 is right."
    assert last_cells(page)["12 Vale.mp3"] == RIGHT


def test_a_file_with_the_right_name_is_listed_in_its_folder(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    fine = "M:/Music/Tide Pool/99 Right Name.mp3"
    folder_holds(monkeypatch, *(item["path"] for item in formats._ITEMS), fine)
    page = look_in(qtbot, formats._Service(formats._ITEMS), ContentMismatchTool())
    [row] = [row for row in page.rows if row.answer]
    assert row.cells == ("99 Right Name.mp3", "", RIGHT)
    assert heading(page).startswith("9 files checked: 2 to rename, ")
    assert heading(page).endswith(", 1 is right.")


def test_a_large_folder_and_the_whole_library_list_as_before(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder_holds(monkeypatch, more=True)
    page = look_in(qtbot, ids._Service([ids._KEPT, ids._FINE]), ReleaseIdsTool())
    assert not page.named and not [row for row in page.rows if row.answer]
    assert "All 3" not in chips_shown(page) and heading(page) == "1 file can be repaired"
    page = look_in(qtbot, ids._Service([ids._KEPT, ids._FINE]), ReleaseIdsTool(), folder="")
    assert not page.named and not [row for row in page.rows if row.answer]


def test_the_songs_of_a_folder_come_from_the_library(tmp_path: Path) -> None:
    service, _plex, root = _library(tmp_path)
    for name in ("One", "Two"):
        for folder in ("New", "Newer"):
            write_mp3(
                root / folder / f"{name}.mp3",
                title=name,
                artist="Juniper Vale",
                album_artist="Juniper Vale",
                album=folder,
            )
    service.scan(roots=[root])
    sessions = service.session_factory
    found = tracks_in_folder(sessions, root / "New", 200)
    assert found is not None and [Path(path).name for path in found] == ["One.mp3", "Two.mp3"]
    assert tracks_in_folder(sessions, root / "New", 1) is None
    assert tracks_in_folder(sessions, root / "Nowhere", 200) == []


def test_a_name_is_looked_for_among_your_own_artists(tmp_path: Path) -> None:
    """What Missing albums says of an artist that MusicBrainz doesn't know."""

    root = tmp_path / "Music"
    for number, artist in enumerate(("Mara Quill", "Juniper Vale")):
        write_mp3(
            root / f"{number}.mp3",
            title="Song",
            artist=artist,
            album_artist=artist,
            album="Paper Moons",
        )
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(root)
        service.scan(roots=[root])
        assert names_of(service, "mara quill") == (True, ())
        assert names_of(service, "Mara Quil") == (False, ("Mara Quill",))
        assert names_of(service, "Orchid Avenue") == (False, ())
    finally:
        service.close()
