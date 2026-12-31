"""0.8.60: the Proposal card's summary names every kind of change Apply writes that the card shows.

The summary under the proposal's title ("Changes title, artist and album.") left
out a proposed cover. It named only tag fields, so it also left out the file name and the folder
a write renames or moves. It now names the changed tags, then the file name, the folder and the
cover, each only when the Apply preview would write it (a cover kept with Keep this cover, or not
embedded because cover embedding is off, is not named). Each case below opens the real Apply
preview and compares its kinds of change with the summary's. Synthetic data only.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2
from tests.ui.test_main_window import _ONE_PIXEL_PNG, _seed_review_candidate

import beatneat.ui.review_apply_controller as review_apply_module
from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_fields_controller import proposal_summary_text
from beatneat.ui.write_confirmation import WriteConfirmationSpec

CURRENT = {"title": "Same title", "artist": "Artist", "album": "Album"}
# The Apply preview's rows and the summary's words for the same kind of change.
PREVIEW_KINDS = {
    "Title": "title",
    "File name": "file name",
    "Location": "folder",
    "Cover": "cover",
}


def test_the_summary_sentence() -> None:
    assert proposal_summary_text(("title",), ("cover",)) == "Changes title and cover."
    assert proposal_summary_text((), ("cover",)) == "Changes cover."
    assert proposal_summary_text(("title", "artist", "album")) == (
        "Changes title, artist and album."
    )
    assert proposal_summary_text(
        ("title", "artist", "album", "date", "genre"), ("file name", "folder", "cover")
    ) == ("Changes title, artist, 3 more fields, file name, folder and cover.")
    assert proposal_summary_text(()) == "No changes selected."


def _window(
    qtbot: Any,
    tmp_path: Path,
    *,
    title: str,
    keep_path: bool,
    embed: bool = True,
) -> tuple[MainWindow, str]:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    song.write_bytes(mpeg_frames(layer=3, frames=80))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[CURRENT["title"]]))
    tags.add(TPE1(encoding=3, text=[CURRENT["artist"]]))
    tags.add(TPE2(encoding=3, text=[CURRENT["artist"]]))
    tags.add(TALB(encoding=3, text=[CURRENT["album"]]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _, candidate_id = _seed_review_candidate(
        session_factory, song, title=title, artist=CURRENT["artist"], album=CURRENT["album"]
    )
    with session_factory() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title=CURRENT["title"],
            artist=CURRENT["artist"],
            album=CURRENT["album"],
            album_artist=CURRENT["artist"],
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
            path_update_mode="keep_current" if keep_path else "standardized",
            naming_template="{artist}/{album}/{title}.mp3",
            backup_directory=str(tmp_path / "backups"),
            embed_artwork=embed,
            apply_changes_immediately=False,
        ),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    # 0.9.10: a proposal that matches the song has nothing to decide; All shows it.
    window.review_queue_controller.set_review_state_filter("all")
    qtbot.waitUntil(lambda: window.review_page.review_model.rowCount() == 1)
    window.review_page.review_table.selectRow(0)
    return window, candidate_id


def _choose_cover(window: MainWindow, candidate_id: str) -> None:
    image = CoverArtImage(
        image_id=85,
        image_url="https://coverartarchive.org/release/test/front",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    artwork = ArtworkCandidate(image=image, thumbnail=None)
    window._artwork_discovery = ArtworkDiscovery(
        release=None, candidates=(artwork,), context_id=candidate_id
    )
    selection = window.review_selection
    selection.artwork_candidate = artwork
    selection.artwork_payload = ArtworkImageBytes(
        image.image_url, "image/png", _ONE_PIXEL_PNG, 1, 1, final_url=image.image_url
    )
    selection.artwork_provenance = ArtworkProvenance(
        provider_key=image.provider_key,
        provider_name=image.provider_name,
        candidate_id=str(image.image_id),
        context_id=candidate_id,
        expected_url=image.image_url,
        final_url=image.image_url,
        payload_sha256=hashlib.sha256(_ONE_PIXEL_PNG).hexdigest(),
    )
    window.artwork_lookup_controller.render_proposed_cover_art(
        artwork, approved=False, payload=selection.artwork_payload
    )
    # As the cover search does when it ends: the decisions follow the chosen cover.
    window.review_selection_controller.update_review_decision_actions()


def _summary_kinds(window: MainWindow) -> set[str]:
    text = window.review_page.review_proposal_summary.text()
    assert text.startswith("Changes ") and text.endswith("."), text
    return set(text.removeprefix("Changes ").removesuffix(".").replace(" and ", ", ").split(", "))


def _preview_kinds(qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    shown: list[WriteConfirmationSpec] = []

    def capture(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
        shown.append(spec)
        return False  # Cancel: nothing is written.

    monkeypatch.setattr(review_apply_module, "confirm_write", capture)
    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(lambda: bool(shown), timeout=15_000)
    (spec,) = shown
    return {PREVIEW_KINDS[row.field] for row in spec.rows}


@pytest.mark.parametrize(
    ("case", "title", "keep_path", "expected"),
    [
        ("cover only", CURRENT["title"], True, {"cover"}),
        ("cover and tags", "New title", True, {"title", "cover"}),
        ("cover, tags and path", "New title", False, {"title", "file name", "folder", "cover"}),
    ],
)
def test_the_summary_names_what_the_apply_preview_writes(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    title: str,
    keep_path: bool,
    expected: set[str],
) -> None:
    window, candidate_id = _window(qtbot, tmp_path, title=title, keep_path=keep_path)
    _choose_cover(window, candidate_id)
    assert _summary_kinds(window) == expected, case
    preview = _preview_kinds(qtbot, window, monkeypatch)
    # The preview shows one Location row for a move that also renames.
    assert preview == expected - ({"file name"} if "folder" in preview else set()), case


def test_a_kept_or_not_embedded_cover_is_not_named(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, candidate_id = _window(qtbot, tmp_path, title="New title", keep_path=True)
    _choose_cover(window, candidate_id)
    window.review_page.keep_current_artwork_checkbox.setChecked(True)
    assert _summary_kinds(window) == {"title"}
    assert _preview_kinds(qtbot, window, monkeypatch) == {"title"}

    off, off_id = _window(qtbot, tmp_path / "off", title="New title", keep_path=True, embed=False)
    _choose_cover(off, off_id)
    assert _summary_kinds(off) == {"title"}
