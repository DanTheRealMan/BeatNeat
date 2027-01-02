"""0.8.65: the proposed cover's caption states its size in KB, like the current cover's.

Before, the proposed cover's caption gave dimensions only, and for a cover whose full picture
was not downloaded yet they were the preview's. Both captions now use one formatter; a cover
shown from its preview says the size comes with the download. Invented names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1
from PySide6.QtWidgets import QListWidget, QTableView
from tests.ui.test_main_window import _ONE_PIXEL_PNG, _seed_review_candidate

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.library import ScanRoot
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui.artwork_lookup_controller import cover_size_text, proposed_cover_measure_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_IMAGE = CoverArtImage(
    image_id=12,
    image_url="https://coverartarchive.org/release/invented/front",
    thumbnail_urls=(),
    types=("Front",),
    front=True,
    back=False,
    approved=True,
    comment=None,
)
# A decodable picture of a known size: a PNG reader ignores what follows the image.
_FULL = _ONE_PIXEL_PNG + b"\0" * (205_824 - len(_ONE_PIXEL_PNG))


def _bytes(data: bytes, side: int) -> ArtworkImageBytes:
    return ArtworkImageBytes(
        url=_IMAGE.image_url,
        content_type="image/png",
        data=data,
        width=side,
        height=side,
        final_url=_IMAGE.image_url,
    )


def test_the_size_is_whole_kb_of_1024_bytes_and_never_zero() -> None:
    assert cover_size_text(205_824) == "201 KB"
    assert cover_size_text(1_536_000) == "1,500 KB"
    assert cover_size_text(1_535) == "1 KB"
    assert cover_size_text(68) == "1 KB"  # a tiny picture is not "0 KB"


def test_the_proposed_cover_states_its_size_only_from_the_full_picture() -> None:
    full, preview = _bytes(_FULL, 1200), _bytes(_ONE_PIXEL_PNG, 250)

    assert proposed_cover_measure_text(full, preview) == "1200 x 1200 px · 201 KB"
    # The preview is smaller than the cover: its dimensions are named as the preview's.
    assert proposed_cover_measure_text(None, preview) == (
        "250 x 250 px preview · full size after download"
    )
    assert proposed_cover_measure_text(None, None) == "Full size after download"


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    library = tmp_path / "library"
    library.mkdir()
    song = library / "The Glass Orchard - First Frost.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["First Frost"]))
    tags.add(TPE1(encoding=3, text=["The Glass Orchard"]))
    tags.add(TALB(encoding=3, text=["Winter Rows"]))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Cover", data=_FULL))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    _seed_review_candidate(
        session_factory,
        song,
        title="First Frost (Remastered)",
        artist="The Glass Orchard",
        album="Winter Rows",
        current_album="Winter Rows",
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            backup_directory=str(tmp_path / "backups"),
            embed_artwork=True,
        ),
    )
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    return window


def test_both_cover_captions_in_review_give_the_size_in_kb(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    page = window.review_page
    candidate_id = window.review_selection.candidate_id
    assert candidate_id is not None
    # The current cover: the embedded picture's own size.
    assert page.current_cover_art_status.text() == "1 x 1 px\n201 KB · in the file"

    chosen = ArtworkCandidate(image=_IMAGE, thumbnail=_bytes(_ONE_PIXEL_PNG, 250))
    window._artwork_discovery = ArtworkDiscovery(
        release=None, candidates=(chosen,), context_id=candidate_id
    )
    window.review_selection.artwork_candidate = chosen
    lookup = window.artwork_lookup_controller

    lookup.render_proposed_cover_art(chosen, approved=False)  # only its preview is loaded
    assert page.proposed_cover_art_status.text() == (
        "250 x 250 px preview · full size after download · Cover Art Archive · "
        "Selected; approve to include with Apply"
    )

    lookup.render_proposed_cover_art(chosen, approved=False, payload=_bytes(_FULL, 1200))
    assert page.proposed_cover_art_status.text() == (
        "1200 x 1200 px · 201 KB · Cover Art Archive · Selected; approve to include with Apply"
    )

    lookup.render_proposed_cover_art(chosen, approved=True, payload=_bytes(_FULL, 1200))
    assert page.proposed_cover_art_status.text() == (
        "1200 x 1200 px · 201 KB · Cover Art Archive · Approved; included with Apply"
    )
