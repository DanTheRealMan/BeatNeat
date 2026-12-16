"""0.8.65: keeping current genres one by one in Review.

"If I select 'Keep' for Genre, then all current Genres stay, and I can't select individual genres
from current ones. If I unselect 'Keep' then I can choose individual genres which do not exist in
the proposed genres as additional genres. If a genre already exists in proposed, I should not be
able to additionally add it redundantly." The proposed genres come first, then the kept ones, and
a junk genre is never offered. Invented names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mutagen.id3 import ID3, TALB, TCON, TIT2, TPE1
from PySide6.QtWidgets import QLabel, QListWidget, QPushButton, QTableView
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.library import ScanRoot
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_genre_chips import ReviewGenreChips

# The file's genres: one the proposal lacks, one it has (in another spelling) and a junk one.
_CURRENT = ("Sea Shanty", "dream pop", "Other", "Lullaby")
_PROPOSED = "Dream Pop;Chamber Folk"


def _chip(chips: ReviewGenreChips, name: str) -> QLabel | QPushButton:
    return chips._chips[name]


def test_only_offered_current_genres_are_toggles_and_none_is_kept_at_first(qtbot: Any) -> None:
    chips = ReviewGenreChips()
    qtbot.addWidget(chips)

    chips.set_genres(
        _CURRENT,
        offered=frozenset({"Sea Shanty", "Lullaby"}),
        reasons={"dream pop": "already among the proposed genres"},
    )

    assert isinstance(_chip(chips, "Sea Shanty"), QPushButton)
    assert isinstance(_chip(chips, "Lullaby"), QPushButton)
    # Already proposed, or junk: a plain chip that cannot be chosen.
    assert isinstance(_chip(chips, "dream pop"), QLabel)
    assert isinstance(_chip(chips, "Other"), QLabel)
    assert "already among the proposed genres" in _chip(chips, "dream pop").toolTip()
    assert chips.kept_genres() == ()

    with qtbot.waitSignal(chips.changed):
        _chip(chips, "Lullaby").click()
    assert chips.kept_genres() == ("Lullaby",)
    assert chips.last_toggled == "Lullaby"
    assert _chip(chips, "Lullaby").accessibleName() == "Stop keeping Lullaby"
    _chip(chips, "Sea Shanty").click()
    assert chips.kept_genres() == ("Sea Shanty", "Lullaby")  # the file's order
    _chip(chips, "Lullaby").click()
    assert chips.kept_genres() == ("Sea Shanty",)


def test_with_nothing_offered_every_current_genre_is_a_plain_chip(qtbot: Any) -> None:
    # The Genre row's Keep is ticked: all stay, and none can be chosen one by one.
    chips = ReviewGenreChips()
    qtbot.addWidget(chips)
    chips.set_genres(_CURRENT, offered=frozenset({"Sea Shanty"}))
    _chip(chips, "Sea Shanty").click()

    chips.set_genres(_CURRENT)

    assert all(isinstance(_chip(chips, name), QLabel) for name in _CURRENT)
    assert chips.kept_genres() == ()
    # Unticking Keep brings the earlier choice back.
    chips.set_genres(_CURRENT, offered=frozenset({"Sea Shanty"}))
    assert chips.kept_genres() == ("Sea Shanty",)


def test_a_restored_choice_is_applied_when_the_row_is_filled(qtbot: Any) -> None:
    chips = ReviewGenreChips()
    qtbot.addWidget(chips)

    chips.set_kept(frozenset({"Lullaby"}))  # an approval's choice, restored before the fill
    chips.set_genres(_CURRENT, offered=frozenset({"Sea Shanty", "Lullaby"}))

    assert chips.kept_genres() == ("Lullaby",)
    assert _chip(chips, "Lullaby").isChecked() and not _chip(chips, "Sea Shanty").isChecked()
    chips.set_genres(())  # no track shown
    chips.set_genres(_CURRENT, offered=frozenset({"Sea Shanty", "Lullaby"}))
    assert chips.kept_genres() == ()  # nothing carries over to the next track


def _library(tmp_path: Path) -> tuple[Any, Path]:
    library = tmp_path / "library"
    library.mkdir()
    song = library / "The Tide Callers - Grey Morning.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Grey Morning"]))
    tags.add(TPE1(encoding=3, text=["The Tide Callers"]))
    tags.add(TALB(encoding=3, text=["Low Water"]))
    tags.add(TCON(encoding=3, text=list(_CURRENT)))
    tags.save(song, v2_version=4)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    record_id, _candidate = _seed_review_candidate(
        session_factory,
        song,
        title="Grey Morning",
        artist="The Tide Callers",
        album="Low Water",
        current_album="Low Water",
        genre=_PROPOSED,
    )
    with session_factory.begin() as session:
        inventory = session.get(InventoryRecordModel, record_id)
        assert inventory is not None
        inventory.title = "Grey Morning"
        inventory.artist = "The Tide Callers"
        inventory.genre = ";".join(_CURRENT)
    return session_factory, song


def _window(qtbot: Any, session_factory: Any, tmp_path: Path, **settings: Any) -> MainWindow:
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            backup_directory=str(tmp_path / "backups"),
            **settings,
        ),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    return window


def _approved_genre(window: MainWindow) -> str | None:
    queue = window.review_queue_controller
    item = queue.review_item_at_row(0)
    candidate = next(
        value
        for value in window.review_selection.candidates
        if value.id == window.review_selection.candidate_id
    )
    return window.review_fields_controller.effective_supplemental_values(item, candidate)[0]


def test_review_offers_only_the_current_genres_that_are_not_proposed_and_not_junk(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _song = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    chips = window.review_page.current_genre_chips

    assert window.review_page.proposed_genre_chips.selected_genres() == (
        "Dream Pop",
        "Chamber Folk",
    )
    assert isinstance(_chip(chips, "Sea Shanty"), QPushButton)
    assert isinstance(_chip(chips, "Lullaby"), QPushButton)
    # "dream pop" is proposed already (as "Dream Pop"): it cannot be added a second time.
    assert isinstance(_chip(chips, "dream pop"), QLabel)
    assert "already among the proposed genres" in _chip(chips, "dream pop").toolTip()
    # A junk genre is never offered.
    assert isinstance(_chip(chips, "Other"), QLabel)
    assert "junk genres" in _chip(chips, "Other").toolTip()
    # Nothing is kept until it is chosen: the proposal as it stands.
    assert _approved_genre(window) == "Dream Pop;Chamber Folk"


def test_a_kept_current_genre_follows_the_proposed_ones_in_the_approval(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, song = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    chips = window.review_page.current_genre_chips

    _chip(chips, "Lullaby").click()
    _chip(chips, "Sea Shanty").click()

    # The proposed genres first, then the kept ones (in the file's order).
    assert _approved_genre(window) == "Dream Pop;Chamber Folk;Sea Shanty;Lullaby"

    window.findChild(QPushButton, "approveProposalButton").click()

    with session_factory() as session:
        approval = IdentificationReviewRepository(session).get_latest_decision(song)
    assert approval is not None
    assert approval.proposed_genre == "Dream Pop;Chamber Folk;Sea Shanty;Lullaby"


def test_the_kept_genres_are_restored_when_the_approved_row_is_selected_again(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _song = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    _chip(window.review_page.current_genre_chips, "Lullaby").click()
    window.findChild(QPushButton, "approveProposalButton").click()

    restarted = _window(qtbot, session_factory, tmp_path)

    chips = restarted.review_page.current_genre_chips
    assert chips.kept_genres() == ("Lullaby",)
    assert _chip(chips, "Lullaby").isChecked()
    assert not _chip(chips, "Sea Shanty").isChecked()
    assert restarted.review_page.proposed_genre_chips.selected_genres() == (
        "Dream Pop",
        "Chamber Folk",
    )
    assert _approved_genre(restarted) == "Dream Pop;Chamber Folk;Lullaby"


def test_the_whole_field_keep_keeps_every_current_genre_and_locks_the_single_choices(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _song = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path)
    page = window.review_page
    _chip(page.current_genre_chips, "Lullaby").click()

    page.lock_genre_field_checkbox.setChecked(True)

    assert all(isinstance(_chip(page.current_genre_chips, name), QLabel) for name in _CURRENT)
    assert page.current_genre_chips.kept_genres() == ()
    assert _approved_genre(window) == ";".join(_CURRENT)  # all current genres stay

    page.lock_genre_field_checkbox.setChecked(False)

    assert isinstance(_chip(page.current_genre_chips, "Lullaby"), QPushButton)
    assert _approved_genre(window) == "Dream Pop;Chamber Folk;Lullaby"


def test_with_one_genre_per_track_a_kept_current_genre_replaces_the_proposal(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _song = _library(tmp_path)
    window = _window(qtbot, session_factory, tmp_path, genre_values="single")
    page = window.review_page

    _chip(page.current_genre_chips, "Sea Shanty").click()

    assert page.proposed_genre_chips.selected_genres() == ()
    assert _approved_genre(window) == "Sea Shanty"

    _chip(page.current_genre_chips, "Lullaby").click()  # the one kept last wins

    assert page.current_genre_chips.kept_genres() == ("Lullaby",)
    assert _approved_genre(window) == "Lullaby"

    page.proposed_genre_chips._chips["Chamber Folk"].click()  # back to a proposed genre

    assert page.current_genre_chips.kept_genres() == ()
    assert _approved_genre(window) == "Chamber Folk"
