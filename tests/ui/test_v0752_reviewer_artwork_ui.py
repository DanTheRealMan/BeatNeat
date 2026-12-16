"""0.7.52: the Review artwork panel's "Choose Image File…" and "Use Image URL…" actions.

Where covers are chosen today (the Review artwork gallery), a reviewer can add an image file
(validated like a provider image) or a trusted provider's image URL; it joins the gallery after
the discovered covers, is selected as a manual choice, and Embed writes it through the unchanged
artwork transaction. A file changed after it was chosen is refused at the write.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TIT2
from PIL import Image
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QListWidget,
    QMessageBox,
    QPushButton,
    QTableView,
)
from tests.ui.test_main_window import _approve_current_review_for_apply, _seed_review_candidate

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.config import UserSettings
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_CAA_URL = "https://coverartarchive.org/release/0a1b2c3d-1111-4222-8333-444455556666/12345.jpg"


def _image(fmt: str, color: str, size: tuple[int, int] = (40, 40)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


class _UrlArtworkService:
    """Discovery offers nothing; the reviewer URL is fetched like any provider image."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.fetched: list[str] = []

    def discover(self, *_args: object, **kwargs: object) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))

    def fetch_full_resolution(
        self, discovery: ArtworkDiscovery, candidate: ArtworkCandidate, **_kwargs: object
    ) -> ArtworkImageBytes:
        assert candidate in discovery.candidates
        self.fetched.append(candidate.image.image_url)
        return ArtworkImageBytes(
            url=candidate.image.image_url,
            content_type="image/jpeg",
            data=self.body,
            width=40,
            height=40,
            final_url=candidate.image.image_url,
        )


def _window(
    qtbot: Any, tmp_path: Path, service: _UrlArtworkService | None = None
) -> tuple[MainWindow, Path, Any]:
    song = tmp_path / "music" / "Phish - Character Zero.mp3"
    song.parent.mkdir()
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Character Zero"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        song,
        title="Character Zero",
        artist="Phish",
        album="2004-08-15 Coventry, VT",
    )
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            online_lookup_enabled=service is not None,
            embed_artwork=True,
            confirm_artwork_replacement=True,
            backup_directory=str(tmp_path / "backups"),
        ),
        artwork_service_factory=(None if service is None else (lambda _settings: service)),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    _approve_current_review_for_apply(window)
    return window, song, session_factory


def _embed(
    qtbot: Any,
    window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    *,
    done: Any,
) -> None:
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    embed = window.findChild(QPushButton, "embedSelectedArtworkButton")
    assert embed.isEnabled(), embed.toolTip()
    embed.click()
    qtbot.waitUntil(
        lambda: (
            getattr(window, "_artwork_preflight_thread", None) is None
            and window._artwork_mutation_thread is None
            and window._cover_art_thread is None
            and done()
        ),
        timeout=15_000,
    )


def _cover(song: Path) -> bytes | None:
    frames = ID3(song).getall("APIC")
    return frames[0].data if frames else None


def test_a_chosen_image_file_joins_the_gallery_and_is_embedded(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, song, session_factory = _window(qtbot, tmp_path)
    photo = song.parent / "sci2016-07-16.akg481.pic01.jpeg"
    data = _image("JPEG", "navy")
    photo.write_bytes(data)
    choose = window.findChild(QPushButton, "chooseArtworkFileButton")
    assert choose.isEnabled()
    assert window.findChild(QPushButton, "useArtworkUrlButton").accessibleName()
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(photo), "Images")
    )

    choose.click()

    gallery = window.findChild(QListWidget, "artworkThumbnailList")
    assert gallery.count() == 1 and gallery.currentRow() == 0
    selected = window.review_selection.artwork_candidate
    assert selected is not None and selected.image.provider_key == "reviewer_file"
    assert window.review_selection.artwork_payload is not None
    assert window.review_selection.artwork_payload.data == data
    assert "SHA-256" in window.review_page.cover_art_metadata_status.text()

    _embed(qtbot, window, monkeypatch, done=lambda: _cover(song) == data)
    committed = next(
        event
        for event in ArtworkTransactionEventStore(session_factory).list_recent(limit=10)
        if event.transaction_kind == "artwork_apply" and event.event_type == "COMMITTED"
    )
    provenance = committed.payload["artwork_provenance"]
    assert provenance["provider_key"] == "reviewer_file"
    assert provenance["expected_url"] == photo.as_uri()
    assert provenance["payload_sha256"] == hashlib.sha256(data).hexdigest()


def test_an_image_file_changed_after_it_was_chosen_is_refused(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, song, _session_factory = _window(qtbot, tmp_path)
    original = song.read_bytes()
    photo = song.parent / "pic01.png"
    photo.write_bytes(_image("PNG", "navy"))
    assert window.artwork_lookup_controller._add_reviewer_artwork_file(photo)
    photo.write_bytes(_image("PNG", "maroon"))

    _embed(
        qtbot,
        window,
        monkeypatch,
        done=lambda: (
            "changed since it was reviewed"
            in window.review_page.cover_art_metadata_status.text()
            + window.review_page.cover_art_metadata_status.toolTip()
        ),
    )

    assert song.read_bytes() == original
    assert "changed since it was reviewed" in (
        window.review_page.cover_art_metadata_status.text()
        + window.review_page.cover_art_metadata_status.toolTip()
    )


def test_unusable_files_and_untrusted_urls_are_refused_without_a_candidate(
    qtbot: Any, tmp_path: Path
) -> None:
    window, song, _session_factory = _window(qtbot, tmp_path)
    notes = song.parent / "notes.jpg"
    notes.write_bytes(b"setlist and lineage, not an image")

    assert not window.artwork_lookup_controller._add_reviewer_artwork_file(notes)
    assert "not a JPEG or PNG" in window.review_page.cover_art_metadata_status.toolTip()
    # Image URLs are downloads: refused while online lookups are off.
    assert not window.artwork_lookup_controller._add_reviewer_artwork_url(_CAA_URL)
    assert "online lookups" in window.review_page.cover_art_metadata_status.toolTip()
    assert window.findChild(QListWidget, "artworkThumbnailList").count() == 0
    assert window.review_selection.artwork_candidate is None


def test_a_trusted_image_url_is_fetched_by_the_provider_service_and_embedded(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _image("JPEG", "teal")
    service = _UrlArtworkService(body)
    window, song, _session_factory = _window(qtbot, tmp_path, service)
    qtbot.waitUntil(lambda: window._cover_art_thread is None, timeout=5000)
    assert not window.artwork_lookup_controller._add_reviewer_artwork_url(
        "https://example.com/cover.jpg"
    )
    assert "trusted artwork host" in window.review_page.cover_art_metadata_status.toolTip()
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: (_CAA_URL, True))

    window.findChild(QPushButton, "useArtworkUrlButton").click()

    selected = window.review_selection.artwork_candidate
    assert selected is not None and selected.image.image_url == _CAA_URL
    assert selected.image.provider_key == "coverartarchive"
    assert window.review_selection.artwork_payload is None
    _embed(qtbot, window, monkeypatch, done=lambda: _cover(song) == body)
    assert service.fetched == [_CAA_URL]


def test_reviewer_covers_stay_after_a_new_discovery_and_go_with_the_selection(
    qtbot: Any, tmp_path: Path
) -> None:
    window, song, _session_factory = _window(qtbot, tmp_path)
    photo = song.parent / "cover.png"
    photo.write_bytes(_image("PNG", "olive"))
    assert window.artwork_lookup_controller._add_reviewer_artwork_file(photo)
    reviewer = window.review_selection.artwork_candidate
    assert reviewer is not None

    merged = window.artwork_lookup_controller._with_reviewer_artwork(
        ArtworkDiscovery(
            release=None, candidates=(), context_id=window.review_selection.candidate_id
        )
    )
    assert merged.candidates == (reviewer,)

    window.artwork_lookup_controller.invalidate_artwork_selection()
    assert window.artwork_lookup_controller._reviewer_artwork_candidates == ()


def test_approve_and_apply_keeps_the_reviewer_file_as_the_approved_cover(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = tmp_path / "Comedy - Track.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(session_factory, song, title="Track", album="Comedy")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    photo = tmp_path / "comedy.png"
    data = _image("PNG", "purple")
    photo.write_bytes(data)
    assert window.artwork_lookup_controller._add_reviewer_artwork_file(photo)
    chosen = window.review_selection.artwork_candidate
    started: list[bool] = []
    monkeypatch.setattr(
        window.review_apply_controller, "apply_review_selection", lambda: started.append(True)
    )
    monkeypatch.setattr(window.inventory_model, "reload", lambda: None)
    monkeypatch.setattr(window.review_queue_controller, "reload_review_queue", lambda: None)
    window.review_selection_controller.on_review_selection_changed()

    window.review_page.approve_and_apply_button.click()
    qtbot.waitUntil(lambda: started == [True], timeout=2_000)

    assert window.review_selection.artwork_candidate == chosen
    assert window.review_selection.artwork_payload is not None
    assert window.review_selection.artwork_payload.data == data
    assert window.review_page.proposed_cover_art_preview.property("approvalState") == "approved"
    assert window.artwork_lookup_controller._reviewer_artwork_candidates == (chosen,)


def test_the_write_time_check_refuses_only_a_changed_reviewer_file(tmp_path: Path) -> None:
    from beatneat.application.artwork_mutation import ArtworkProvenance
    from beatneat.providers.reviewer_artwork import ReviewerArtworkChanged
    from beatneat.ui.review_items import require_reviewer_artwork_file_unchanged

    photo = tmp_path / "pic01.jpeg"
    data = _image("JPEG", "navy")
    photo.write_bytes(data)
    payload = ArtworkImageBytes(
        url=photo.as_uri(),
        content_type="image/jpeg",
        data=data,
        width=40,
        height=40,
        final_url=photo.as_uri(),
    )
    provenance = ArtworkProvenance(
        provider_key="reviewer_file",
        provider_name="Reviewer image file",
        candidate_id="1",
        context_id="candidate",
        expected_url=photo.as_uri(),
        final_url=photo.as_uri(),
        payload_sha256=hashlib.sha256(data).hexdigest(),
    )
    require_reviewer_artwork_file_unchanged(provenance, payload)
    photo.write_bytes(_image("JPEG", "maroon"))
    with pytest.raises(ReviewerArtworkChanged):
        require_reviewer_artwork_file_unchanged(provenance, payload)
    discovered = ArtworkProvenance(
        provider_key="coverartarchive",
        provider_name="Cover Art Archive",
        candidate_id="1",
        context_id="candidate",
        expected_url=_CAA_URL,
        final_url=_CAA_URL,
        payload_sha256=hashlib.sha256(data).hexdigest(),
    )
    require_reviewer_artwork_file_unchanged(discovered, payload)
