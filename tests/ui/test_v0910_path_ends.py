"""0.9.10: rows show where two paths differ (the file and its folder), the whole path on hover."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from beatneat.ui.path_words import path_end, path_ends
from beatneat.ui.research_page import ResearchResultsModel, ResearchState, ResearchTrack
from beatneat.ui.tool_inspector import WhyInspector
from beatneat.ui.tool_model import Why

MUSIC = "C:\\Users\\Mara\\Music\\Rock"


def test_the_end_of_a_path_is_the_file_and_its_folder() -> None:
    assert path_end(f"{MUSIC}\\Paper Moons\\01 Shoreline.mp3") == "Paper Moons\\01 Shoreline.mp3"
    assert (
        path_end("smb://nas/Music/Paper Moons/01 Shoreline.mp3") == "Paper Moons/01 Shoreline.mp3"
    )
    assert path_end(Path(MUSIC) / "Paper Moons") == str(Path("Rock") / "Paper Moons")
    assert path_end("/music/Paper Moons/") == "music/Paper Moons"
    assert path_end("01 Shoreline.mp3") == "01 Shoreline.mp3"
    assert path_end("C:\\") == "C:"
    assert path_end("") == ""


def test_two_places_are_told_apart() -> None:
    old, new = f"{MUSIC}\\Old\\Paper Moons\\01.mp3", f"{MUSIC}\\New\\Paper Moons\\01.mp3"
    assert path_ends(old, new) == ("Old\\Paper Moons\\01.mp3", "New\\Paper Moons\\01.mp3")
    assert path_ends(f"{MUSIC}\\A\\01.mp3", f"{MUSIC}\\B\\01.mp3") == ("A\\01.mp3", "B\\01.mp3")
    assert path_ends(old, old) == ("Paper Moons\\01.mp3",) * 2
    assert path_ends(old, "") == ("Paper Moons\\01.mp3", "")


def test_the_detail_pane_keeps_the_file_name_readable(qtbot: Any) -> None:
    pane = WhyInspector()
    qtbot.addWidget(pane)
    pane.resize(320, 400)
    pane.show()
    path = f"{MUSIC}\\Paper Moons\\01 Shoreline.mp3"
    pane.show_why(Why(title="01 Shoreline.mp3", path=path))
    assert pane.path.full_text() == "Paper Moons\\01 Shoreline.mp3"
    assert pane.path.toolTip() == pane.path.accessibleName() == path


def test_researched_songs_show_their_folder_not_the_music_folder(qtbot: Any) -> None:
    owner = QWidget()
    qtbot.addWidget(owner)
    model = ResearchResultsModel(owner)
    song = Path(MUSIC) / "Mara Quill" / "Paper Moons" / "01 Shoreline.mp3"
    model.show_tracks([ResearchTrack(song, ResearchState.RIGHT)])
    assert model.text_for_paint(0, 1) == str(Path("Mara Quill") / "Paper Moons")
    assert model.data(model.index(0, 1), Qt.ItemDataRole.ToolTipRole) == str(song)
