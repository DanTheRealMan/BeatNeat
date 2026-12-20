"""Rename in the Library gives a whole album its year, and says why a part of one keeps its folder
(0.9.2). Every title, artist and folder here is invented."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2, TRCK
from PySide6.QtCore import QItemSelectionModel
from PySide6.QtWidgets import QMessageBox, QTableView

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.main_window import MainWindow

PATTERN = "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3"
KEPT = (
    '"Coastlines" keeps its folder: 1 of its 2 songs are selected. Select all of them to give '
    "the folder its new name."
)


@pytest.fixture
def window(
    request: pytest.FixtureRequest, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> MainWindow:
    """Two songs of one album, in its own folder or in the one the test names."""

    library = tmp_path / "library"
    folder = library / getattr(request, "param", "The Alders/Coastlines")
    folder.mkdir(parents=True)
    factory = create_session_factory(create_database(tmp_path / "names.sqlite3"))
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        inventory = InventoryRepository(session)
        for number, name in ((1, "01 - Low Tide.mp3"), (2, "old.mp3")):
            title = "Low Tide" if number == 1 else "High Tide"
            path = folder / name
            tags = ID3()
            for frame, value in (
                (TIT2, title),
                (TPE1, "The Alders"),
                (TPE2, "The Alders"),
                (TALB, "Coastlines"),
                (TRCK, str(number)),
                (TDRC, "1969"),
            ):
                tags.add(frame(encoding=3, text=[value]))
            tags.save(path, v2_version=3)
            stat = path.stat()
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=stat.st_size,
                modified_time_ns=stat.st_mtime_ns,
                status="ok",
            )
            inventory.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=title,
                artist="The Alders",
                album="Coastlines",
                album_artist="The Alders",
                track_number=number,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=1969,
                date="1969",
                genre=None,
                artwork_count=0,
                duration_seconds=None,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args: pytest.fail("Nothing has to be confirmed here.")
    )
    found = MainWindow(
        factory,
        user_settings=UserSettings(
            path_update_mode="standardized",
            naming_template=PATTERN,
            backup_directory=str(tmp_path / "backups"),
            apply_changes_immediately=True,
        ),
    )
    qtbot.addWidget(found)
    return found


def _rename(window: MainWindow, qtbot: Any, names: set[str]) -> tuple[str, str]:
    """Rename the Library rows of ``names``; the status and its detail."""

    table = window.findChild(QTableView, "inventoryTable")
    model, selection = table.model(), table.selectionModel()
    selection.clear()
    for row in range(model.rowCount()):
        shown = [str(model.index(row, column).data()) for column in range(model.columnCount())]
        if any(name in value for name in names for value in shown):
            selection.select(
                model.index(row, 0),
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
    assert len(window.library_actions_controller.selected_inventory_paths()) == len(names)
    window.filename_rename_controller.rename_library_selection()
    label = window.status_label

    def ended() -> bool:
        idle = (
            window._filename_preflight_thread is None and window._filename_mutation_thread is None
        )
        return idle and ("completed" in label.text() or "No filename updates" in label.text())

    qtbot.waitUntil(ended, timeout=60_000)
    return label.text(), label.toolTip()


def _songs(tmp_path: Path) -> list[str]:
    library = tmp_path / "library"
    return sorted(path.relative_to(library).as_posix() for path in library.rglob("*.mp3"))


def test_one_song_of_an_album_keeps_the_folder_and_the_reason_is_shown(
    window: MainWindow, qtbot: Any, tmp_path: Path
) -> None:
    _status, detail = _rename(window, qtbot, {"01 - Low Tide.mp3"})
    assert detail == KEPT
    assert _songs(tmp_path) == [
        "The Alders/Coastlines/01 - Low Tide.mp3",
        "The Alders/Coastlines/old.mp3",
    ]


def test_a_renamed_song_stays_with_its_album_and_the_reason_is_shown(
    window: MainWindow, qtbot: Any, tmp_path: Path
) -> None:
    _status, detail = _rename(window, qtbot, {"old.mp3"})
    assert KEPT in detail
    assert _songs(tmp_path) == [
        "The Alders/Coastlines/01 - Low Tide.mp3",
        "The Alders/Coastlines/02 - High Tide.mp3",
    ]


def test_the_whole_album_gets_its_year(window: MainWindow, qtbot: Any, tmp_path: Path) -> None:
    _status, detail = _rename(window, qtbot, {"01 - Low Tide.mp3", "old.mp3"})
    assert "keeps its folder" not in detail
    assert _songs(tmp_path) == [
        "The Alders/Coastlines (1969)/01 - Low Tide.mp3",
        "The Alders/Coastlines (1969)/02 - High Tide.mp3",
    ]
