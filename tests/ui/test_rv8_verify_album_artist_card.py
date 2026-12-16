"""Seventh verification (0.8.65, Review comparisons): once a Keep box is ticked, the Review
card shows the Album artist that Apply will write, before the approval is recorded. Approve and
apply in one click gives no later look. Invented names; a temporary library."""

from __future__ import annotations

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2
from PySide6.QtWidgets import QCheckBox, QLabel, QTableView
from tests.ui.test_main_window import _approve_current_review_for_apply, _seed_review_candidate

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.main_window import MainWindow


@pytest.mark.parametrize(
    ("kept", "file_album_artist"),
    [
        ("Album", "Old album artist"),
        ("Album", "Various Artists"),
        ("Artist", "Old album artist"),
    ],
    ids=["album-kept", "compilation-album-kept", "artist-kept"],
)
def test_the_card_shows_the_album_artist_that_will_be_written_once_keep_is_ticked(
    qtbot: object, tmp_path: Path, kept: str, file_album_artist: str
) -> None:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.add(TPE2(encoding=3, text=[file_album_artist]))
    tags.add(TALB(encoding=3, text=["Old album"]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(
        session_factory,
        song,
        title="Reviewed title",
        artist="Reviewed artist",
        album="Reviewed album",
    )
    with session_factory() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Old title",
            artist="Old artist",
            album="Old album",
            album_artist=file_album_artist,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            naming_template="{artist}/{album}/{title}.mp3",
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    box = window.findChild(QCheckBox, f"lock{kept}FieldCheckBox")
    assert box is not None and box.isEnabled()
    box.click()
    qtbot.wait(500)  # type: ignore[attr-defined]
    shown_when_ticked = window.findChild(QLabel, "proposedAlbumArtistValue").text()

    _approve_current_review_for_apply(window)
    manifest, _target = window.review_apply_controller._selected_file_manifest()
    written = manifest.managed_values.album_artist
    window.close()

    assert shown_when_ticked == written, (
        f"With {kept} kept the card showed Album artist {shown_when_ticked!r}; "
        f"Apply writes {written!r}."
    )
