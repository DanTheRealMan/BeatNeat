"""0.7.69 (roadmap 5): reviewed-URL cover embeds that do not fail.

Example (two reviewed write runs): 42 of 965 reviewed covers
failed to fetch or match, 39 of them URL pins (8.9%, against 3 of 526 discovered pins):

* (a) 16 pins named a Cover Art Archive *thumbnail* (``.../24271384535-1200.jpg``) whose failure
  left "The Cover Art Archive original failed and no thumbnail of it is available";
* (b) 17 Deezer pins: the CDN served other bytes than the reviewed ones on cached and fresh
  downloads;
* (c) nothing kept the reviewed bytes, so every later fetch failure was final;
* (d) 39 album changes were deferred and finished by hand-written workarounds.

Synthetic sandbox (UAT seed), fake image clients; no network.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _DEEZER_URL,
    _KEPT_ALBUM,
    _approve_kept_album,
    _cover,
    _enable,
    _full_auto,
    _use_artwork,
)
from tests.unit.automation.test_v0765_reviewed_cover_repair import (
    _deezer_client,
    _ImageClient,
    _NoDiscovery,
)

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscoveryService,
)
from beatneat.application.reviewed_cover_store import ReviewedCoverStore
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.automation.service import AutomationService, _artwork_perceptual_hash
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.providers.http import ProviderHttpError
from beatneat.providers.reviewer_artwork import (
    ReviewerImageChoice,
    cover_art_archive_image_identity,
    cover_art_archive_thumbnail_urls,
)

_RELEASE = "2a79b775-3b8f-46a0-aaad-007075363344"
_BASE = f"https://coverartarchive.org/release/{_RELEASE}/24271384535"
_THUMB_1200 = f"{_BASE}-1200.jpg"
_THUMB_500 = f"{_BASE}-500.jpg"
_THUMB_250 = f"{_BASE}-250.jpg"
_ORIGINAL = f"{_BASE}.jpg"
_GONE = ProviderHttpError("HTTP 404", status=404, retryable=False)


def _pattern(kind: str, size: int = 320, *, note: str | None = None) -> bytes:
    """A structured PNG (distinct difference hashes); ``note`` changes the bytes, not the
    pixels (a CDN variant of the same image)."""

    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)
    if kind == "reviewed":
        draw.rectangle((0, 0, size // 2, size), fill="navy")
        draw.ellipse((size // 2, size // 4, size, size * 3 // 4), fill="orange")
    else:
        for row in range(0, size, size // 6):
            draw.rectangle((0, row, size, row + size // 12), fill="darkgreen")
    info = PngInfo()
    if note is not None:
        info.add_text("Comment", note)
    buffer = BytesIO()
    image.save(buffer, format="PNG", pnginfo=info)
    return buffer.getvalue()


_REVIEWED = _pattern("reviewed")
_VARIANT = _pattern("reviewed", note="served by another CDN node")
_OTHER = _pattern("other")
_SHA = hashlib.sha256(_REVIEWED).hexdigest()
_HASH = _artwork_perceptual_hash(_REVIEWED)


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0769-covers")
    assert inspect_media(seeded.source_path).metadata.album == _KEPT_ALBUM
    return seeded


def _embedded(item: dict[str, Any], seeded: Any) -> bytes | None:
    return _cover(item, seeded)


def _service_with(monkeypatch: pytest.MonkeyPatch, clients: dict[str, Any]) -> None:
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients=clients))


# --- (a) sibling renditions of a pinned Cover Art Archive URL --------------------------------


def test_a_pinned_thumbnail_has_its_siblings_and_the_original() -> None:
    assert dict(cover_art_archive_thumbnail_urls(_THUMB_1200)) == {
        "250": _THUMB_250,
        "500": _THUMB_500,
        "1200": _THUMB_1200,
        "original": _ORIGINAL,
    }
    archive = (
        f"https://dn721902.ca.archive.org/0/items/mbid-{_RELEASE}/mbid-{_RELEASE}-24271384535"
        "_thumb500.jpg"
    )
    assert cover_art_archive_image_identity(archive) == (_RELEASE, 24271384535, "500")
    assert dict(cover_art_archive_thumbnail_urls(archive))["original"] == _ORIGINAL
    # An original keeps its three thumbnails (0.7.65).
    assert set(dict(cover_art_archive_thumbnail_urls(_ORIGINAL))) == {"250", "500", "1200"}
    assert cover_art_archive_thumbnail_urls(_DEEZER_URL) == ()


def test_a_failed_thumbnail_pin_tries_its_siblings_never_itself_again() -> None:
    client = _ImageClient({_THUMB_1200: _GONE, _THUMB_500: _REVIEWED})
    service = ArtworkDiscoveryService(
        Mock(), None, provider_image_clients={"coverartarchive": client}
    )
    reviewer = ReviewerImageChoice.for_url(_THUMB_1200, sha256=_SHA)
    candidate = ArtworkCandidate(image=reviewer.cover_image(), thumbnail=None)
    from beatneat.application.artwork_service import ArtworkDiscovery

    discovery = ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c")

    found = service.fetch_full_resolution(discovery, candidate, expected_sha256=_SHA)

    assert found.data == _REVIEWED and found.final_url == _THUMB_500
    # 0.7.92: the image's original is tried first, then the other sizes.
    assert [url for url, _cached in client.requests] == [_THUMB_1200, _ORIGINAL, _THUMB_500]


def test_full_auto_embeds_a_sibling_rendition_that_matches_the_viewed_image(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The 1200 px pin is gone; its 500 px sibling is the same image in other bytes. Without a
    # reference that would be refused; the caller's perceptual hash of the viewed image accepts it.
    client = _ImageClient({_THUMB_1200: _GONE, _THUMB_500: _VARIANT})
    _service_with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"image_url": _THUMB_1200, "sha256": _SHA, "perceptual_hash": _HASH},
            full_auto_reviewed_cover_store=False,
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    # 0.7.92: another rendition answering for the pinned one is a rendition fallback, checked
    # against the viewed image's perceptual hash (the original, tried first, is gone too).
    assert item["artwork_reviewed_cover_match"] == "caa_rendition_fallback"
    evidence = item["artwork_reviewed_cover_evidence"]
    assert (evidence["url"], evidence["failure"]) == (_THUMB_500, "HTTP 404")
    assert evidence["reference"] == "viewed_perceptual_hash"
    assert _artwork_perceptual_hash(_embedded(item, seeded) or b"") == _HASH
    assert [url for url, _cached in client.requests][:3] == [_THUMB_1200, _ORIGINAL, _THUMB_500]


def test_without_a_reference_a_sibling_of_other_bytes_is_still_refused(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = read_media_embedded_front_cover(seeded.source_path)
    assert before is not None
    client = _ImageClient({_THUMB_1200: _GONE, _THUMB_500: _VARIANT})
    _service_with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"image_url": _THUMB_1200, "sha256": _SHA},
            full_auto_reviewed_cover_store=False,
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_image_mismatch"
    assert _embedded(item, seeded) == before.data
    # The tags were written all the same and the cover is left for a cover-only retry.
    assert item["outcome"] == "applied"
    assert item["cover_retry_pending"] is True


# --- (b) a CDN variant of the viewed image -------------------------------------------------


@pytest.mark.parametrize(
    ("served", "embedded"),
    [(_VARIANT, True), (_OTHER, False)],
    ids=["same_image_other_bytes", "another_image"],
)
def test_a_deezer_variant_is_accepted_by_the_viewed_images_perceptual_hash(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, served: bytes, embedded: bool
) -> None:
    client, transport, _cache = _deezer_client(served, cached=served)
    _service_with(monkeypatch, {"deezer": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "provider_key": "deezer",
                "image_id": 1_000_001,
                "image_url": _DEEZER_URL,
                "sha256": _SHA,
                "perceptual_hash": _HASH,
            },
            full_auto_reviewed_cover_store=False,
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is embedded, item["warnings"]
    if embedded:
        assert item["artwork_reviewed_cover_match"] == "viewed_perceptual_hash"
        assert transport.requests == []  # the cached variant matched; no refetch needed
    else:
        assert item["artwork_choice_not_applied_reason"] == "reviewed_image_mismatch"
        assert any("perceptual hash" in text for text in item["warnings"])
        assert transport.requests == [_DEEZER_URL]  # one uncached refetch, then refused


def test_a_perceptual_hash_needs_the_reviewed_sha256(seeded: Any) -> None:
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory)
        with pytest.raises(ValueError, match="perceptual_hash"):
            service.preview_full_auto(
                [seeded.source_path],
                artwork_choices={
                    str(seeded.source_path): {"image_url": _THUMB_1200, "perceptual_hash": _HASH}
                },
            )
        with pytest.raises(ValueError, match="16 hexadecimal"):
            service.preview_full_auto(
                [seeded.source_path],
                artwork_choices={
                    str(seeded.source_path): {
                        "image_url": _THUMB_1200,
                        "sha256": _SHA,
                        "perceptual_hash": "not-a-hash",
                    }
                },
            )
    finally:
        service.close()


# --- (c) the reviewed-cover store ----------------------------------------------------------


def test_the_preview_stores_the_reviewed_cover_and_the_write_uses_it(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers: dict[str, bytes | Exception] = {_THUMB_1200: _REVIEWED}
    client = _ImageClient(answers)
    _service_with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        _enable(service, seeded.backup_directory)
        choice = {"image_url": _THUMB_1200, "sha256": _SHA}
        preview = service.preview_full_auto(
            [seeded.source_path], artwork_choices={str(seeded.source_path): choice}
        )
        assert preview["reviewed_cover_store"]["stored"] == 1, preview["reviewed_cover_store"]
        again = service.preview_full_auto(
            [seeded.source_path], artwork_choices={str(seeded.source_path): choice}
        )
        assert again["reviewed_cover_store"]["already_stored"] == 1
        assert again["confirmation_id"] == preview["confirmation_id"]
        # Every rendition of the pin fails at the write.
        answers.clear()
        client.requests.clear()
        run = _full_auto(service, seeded, monkeypatch, choice)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_reviewed_cover_from_store"] is True
    assert item["artwork_reviewed_cover_match"] == "reviewed_cover_store"
    assert client.requests == []  # the store's exact copy needs no download
    assert _embedded(item, seeded) == _REVIEWED


def test_the_store_is_off_with_its_setting(seeded: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client = _ImageClient({_THUMB_1200: _REVIEWED})
    _service_with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory, full_auto_reviewed_cover_store=False)
        preview = service.preview_full_auto(
            [seeded.source_path],
            artwork_choices={str(seeded.source_path): {"image_url": _THUMB_1200, "sha256": _SHA}},
        )
    finally:
        service.close()

    assert "reviewed_cover_store" not in preview
    assert client.requests == []


def _stored(data: bytes, url: str = _THUMB_1200) -> Any:
    return validate_artwork_bytes(url=url, content_type="image/png", data=data, final_url=url)


def test_the_store_keeps_exact_copies_and_accepted_variants_by_pin(tmp_path: Path) -> None:
    store = ReviewedCoverStore(tmp_path / "reviewed-covers")
    exact = store.put(_stored(_REVIEWED), pins=(_SHA,), provider_key="coverartarchive")
    variant_pin = "a" * 64
    store.put(_stored(_VARIANT), pins=(variant_pin,), match="viewed_perceptual_hash")

    again = ReviewedCoverStore(tmp_path / "reviewed-covers")
    found = again.for_pin(_SHA)
    assert found is not None and found.sha256 == exact.sha256 == _SHA and found.match == "exact"
    accepted = again.for_pin(variant_pin)
    assert accepted is not None and accepted.image.data == _VARIANT
    assert accepted.match == "viewed_perceptual_hash"
    # A pin is never re-pointed to other bytes.
    store.put(_stored(_OTHER), pins=(variant_pin,))
    kept = again.for_pin(variant_pin)
    assert kept is not None and kept.image.data == _VARIANT
    assert again.summary()["object_count"] == 3


def test_a_damaged_object_is_never_returned(tmp_path: Path) -> None:
    store = ReviewedCoverStore(tmp_path / "reviewed-covers")
    store.put(_stored(_REVIEWED), pins=(_SHA,))
    (tmp_path / "reviewed-covers" / "objects" / _SHA[:2] / _SHA).write_bytes(_OTHER)

    assert store.for_pin(_SHA) is None


def test_the_store_removes_its_oldest_objects_past_its_limit(tmp_path: Path) -> None:
    store = ReviewedCoverStore(tmp_path / "reviewed-covers", max_bytes=len(_REVIEWED) + 10)
    store.put(_stored(_REVIEWED), pins=(_SHA,))
    store.put(_stored(_OTHER), pins=("b" * 64,))

    assert store.for_pin(_SHA) is None
    assert store.for_pin("b" * 64) is not None


# --- (d) write the album, retry the cover alone --------------------------------------------


def test_an_album_change_is_written_and_its_reviewed_cover_retried_alone(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = read_media_embedded_front_cover(seeded.source_path)
    assert before is not None
    answers: dict[str, bytes | Exception] = {}
    client = _ImageClient(answers)
    _service_with(monkeypatch, {"coverartarchive": client})
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Another Album", evidence_note="The single, 2002."
        )
        run = _full_auto(service, seeded, monkeypatch, {"image_url": _THUMB_1200, "sha256": _SHA})
        item, result = run["item"], run["result"]
        target = Path(item.get("target_path") or seeded.source_path)
        pending = service.list_cover_retries()

        # The provider answers again: the retry writes the cover alone.
        answers[_THUMB_1200] = _REVIEWED
        tags_before = inspect_media(target).metadata
        preview = service.preview_cover_retries()
        executed = service.execute_cover_retries(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        after = service.list_cover_retries()
    finally:
        service.close()

    # The approved album and tags were written; the album change was not deferred.
    assert item["outcome"] == "applied"
    assert "album_deferred" not in item
    assert inspect_media(target).metadata.album == "Another Album"
    assert item["cover_retry_pending"] is True
    assert item["cover_retry_path"] == str(target)
    assert item["cover_retry_reason"] == "provider_error"
    assert result["cover_retry_pending_count"] == 1
    assert result["cover_retry_pending_paths"] == [str(target)]
    assert any(event["event"] == "cover_retry_pending" for event in run["events"])
    (entry,) = pending["items"]
    assert (entry["path"], entry["candidate_id"]) == (str(target), item["candidate_id"])
    assert entry["choice"]["image_url"] == _THUMB_1200
    assert entry["details"]["album_changed"] is True
    # The retry: ready, embedded as a cover-only write, removed from the list.
    assert preview["ready_count"] == 1 and preview["items"][0]["status"] == "ready"
    assert executed["embedded_count"] == 1 and executed["remaining_count"] == 0
    assert executed["items"][0]["operation_ids"]
    assert after["count"] == 0
    cover = read_media_embedded_front_cover(target)
    assert cover is not None and cover.data == _REVIEWED
    tags_after = inspect_media(target).metadata
    assert (tags_after.title, tags_after.album) == (tags_before.title, tags_before.album)


def test_with_the_setting_off_a_manual_album_change_waits_whole_as_before(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    _service_with(monkeypatch, {"coverartarchive": _ImageClient({})})
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Another Album", evidence_note="The single, 2002."
        )
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"image_url": _THUMB_1200, "sha256": _SHA},
            full_auto_reviewed_cover_retry=False,
        )
        pending = service.list_cover_retries()
    finally:
        service.close()

    item = run["item"]
    assert item["album_deferred"] is True and item["album_deferred_scope"] == "track"
    assert "cover_retry_pending" not in item
    assert pending["count"] == 0
    assert seeded.source_path.read_bytes() == before


def test_a_retry_whose_file_changed_is_skipped_and_can_be_dismissed(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _service_with(monkeypatch, {"coverartarchive": _ImageClient({})})
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(service, seeded, monkeypatch, {"image_url": _THUMB_1200, "sha256": _SHA})
        target = Path(run["item"].get("target_path") or seeded.source_path)
        with target.open("ab") as stream:
            stream.write(b"\x00")
        preview = service.preview_cover_retries()
        executed = service.execute_cover_retries(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
        with pytest.raises(ValueError, match="preview again"):
            service.execute_cover_retries(confirmation_id="stale", synchronize_plex=False)
        dismissed = service.dismiss_cover_retries([target])
        remaining = service.list_cover_retries()
    finally:
        service.close()

    assert preview["items"][0]["status"] == "source_changed"
    assert preview["ready_count"] == 0
    assert executed["skipped_count"] == 1 and executed["remaining_count"] == 1
    assert dismissed == {"dismissed_count": 1, "remaining_count": 0}
    assert remaining["count"] == 0


# --- interfaces -----------------------------------------------------------------------------


def test_the_catalog_and_interfaces_describe_the_0769_cover_rules(seeded: Any) -> None:
    from beatneat.automation import api, mcp_server

    service = AutomationService.open(seeded.app_paths)
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    for name in (
        "artwork.cover_retries.list",
        "artwork.cover_retries.preview",
        "artwork.cover_retries.execute",
        "artwork.cover_retries.dismiss",
    ):
        assert name in catalog
    execute = catalog["artwork.cover_retries.execute"]
    assert (execute["mutates_media"], execute["confirmation"]) == (True, "preview_id")
    full_auto = catalog["library.full_auto.execute"]["summary"]
    for text in ("cover_retry_pending", "perceptual_hash", "reviewed_cover_store"):
        assert text in full_auto, text
    assert "perceptual_hash" in catalog["artwork.embed.preview"]["summary"]
    for module in (api, mcp_server):
        source = Path(module.__file__).read_text(encoding="utf-8")
        for text in ("cover_retries", "perceptual_hash", "cover_retry_pending"):
            assert text in source, (module.__name__, text)
