"""0.7.65: findings of a generic-sleeve cover repair (692 files).

* C5: a reviewed cover that could not be fetched deferred the approved album change while the
  item read ``applied`` and ``proposed`` showed the kept album; only a tag read-back told. The
  item now reports ``album_deferred`` and ``proposed.not_written``, requires attention and is
  counted; a manual approval that waits is never settled as "Verified correct as is".
* C6: an ``independent-original-album`` candidate refused every reviewer cover ("Artwork selection
  differs from the verified Apple collection"); an explicit reviewer choice now wins.
* C7: a reviewed Deezer pin failed twice with ``reviewed_image_mismatch`` while a plain download
  was exactly the reviewed bytes: the image client's memory cache held another rendition. On a
  mismatch the URL is evicted and downloaded once more, uncached. A failed Cover Art Archive
  original of a reviewed URL tries its thumbnails (the pinned one first).
* A reviewed cover byte for byte the embedded one is not written again
  (``artwork_choice_already_embedded``).

Synthetic sandbox, fake artwork providers and transports; no network.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import (
    _CAA_URL,
    _DEEZER_URL,
    _KEPT_ALBUM,
    _REVIEWED,
    _approve_kept_album,
    _Artwork,
    _cover,
    _enable,
    _FakeTransport,
    _full_auto,
    _image,
    _is_reviewed_cover,
    _png,
    _use_artwork,
)

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel
from beatneat.providers.artwork import (
    ArtworkImageBytes,
    ArtworkImageClient,
    ArtworkImageMemoryCache,
    validate_artwork_bytes,
)
from beatneat.providers.artwork_policy import DEEZER_IMAGE_POLICY
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.http import ProviderHttpError, RateLimiter
from beatneat.providers.reviewer_artwork import cover_art_archive_thumbnail_urls

_STALE = _png("maroon")
_SHA = hashlib.sha256(_REVIEWED).hexdigest()
_CAA_RELEASE = "87654321-4321-4321-8321-cba987654321"
_CAA_THUMB_1200 = f"https://coverartarchive.org/release/{_CAA_RELEASE}/7-1200.jpg"
_CAA_THUMB_500 = f"https://coverartarchive.org/release/{_CAA_RELEASE}/7-500.jpg"


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    """The 0.7.64 sandbox: album "Synthetic Source Album" with an embedded cover."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0765")
    assert inspect_media(seeded.source_path).metadata.album == _KEPT_ALBUM
    assert read_media_embedded_front_cover(seeded.source_path) is not None
    return seeded


def _bytes(url: str, data: bytes) -> ArtworkImageBytes:
    return validate_artwork_bytes(url=url, content_type="image/png", data=data, final_url=url)


class _NoDiscovery(ArtworkDiscoveryService):
    """The real image retrieval (fetch_full_resolution); discovery itself offers nothing."""

    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:  # type: ignore[override]
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


class _ImageClient:
    """A provider image client: answers per URL (bytes, or an exception to raise)."""

    def __init__(self, answers: dict[str, bytes | Exception]) -> None:
        self.answers = answers
        self.requests: list[tuple[str, bool]] = []

    def fetch(
        self,
        url: str,
        *,
        maximum_bytes: int,
        is_cancelled: Callable[[], bool] | None = None,
        use_cache: bool = True,
    ) -> ArtworkImageBytes:
        self.requests.append((url, use_cache))
        answer = self.answers.get(url, ProviderHttpError("HTTP 404", status=404, retryable=False))
        if isinstance(answer, Exception):
            raise answer
        return _bytes(url, answer)


def _deezer_client(served: bytes, cached: bytes | None) -> tuple[ArtworkImageClient, Any, Any]:
    transport = _FakeTransport(served)
    cache = ArtworkImageMemoryCache()
    if cached is not None:
        # An earlier discovery's preview of the same address, kept for the life of the process.
        cache.put(_DEEZER_URL, _bytes(_DEEZER_URL, cached))
    client = ArtworkImageClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=100.0),
        url_policy=DEEZER_IMAGE_POLICY,
        memory_cache=cache,
    )
    return client, transport, cache


# --- C7: the memory cache --------------------------------------------------------------------


def test_the_memory_cache_evicts_one_address() -> None:
    cache = ArtworkImageMemoryCache()
    cache.put(_DEEZER_URL, _bytes(_DEEZER_URL, _STALE))
    cache.put(_CAA_URL, _bytes(_CAA_URL, _REVIEWED))

    assert cache.evict(_DEEZER_URL) is True
    assert cache.evict(_DEEZER_URL) is False
    assert cache.get(_DEEZER_URL, maximum_bytes=25_000_000) is None
    kept = cache.get(_CAA_URL, maximum_bytes=25_000_000)
    assert kept is not None and kept.data == _REVIEWED


def test_an_uncached_fetch_evicts_the_held_rendition_and_keeps_the_fresh_one() -> None:
    client, transport, cache = _deezer_client(_REVIEWED, cached=_STALE)

    assert client.fetch(_DEEZER_URL, maximum_bytes=25_000_000).data == _STALE
    assert transport.requests == []
    assert client.fetch(_DEEZER_URL, maximum_bytes=25_000_000, use_cache=False).data == _REVIEWED
    assert transport.requests == [_DEEZER_URL]
    held = cache.get(_DEEZER_URL, maximum_bytes=25_000_000)
    assert held is not None and held.data == _REVIEWED
    assert client.fetch(_DEEZER_URL, maximum_bytes=25_000_000).data == _REVIEWED
    assert transport.requests == [_DEEZER_URL]


# --- C7: Full Auto evicts and fetches a mismatching reviewed cover once more -------------------


_REVIEWED_URL_CHOICE = {
    "provider_key": "deezer",
    "image_id": 1_000_001,
    "image_url": _DEEZER_URL,
    "sha256": _SHA,
}
_REVIEWER_URL_CHOICE = {"image_url": _DEEZER_URL, "sha256": _SHA}


@pytest.mark.parametrize(
    "choice", [_REVIEWED_URL_CHOICE, _REVIEWER_URL_CHOICE], ids=["reviewed_url", "reviewer_url"]
)
def test_a_stale_cached_rendition_is_evicted_and_the_fresh_reviewed_bytes_are_embedded(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, choice: dict[str, Any]
) -> None:
    client, transport, cache = _deezer_client(_REVIEWED, cached=_STALE)
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=False)
        # 0.7.69: without the preview's reviewed-cover check (it would keep the bytes first).
        run = _full_auto(
            service, seeded, monkeypatch, dict(choice), full_auto_reviewed_cover_store=False
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_reviewed_image_refetched"] is True
    assert "artwork_choice_not_applied" not in item
    # The cache answered first (the stale rendition); one uncached download followed.
    assert transport.requests == [_DEEZER_URL]
    held = cache.get(_DEEZER_URL, maximum_bytes=25_000_000)
    assert held is not None and held.data == _REVIEWED
    assert _is_reviewed_cover(_cover(item, seeded))


def test_a_mismatch_that_persists_after_the_fresh_download_is_refused_as_before(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    client, transport, _cache = _deezer_client(_png("olive"), cached=_STALE)
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=False)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            dict(_REVIEWED_URL_CHOICE),
            full_auto_reviewed_cover_store=False,
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied_reason"] == "reviewed_image_mismatch"
    assert any("also after a fresh, uncached download" in text for text in item["warnings"])
    assert transport.requests == [_DEEZER_URL]  # exactly one refetch, never a loop
    assert _cover(item, seeded) == old.data


def test_the_embed_preview_refetches_a_stale_reviewer_url_once(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, transport, _cache = _deezer_client(_REVIEWED, cached=_STALE)
    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"deezer": client}))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory)
        preview = service.preview_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            scope="exact",
            image_url=_DEEZER_URL,
            sha256=_SHA,
        )
    finally:
        service.close()

    assert preview["reviewed_image_refetched"] is True
    assert preview["payload_sha256"] == _SHA
    assert preview["reviewer_image"]["sha256"] == _SHA
    assert transport.requests == [_DEEZER_URL]


# --- C7: a failed Cover Art Archive original tries its thumbnails ----------------------------


def _caa_candidate(thumbnails: bool = True) -> tuple[ArtworkDiscovery, ArtworkCandidate]:
    candidate = ArtworkCandidate(
        image=CoverArtImage(
            image_id=7,
            image_url=_CAA_URL,
            thumbnail_urls=cover_art_archive_thumbnail_urls(_CAA_URL) if thumbnails else (),
            types=("Front",),
            front=True,
            back=False,
            approved=True,
            comment=None,
            provider_key="coverartarchive",
        ),
        thumbnail=None,
    )
    return ArtworkDiscovery(release=None, candidates=(candidate,), context_id="c"), candidate


_UNAVAILABLE = ProviderHttpError("HTTP 503", status=503, retryable=True)
_UNREACHABLE = ProviderHttpError(
    "Provider transport failed.", status=None, retryable=True, failure_kind="network"
)


def test_the_cover_art_archive_thumbnail_urls_are_known_for_an_original() -> None:
    assert dict(cover_art_archive_thumbnail_urls(_CAA_URL)) == {
        "250": f"https://coverartarchive.org/release/{_CAA_RELEASE}/7-250.jpg",
        "500": _CAA_THUMB_500,
        "1200": _CAA_THUMB_1200,
    }
    assert cover_art_archive_thumbnail_urls(_DEEZER_URL) == ()


@pytest.mark.parametrize("failure", [_UNAVAILABLE, _UNREACHABLE], ids=["http_503", "transport"])
def test_a_pinned_thumbnail_is_found_when_the_original_fails(failure: Exception) -> None:
    client = _ImageClient({_CAA_URL: failure, _CAA_THUMB_1200: _STALE, _CAA_THUMB_500: _REVIEWED})
    service = ArtworkDiscoveryService(
        Mock(), None, provider_image_clients={"coverartarchive": client}
    )
    discovery, candidate = _caa_candidate()

    found = service.fetch_full_resolution(discovery, candidate, expected_sha256=_SHA)

    assert found.data == _REVIEWED
    assert (found.url, found.final_url) == (_CAA_URL, _CAA_THUMB_500)
    assert [url for url, _cached in client.requests] == [_CAA_URL, _CAA_THUMB_1200, _CAA_THUMB_500]


def test_without_the_pinned_rendition_the_largest_thumbnail_is_left_to_the_check() -> None:
    other = _png("teal")
    client = _ImageClient(
        {_CAA_URL: _UNAVAILABLE, _CAA_THUMB_1200: _UNAVAILABLE, _CAA_THUMB_500: other}
    )
    service = ArtworkDiscoveryService(
        Mock(), None, provider_image_clients={"coverartarchive": client}
    )
    discovery, candidate = _caa_candidate()

    found = service.fetch_full_resolution(discovery, candidate, expected_sha256=_SHA)

    # Neither thumbnail is the pin: the largest one that answered goes to the SHA-256 check
    # (exact embedded bytes, or a held preview that is pixel-equivalent), never embedded as is.
    assert found.data == other and found.final_url == _CAA_THUMB_500


def test_without_a_pin_only_the_largest_thumbnail_is_tried_as_before() -> None:
    client = _ImageClient({_CAA_URL: _UNREACHABLE, _CAA_THUMB_1200: _UNAVAILABLE})
    service = ArtworkDiscoveryService(
        Mock(), None, provider_image_clients={"coverartarchive": client}
    )
    discovery, candidate = _caa_candidate()

    with pytest.raises(ProviderHttpError):
        service.fetch_full_resolution(discovery, candidate)
    assert [url for url, _cached in client.requests] == [_CAA_URL, _CAA_THUMB_1200]


def test_a_policy_refusal_is_not_a_failed_original() -> None:
    refused = ProviderHttpError(
        "Provider destination did not resolve exclusively to the public network.",
        status=None,
        retryable=False,
        failure_kind="policy",
    )
    client = _ImageClient({_CAA_URL: refused, _CAA_THUMB_1200: _REVIEWED})
    service = ArtworkDiscoveryService(
        Mock(), None, provider_image_clients={"coverartarchive": client}
    )
    discovery, candidate = _caa_candidate()

    with pytest.raises(ProviderHttpError, match="public network"):
        service.fetch_full_resolution(discovery, candidate, expected_sha256=_SHA)
    assert [url for url, _cached in client.requests] == [_CAA_URL]


def test_an_uncached_fetch_reaches_the_image_client_uncached() -> None:
    client = _ImageClient({_CAA_URL: _REVIEWED})
    service = ArtworkDiscoveryService(
        Mock(), None, provider_image_clients={"coverartarchive": client}
    )
    discovery, candidate = _caa_candidate()

    service.fetch_full_resolution(discovery, candidate, use_cache=False)

    assert client.requests == [(_CAA_URL, False)]


@pytest.mark.parametrize(
    "choice",
    [
        {"provider_key": "coverartarchive", "image_id": 7, "image_url": _CAA_URL, "sha256": _SHA},
        {"image_url": _CAA_URL, "sha256": _SHA},
    ],
    ids=["reviewed_url", "reviewer_url"],
)
def test_full_auto_embeds_the_pinned_thumbnail_of_a_failing_reviewed_original(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, choice: dict[str, Any]
) -> None:
    client = _ImageClient({_CAA_URL: _UNAVAILABLE, _CAA_THUMB_1200: _REVIEWED})
    _use_artwork(
        monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"coverartarchive": client})
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=False)
        run = _full_auto(service, seeded, monkeypatch, choice)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert [url for url, _cached in client.requests][:2] == [_CAA_URL, _CAA_THUMB_1200]
    assert _is_reviewed_cover(_cover(item, seeded))


# --- C6: a reviewer's cover wins over the verified Apple collection --------------------------


def _independent(service: AutomationService, seeded: Any, collection: int = 7) -> None:
    """The seeded candidate as Deep Research's independent original-album proof (Apple)."""

    with service.session_factory.begin() as session:
        row = session.get(IdentificationCandidateModel, seeded.candidate_id)
        assert row is not None
        row.provider = "independent-original-album"
        row.provider_release_id = f"itunes-collection-{collection}"
        row.release_group_id = None


def test_a_reviewer_image_file_wins_over_the_verified_apple_collection(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "front.png"
    photo.write_bytes(_REVIEWED)
    _use_artwork(monkeypatch, _Artwork(()))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory)
        _independent(service, seeded)
        arguments = {"scope": "exact", "image_path": str(photo), "sha256": _SHA}
        preview = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, **arguments
        )
        assert preview["reviewer_image"]["sha256"] == _SHA
        # The plan stays bound to the verified collection: a changed candidate refuses it.
        _independent(service, seeded, collection=8)
        with pytest.raises(ValueError, match="verified collection context"):
            service.execute_artwork_embed(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=preview["confirmation_id"],
                **arguments,
            )
        _independent(service, seeded, collection=7)
        preview = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, **arguments
        )
        result = service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=preview["confirmation_id"],
            **arguments,
        )
    finally:
        service.close()

    assert result["operation_id"]
    assert _is_reviewed_cover(_cover({}, seeded))


def test_a_reviewer_cover_art_archive_url_wins_over_the_verified_apple_collection(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _ImageClient({_CAA_URL: _REVIEWED})
    _use_artwork(
        monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"coverartarchive": client})
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory)
        _independent(service, seeded)
        preview = service.preview_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            scope="exact",
            image_url=_CAA_URL,
            sha256=_SHA,
        )
    finally:
        service.close()

    assert preview["provider_key"] == "coverartarchive"
    assert preview["payload_sha256"] == _SHA


def test_a_discovery_pick_still_takes_only_the_apple_collection_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Why the binding stays for discovered covers: the album rests on the Apple collection."""

    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        _enable(service, seeded.backup_directory)
        _independent(service, seeded)
        with pytest.raises(ValueError, match="verified Apple collection"):
            service.preview_artwork_embed(
                seeded.source_path,
                seeded.candidate_id,
                scope="exact",
                provider_key="coverartarchive",
                image_id=7,
            )
    finally:
        service.close()


@pytest.mark.parametrize("kind", ["reviewed_url", "image_path"])
def test_full_auto_embeds_a_reviewed_cover_for_an_independent_original_album(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    client = _ImageClient({_CAA_URL: _REVIEWED})
    _use_artwork(
        monkeypatch, _NoDiscovery(Mock(), None, provider_image_clients={"coverartarchive": client})
    )
    photo = seeded.media_directory / "front.png"
    photo.write_bytes(_REVIEWED)
    choice: dict[str, Any] = (
        {"provider_key": "coverartarchive", "image_id": 7, "image_url": _CAA_URL, "sha256": _SHA}
        if kind == "reviewed_url"
        else {"image_path": str(photo)}
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _independent(service, seeded)
        service.approve(seeded.source_path, seeded.candidate_id)
        run = _full_auto(service, seeded, monkeypatch, choice)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert not any("verified Apple collection" in text for text in item["warnings"])
    assert "artwork_choice_not_applied" not in item
    assert _is_reviewed_cover(_cover(item, seeded))


# --- C5: an album change deferred for its cover is never reported as written ------------------


def _automatic_selection(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    """Full Auto approves the seeded album change itself (decision origin full_auto)."""

    monkeypatch.setattr(
        service,
        "_full_auto_review_selection",
        lambda source: (service._review_queue_item(source), False),
    )
    monkeypatch.setattr(automation_module, "_full_auto_requires_manual_review", lambda _item: False)


def test_a_deferred_album_change_names_the_values_it_did_not_write(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),), fail_fetch=True))
    service = AutomationService.open(seeded.app_paths)
    try:
        _automatic_selection(service, monkeypatch)
        # 0.7.69: the deferral with full_auto_reviewed_cover_retry off (on, the album is written
        # and the reviewed cover retried alone).
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"provider_key": "coverartarchive", "image_id": 7},
            full_auto_reviewed_cover_retry=False,
        )
    finally:
        service.close()

    item, result = run["item"], run["result"]
    # The confident title was written, the album was not: the item says so in so many words.
    assert item["outcome"] == "applied"
    assert item["album_change_deferred"] is True
    assert item["album_deferred"] is True
    assert item["album_deferred_reason"] == "cover_unavailable"
    assert item["album_deferred_scope"] == "album_fields"
    assert "album" in item["album_deferred_fields"]
    assert item["proposed"]["album"] == _KEPT_ALBUM
    assert item["proposed"]["not_written"]["album"] == "Synthetic Verified Album"
    assert item["proposed"]["not_written"]["artwork"]["provider"] == "coverartarchive"
    assert "title" not in item["proposed"]["not_written"]
    message = item["album_deferred_message"]
    assert "'Synthetic Verified Album'" in message and "proposed.not_written" in message
    assert message in item["warnings"]
    assert item["requires_attention"] is True
    assert result["album_change_deferred_count"] == 1
    assert result["album_change_deferred_paths"] == [str(seeded.source_path)]
    assert result["attention_count"] == 1
    event = next(event for event in run["events"] if event["event"] == "album_change_deferred")
    assert (event["scope"], event["not_written"]["album"]) == (
        "album_fields",
        "Synthetic Verified Album",
    )
    completed = next(event for event in run["events"] if event["event"] == "batch_completed")
    assert completed["album_change_deferred_count"] == 1
    track = next(event for event in run["events"] if event["event"] == "track_completed")
    assert track["album_deferred"] is True
    # The reviewed cover is reported too (0.7.64), and the approval is kept identity-only.
    assert item["artwork_choice_not_applied_reason"] == "provider_error"
    assert "album" in item["locked_fields"]
    target = Path(item.get("target_path") or seeded.source_path)
    metadata = inspect_media(target).metadata
    assert (metadata.title, metadata.album) == ("Synthetic Verified Title", _KEPT_ALBUM)


def test_a_manual_album_change_whose_cover_fails_waits_whole_and_is_never_settled(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = seeded.source_path.read_bytes()
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),), fail_fetch=True))
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Another Album", evidence_note="The single, 2002."
        )
        # The album folder agrees with the tags: without the 0.7.65 rule this hold was closed as
        # "Verified correct as is", which replaced the reviewer's approval.
        monkeypatch.setattr(
            service, "_full_auto_local_grouping_paths", lambda paths, _records: set(paths)
        )
        settled: list[Path] = []
        monkeypatch.setattr(
            service, "_full_auto_verify_as_is", lambda source, _record: settled.append(source)
        )
        monkeypatch.setattr(
            service, "_full_auto_settle_hold", lambda source, _record: settled.append(source)
        )
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"provider_key": "coverartarchive", "image_id": 7},
            full_auto_reviewed_cover_retry=False,
        )
        review = service._review_queue_item(seeded.source_path)
    finally:
        service.close()

    item, result = run["item"], run["result"]
    assert item["outcome"] == "manual_release_review"
    assert item["recovery_classification"]["reason"] == "album_cover_unavailable"
    assert item["album_deferred"] is True and item["album_deferred_scope"] == "track"
    assert item["proposed"]["not_written"]["album"] == "Another Album"
    assert "nothing was written" in item["album_deferred_message"]
    assert item["requires_attention"] is True
    assert result["album_change_deferred_count"] == 1
    assert settled == []
    assert review is not None and review.review_state == "approved"
    assert seeded.source_path.read_bytes() == before


# --- A reviewed cover that is already the embedded one -----------------------------------------


def _embed_reviewed_cover(service: AutomationService, seeded: Any) -> None:
    """Give the file the reviewed cover first (an earlier repair), through artwork.embed."""

    photo = seeded.media_directory / "earlier.png"
    photo.write_bytes(_REVIEWED)
    _enable(service, seeded.backup_directory)
    arguments = {"scope": "exact", "image_path": str(photo)}
    preview = service.preview_artwork_embed(seeded.source_path, seeded.candidate_id, **arguments)
    service.execute_artwork_embed(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=preview["confirmation_id"],
        synchronize_plex=False,
        **arguments,
    )
    current = read_media_embedded_front_cover(seeded.source_path)
    assert current is not None and current.data == _REVIEWED


@pytest.mark.parametrize("change", ["none", "title", "album"])
def test_a_reviewed_cover_identical_to_the_embedded_one_is_not_written_again(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),), served=_REVIEWED))
    service = AutomationService.open(seeded.app_paths)
    try:
        _embed_reviewed_cover(service, seeded)
        current = read_media_embedded_front_cover(seeded.source_path)
        assert current is not None
        before = seeded.source_path.read_bytes()
        if change == "album":
            service.approve_values(
                seeded.source_path, album="Another Album", evidence_note="The single, 2002."
            )
        else:
            _approve_kept_album(service, seeded, retitle=change == "title")
        run = _full_auto(
            service, seeded, monkeypatch, {"provider_key": "coverartarchive", "image_id": 7}
        )
    finally:
        service.close()

    item, result = run["item"], run["result"]
    assert item["artwork_choice_already_embedded"] is True
    assert item["artwork_choice_payload_sha256"] == hashlib.sha256(current.data).hexdigest()
    assert item["artwork_embedded"] is False and item["artwork_operation_ids"] == []
    assert "artwork_choice_not_applied" not in item and "artwork_stale" not in item
    assert item["proposed"]["artwork"]["already_embedded"] is True
    assert result["artwork_choice_already_embedded_count"] == 1
    assert result["artwork_choice_not_applied_count"] == 0
    assert any(event["event"] == "artwork_choice_already_embedded" for event in run["events"])
    assert _cover(item, seeded) == current.data
    if change == "none":
        assert item["outcome"] == "no_changes"
        assert item["requires_attention"] is False
        assert seeded.source_path.read_bytes() == before  # nothing was written at all
    else:
        assert item["outcome"] == "applied"
        assert not item.get("artwork_committed_with_metadata")
        target = Path(item.get("target_path") or seeded.source_path)
        metadata = inspect_media(target).metadata
        if change == "album":
            assert metadata.album == "Another Album"
        else:
            assert metadata.title == "Synthetic Verified Title"


# --- Interfaces -------------------------------------------------------------------------------


def test_the_capability_catalog_and_interfaces_describe_the_065_rules(seeded: Any) -> None:
    from beatneat.automation import api, mcp_server

    service = AutomationService.open(seeded.app_paths)
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    execute = catalog["library.full_auto.execute"]["summary"]
    for text in (
        "album_deferred",
        "proposed.not_written",
        "album_change_deferred_count",
        "artwork_choice_already_embedded",
        "independent-original-album",
    ):
        assert text in execute
    assert "include_linked_discogs" in catalog["artwork.discover"]["summary"]
    assert "include_linked_discogs" in catalog["artwork.discover_many"]["summary"]
    assert "reviewed_image_refetched" in catalog["artwork.embed.preview"]["summary"]
    for module in (api, mcp_server):
        source = Path(module.__file__).read_text(encoding="utf-8")
        for text in (
            "include_linked_discogs",
            "album_deferred",
            "artwork_choice_already_embedded",
            "reviewed_image_refetched",
        ):
            assert text in source, (module.__name__, text)
