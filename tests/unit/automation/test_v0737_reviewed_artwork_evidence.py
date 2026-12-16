"""0.7.37: a reviewed Full Auto cover is honoured from the pre-review evidence of its batch.

Example: in one batch, five reviewed Cover Art Archive covers were refused with "The
reviewed artwork is no longer offered for this candidate". Every one of them reached its write
35-58 s after its approval (a fresh discovery; tracks whose pre-review was still remembered
took 1-3 s): the 190-track pre-review had outgrown the remembered-discovery cache (256
discoveries, 48 MB of previews, oldest first), and the fresh discovery under its 55-second
budget did not offer the reviewed image again. Two of the covers (Jethro Tull "Aqualung",
"Cross-Eyed Mary") had been offered only to a same-album track of the batch. Everything here
runs on synthetic UAT fixtures and the real transaction services; no provider is contacted.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TXXX
from PIL import Image

import beatneat.automation.service as automation_module
from beatneat.application import uat_seed
from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkSourceOutcome,
)
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import (
    AutomationService,
    _artwork_offer_snapshot,
    _ArtworkAlbumIdentity,
    _reviewed_artwork_refusal,
)
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

_RELEASE = "87654321-4321-4321-8321-cba987654321"
_REVIEWED_ID = 3754617979


def _png(color: str) -> bytes:
    buffer = BytesIO()
    # 0.7.83: a reviewed cover is at least reviewed_cover_min_pixels (300) a side.
    Image.new("RGB", (320, 320), color).save(buffer, format="PNG")
    return buffer.getvalue()


_COVER = _png("navy")


def _image_url(image_id: int) -> str:
    return f"https://coverartarchive.org/release/{_RELEASE}/{image_id}.jpg"


def _bytes(url: str, data: bytes = _COVER) -> ArtworkImageBytes:
    return ArtworkImageBytes(
        url=url, content_type="image/png", data=data, width=320, height=320, final_url=url
    )


def _offer(image_id: int, provider_key: str = "coverartarchive") -> ArtworkCandidate:
    url = _image_url(image_id)
    return ArtworkCandidate(
        image=CoverArtImage(
            image_id=image_id,
            image_url=url,
            thumbnail_urls=(("500", url.replace(".jpg", "-500.jpg")),),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
            provider_key=provider_key,  # type: ignore[arg-type]
            provider_url=f"https://coverartarchive.org/release/{_RELEASE}",
        ),
        thumbnail=_bytes(url.replace(".jpg", "-500.jpg")),
    )


class _Artwork:
    """Discovery double: the pre-review offers ``pre_review[context]``; a write-time (fresh)
    discovery offers ``write_time[context]`` and is counted."""

    def __init__(
        self,
        pre_review: dict[str, tuple[ArtworkCandidate, ...]],
        write_time: dict[str, tuple[ArtworkCandidate, ...]] | None = None,
    ) -> None:
        self.pre_review = pre_review
        self.write_time = write_time or {}
        self.phase = "pre_review"
        self.fresh_contexts: list[str] = []
        self.fetched: list[str] = []

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        context_id = str(kwargs["context_id"])
        if self.phase == "pre_review":
            offered = self.pre_review.get(context_id, ())
            outcomes: tuple[ArtworkSourceOutcome, ...] = ()
        else:
            self.fresh_contexts.append(context_id)
            offered = self.write_time.get(context_id, ())
            outcomes = (
                ArtworkSourceOutcome(
                    "Artwork search time budget",
                    "failed",
                    "The bounded interactive search ended.",
                ),
            )
        return ArtworkDiscovery(
            release=None, candidates=offered, context_id=context_id, source_outcomes=outcomes
        )

    def fetch_full_resolution(
        self, discovery: ArtworkDiscovery, candidate: ArtworkCandidate
    ) -> ArtworkImageBytes:
        assert candidate in discovery.candidates
        self.fetched.append(candidate.image.image_url)
        return _bytes(candidate.image.image_url)


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _second_track(service: AutomationService, seeded: UatSeedResult, folder: str) -> Path:
    """Another researched track of the seed's album (other bytes, same release group)."""

    track = seeded.media_directory / folder / "Synthetic Source.mp3"
    track.parent.mkdir()
    shutil.copyfile(seeded.source_path, track)
    tags = ID3(track)
    tags.add(TXXX(encoding=3, desc="MP3-CLEANER-UAT-COPY", text=[folder]))
    tags.save(track, v2_version=3)
    service.scan(selected_files=[track])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(track)
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(track)
    return track


def _candidate_id(service: AutomationService, path: Path) -> str:
    with service.session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=8)
    return candidates[0].id


def _run_full_auto(
    service: AutomationService,
    seeded: UatSeedResult,
    paths: list[Path],
    choices: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> list[dict[str, Any]]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    preview = service.preview_full_auto(paths, artwork_choices=choices)
    result = service.execute_full_auto(
        paths, confirmation_id=str(preview["confirmation_id"]), artwork_choices=choices
    )
    return [dict(item) for item in result["items"]]


def _embedded(item: dict[str, Any]) -> bytes | None:
    cover = read_media_embedded_front_cover(Path(item.get("target_path") or item["path"]))
    return None if cover is None else cover.data


def _pin(image_id: int = _REVIEWED_ID) -> dict[str, Any]:
    return {"provider_key": "coverartarchive", "image_id": image_id}


def test_a_pre_review_the_remembered_cache_no_longer_holds_still_honours_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-pre-review-evicted")
    artwork = _Artwork({seeded.candidate_id: (_offer(_REVIEWED_ID),)})
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    # A 190-track pre-review outgrows the remembered discoveries (48 MB of previews): here
    # no preview at all is retained, as for the first tracks of that batch.
    monkeypatch.setattr(automation_module, "_ARTWORK_DISCOVERY_CACHE_MAX_BYTES", 1)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        pre_review = service.discover_artwork_many([(seeded.source_path, seeded.candidate_id)])
        offered = pre_review["items"][0]["discovery"]["candidates"]
        assert [option["image"]["image_id"] for option in offered] == [_REVIEWED_ID]
        remembered = service._remembered_artwork_discovery(seeded.source_path, seeded.candidate_id)
        assert remembered is None
        # At write time the fresh discovery would no longer offer it.
        artwork.phase = "write"
        [item] = _run_full_auto(
            service,
            seeded,
            [seeded.source_path],
            {str(seeded.source_path): _pin()},
            monkeypatch,
        )
    finally:
        service.close()

    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_choice"] == "reviewed"
    assert item["artwork_choice_source"] == "pre_review_discovery"
    assert artwork.fresh_contexts == []  # the pre-review is the evidence; no rediscovery
    assert artwork.fetched == [_image_url(_REVIEWED_ID)]
    assert _embedded(item) is not None


def test_a_pin_offered_to_a_same_album_track_of_the_batch_is_honoured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-album-sibling")
    service = AutomationService.open(seeded.app_paths)
    try:
        sibling = _second_track(service, seeded, "Other Folder")
        sibling_candidate = _candidate_id(service, sibling)
        assert sibling_candidate != seeded.candidate_id
        # Aqualung: the reviewed cover was among the options of a same-album track only.
        artwork = _Artwork(
            {
                seeded.candidate_id: (_offer(11430702643), _offer(_REVIEWED_ID)),
                sibling_candidate: (_offer(11430702643),),
            }
        )
        monkeypatch.setattr(
            automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
        )
        service.approve(seeded.source_path, seeded.candidate_id)
        service.approve(sibling, sibling_candidate)
        service.discover_artwork_many(
            [(seeded.source_path, seeded.candidate_id), (sibling, sibling_candidate)]
        )
        artwork.phase = "write"
        first, second = _run_full_auto(
            service,
            seeded,
            [seeded.source_path, sibling],
            {str(seeded.source_path): _pin(), str(sibling): _pin()},
            monkeypatch,
        )
    finally:
        service.close()

    assert first["artwork_embedded"] is True, first["warnings"]
    assert "artwork_choice_source" not in first  # its own remembered discovery offered it
    assert second["artwork_embedded"] is True, second["warnings"]
    assert second["artwork_choice_source"] == "album_sibling_discovery"
    assert second["artwork_choice_sibling_path"] == str(seeded.source_path)
    assert artwork.fresh_contexts == []
    assert _embedded(second) == _embedded(first)


def test_a_pin_no_discovery_offers_is_refused_with_every_check_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-refusal")
    artwork = _Artwork(
        {seeded.candidate_id: (_offer(11430702643),)},
        write_time={seeded.candidate_id: (_offer(11430702643), _offer(13757766369))},
    )
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        service.discover_artwork_many([(seeded.source_path, seeded.candidate_id)])
        # Its previews are gone, and its pre-review did not offer the pin.
        service._artwork_discovery_cache.clear()
        artwork.phase = "write"
        [item] = _run_full_auto(
            service,
            seeded,
            [seeded.source_path],
            {str(seeded.source_path): _pin()},
            monkeypatch,
        )
    finally:
        service.close()

    assert item["artwork_embedded"] is False
    assert item["artwork_retry_required"] is True
    warning = next(text for text in item["warnings"] if "Artwork was not embedded" in text)
    assert f"(coverartarchive {_REVIEWED_ID}) is no longer offered" in warning
    assert "this candidate's pre-review of " in warning
    assert "offered 1 cover, not this one" in warning
    assert "the batch has no other track" in warning
    assert "a fresh discovery offered 2 covers, not this one" in warning
    assert "Artwork search time budget" in warning
    assert "no reviewed image_url and sha256 were supplied" in warning
    checks = {check["discovery"]: check for check in item["artwork_choice_checks"]}
    assert checks["this_candidate"]["result"] == "not_offered"
    assert checks["this_candidate"]["kind"] == "pre_review"
    assert checks["album_siblings"]["result"] == "no_other_tracks"
    assert checks["earlier_candidates"]["result"] == "not_remembered"
    assert checks["fresh"] == {
        "discovery": "fresh",
        "result": "not_offered",
        "offered_count": 2,
        "failed_sources": ["Artwork search time budget"],
    }
    assert checks["reviewed_url"]["result"] == "not_supplied"
    assert artwork.fresh_contexts == [seeded.candidate_id]  # the last resort ran once


def test_another_albums_track_in_the_same_batch_is_no_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-other-album")
    service = AutomationService.open(seeded.app_paths)
    try:
        other = _second_track(service, seeded, "Other Album")
        other_candidate = _candidate_id(service, other)
        artwork = _Artwork(
            {seeded.candidate_id: (), other_candidate: (_offer(_REVIEWED_ID),)},
        )
        monkeypatch.setattr(
            automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
        )
        service.approve(seeded.source_path, seeded.candidate_id)
        service.discover_artwork_many(
            [(seeded.source_path, seeded.candidate_id), (other, other_candidate)]
        )
        key = next(key for key in service._artwork_offer_cache if key[1] == other_candidate)
        entry = service._artwork_offer_cache[key]
        service._artwork_offer_cache[key] = automation_module._ArtworkOfferEntry(
            expires_at=entry.expires_at,
            discovered_at=entry.discovered_at,
            path=entry.path,
            source_size=entry.source_size,
            source_mtime_ns=entry.source_mtime_ns,
            album=_ArtworkAlbumIdentity(
                release_group_id="aaaaaaaa-0000-4000-8000-000000000000",
                release_id=None,
                album="Another Album",
                act="MP3 Cleaner UAT",
            ),
            discovery=entry.discovery,
            retained_bytes=entry.retained_bytes,
        )
        artwork.phase = "write"
        resolution = service._resolve_reviewed_artwork(
            seeded.source_path,
            seeded.candidate_id,
            _pin(),
            batch_paths=[seeded.source_path, other],
        )
    finally:
        service.close()

    assert resolution.image is None
    checks = {check["discovery"]: check for check in resolution.checks}
    assert checks["album_siblings"] == {
        "discovery": "album_siblings",
        "result": "not_remembered",
        "paths": [],
    }
    assert resolution.refusal is not None
    assert "no same-album track of this batch has a discovery held" in resolution.refusal


def test_a_catalog_pin_survives_a_changed_file_but_a_folder_cover_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-changed-file")
    folder_cover = _offer(91, provider_key="local")
    artwork = _Artwork({seeded.candidate_id: (_offer(_REVIEWED_ID), folder_cover)})
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        service.discover_artwork(seeded.source_path, seeded.candidate_id)
        # The file changed after its pre-review (another tool touched it).
        tags = ID3(seeded.source_path)
        tags.add(TXXX(encoding=3, desc="MP3-CLEANER-UAT-TOUCH", text=["changed"]))
        tags.save(seeded.source_path, v2_version=3)
        artwork.phase = "write"
        catalog = service._resolve_reviewed_artwork(seeded.source_path, seeded.candidate_id, _pin())
        service._artwork_discovery_cache.clear()
        folder = service._resolve_reviewed_artwork(
            seeded.source_path,
            seeded.candidate_id,
            {"provider_key": "local", "image_id": 91},
        )
    finally:
        service.close()

    assert catalog.image is not None and catalog.source == "pre_review_discovery"
    assert folder.image is None
    assert folder.checks[0]["result"] == "file_changed"
    assert folder.refusal is not None and "before the file changed" in folder.refusal


def test_offer_evidence_keeps_no_previews_and_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-offer-bounds")
    artwork = _Artwork({seeded.candidate_id: (_offer(_REVIEWED_ID),)})
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )
    monkeypatch.setattr(automation_module, "_ARTWORK_OFFER_EVIDENCE_MAX_ENTRIES", 2)
    service = AutomationService.open(seeded.app_paths)
    try:
        for candidate_id in (seeded.candidate_id, "x-1", "x-2"):
            discovery = ArtworkDiscovery(
                release=None, candidates=(_offer(_REVIEWED_ID),), context_id=candidate_id
            )
            service._remember_artwork_discovery(
                seeded.source_path,
                candidate_id,
                discovery,
                album=_ArtworkAlbumIdentity(None, None, "Album", "Act"),
            )
        offers = service._current_artwork_offers()
        assert [key[1] for key in offers] == ["x-1", "x-2"]  # the oldest went first
        assert all(
            candidate.thumbnail is None
            for entry in offers.values()
            for candidate in entry.discovery.candidates
        )
        # A cover adopted into a remembered discovery is no offer evidence of its own.
        service._remember_artwork_discovery(
            seeded.source_path,
            "x-3",
            ArtworkDiscovery(release=None, candidates=(), context_id="x-3"),
        )
        assert "x-3" not in {key[1] for key in service._current_artwork_offers()}
        # Expired evidence is not used.
        monkeypatch.setattr(automation_module, "time", SimpleNamespace(monotonic=lambda: 1e12))
        assert service._current_artwork_offers() == {}
    finally:
        service.close()


def test_album_identity_names_the_same_album() -> None:
    group = _ArtworkAlbumIdentity("rg-1", "rel-1", "Aqualung", "Jethro Tull")
    assert group.same_album(_ArtworkAlbumIdentity("rg-1", "rel-2", "Aqualung (Remaster)", "X"))
    assert not group.same_album(_ArtworkAlbumIdentity("rg-2", "rel-1", "Aqualung", "Jethro Tull"))
    titled = _ArtworkAlbumIdentity(None, None, "Back Stabbers", "The O'Jays")
    curly = "The O\N{RIGHT SINGLE QUOTATION MARK}Jays"
    assert titled.same_album(_ArtworkAlbumIdentity(None, None, "back stabbers", curly))
    assert not titled.same_album(_ArtworkAlbumIdentity(None, None, "Back Stabbers", "Other"))
    assert not titled.same_album(_ArtworkAlbumIdentity(None, None, None, "The O'Jays"))
    assert _ArtworkAlbumIdentity(None, "itunes-collection-1", None, None).same_album(
        _ArtworkAlbumIdentity(None, "itunes-collection-1", "A", "B")
    )


def test_offer_snapshot_drops_previews_and_the_release_listing() -> None:
    discovery = ArtworkDiscovery(release=None, candidates=(_offer(7),), context_id="c")
    snapshot = _artwork_offer_snapshot(discovery)
    assert snapshot.context_id == "c"
    assert snapshot.candidates[0].image == discovery.candidates[0].image
    assert snapshot.candidates[0].thumbnail is None


def test_refusal_text_names_sibling_tracks_and_failures() -> None:
    text = _reviewed_artwork_refusal(
        "coverartarchive",
        33303585099,
        [
            {"discovery": "this_candidate", "result": "not_remembered"},
            {
                "discovery": "album_siblings",
                "result": "not_offered",
                # This host's spelling of M:\Music\a\Box Tops - The Letter.mp3.
                "paths": [str(Path("M:/Music/a/Box Tops - The Letter.mp3"))] * 4,
            },
            {"discovery": "earlier_candidates", "result": "not_offered", "count": 1},
            {"discovery": "fresh", "result": "failed", "error": "RuntimeError: unavailable"},
            {"discovery": "reviewed_url", "result": "host_not_allowed"},
        ],
    )
    assert text.startswith(
        "The reviewed artwork (coverartarchive 33303585099) is no longer offered for this "
        "candidate; no cover was embedded. Checked: no pre-review or remembered discovery"
    )
    assert '4 same-album track(s) of this batch ("Box Tops - The Letter.mp3"' in text
    assert "and 1 more) did not offer it" in text
    assert "the discoveries of 1 earlier candidate(s) of this file did not offer it" in text
    assert "a fresh discovery failed (RuntimeError: unavailable)" in text
    assert "not on the provider's artwork hosts" in text
