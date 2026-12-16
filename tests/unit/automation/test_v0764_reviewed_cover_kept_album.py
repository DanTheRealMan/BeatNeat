"""0.7.64: a reviewed Full Auto cover is embedded on a kept album, and is never dropped silently.

Example: "B.W. Stevenson - My Maria.mp3" was already tagged album "My Maria" but
carried a generic compilation sleeve (a Billboard series logo). Full Auto received
``artwork_choices`` = {provider_key deezer, image_id, image_url, sha256} for it, wrote the tags
and reported ``artwork_embedded: false``, ``proposed.artwork: null``, no warning and no
attention: the cover was embedded only when the file had none, its album changed or a written
twin's cover applied. The wrong cover stayed. A reviewed cover now replaces the current one on a
kept album too, and an ``artwork_choices`` entry Full Auto does not embed is reported
(``artwork_choice_not_applied``) and counted.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.automation.service import AutomationService, _FullAutoExpectedOutcome
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.providers.artwork import ArtworkImageBytes, ArtworkImageClient
from beatneat.providers.artwork_policy import DEEZER_IMAGE_POLICY
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.http import HttpRequest, HttpResponse, RateLimiter

_RELEASE = "87654321-4321-4321-8321-cba987654321"
_CAA_URL = f"https://coverartarchive.org/release/{_RELEASE}/7.jpg"
# The reviewed choice's shape: a Deezer cover with its reviewed rendition's URL and SHA-256.
_DEEZER_URL = "https://cdn-images.dzcdn.net/images/cover/0f4c1e7a2b/1000x1000-000000-80-0-0.jpg"
# The file's own album; the synthetic research proposes another one.
_KEPT_ALBUM = "Synthetic Source Album"


# 0.7.83: at least reviewed_cover_min_pixels (300) a side, as a reviewed cover must be.
_SIDE = 320


def _png(color: str, size: int = _SIDE) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (size, size), color).save(buffer, format="PNG")
    return buffer.getvalue()


_REVIEWED = _png("navy")


def _image(image_id: int, url: str, provider_key: str = "coverartarchive") -> CoverArtImage:
    return CoverArtImage(
        image_id=image_id,
        image_url=url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
        provider_key=provider_key,  # type: ignore[arg-type]
    )


class _Artwork:
    """Offers the given images to every candidate; serves ``served`` for any fetched one."""

    def __init__(
        self,
        offered: tuple[CoverArtImage, ...] = (),
        *,
        served: bytes = _REVIEWED,
        fail_fetch: bool = False,
    ) -> None:
        self.offered = offered
        self.served = served
        self.fail_fetch = fail_fetch
        self.fetched: list[str] = []

    def discover(self, _release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(
            release=None,
            candidates=tuple(
                ArtworkCandidate(image=image, thumbnail=None) for image in self.offered
            ),
            context_id=str(kwargs["context_id"]),
        )

    def fetch_full_resolution(
        self, discovery: ArtworkDiscovery, candidate: ArtworkCandidate
    ) -> ArtworkImageBytes:
        # Exactly like the real service: only an image of the validated discovery is fetched.
        assert candidate in discovery.candidates
        self.fetched.append(candidate.image.image_url)
        if self.fail_fetch:
            raise RuntimeError("Artwork provider answered HTTP 503.")
        return ArtworkImageBytes(
            url=candidate.image.image_url,
            content_type="image/png",
            data=self.served,
            width=_SIDE,
            height=_SIDE,
            final_url=candidate.image.image_url,
        )


def _use_artwork(monkeypatch: pytest.MonkeyPatch, artwork: object) -> None:
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: artwork
    )


def _enable(service: AutomationService, backup_directory: Path, **extra: Any) -> None:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(backup_directory),
            **extra,
        }
    )


def _full_auto(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    choice: dict[str, Any] | None,
    **settings: Any,
) -> dict[str, Any]:
    _enable(service, seeded.backup_directory, **settings)
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    path = seeded.source_path
    options: dict[str, Any] = {} if choice is None else {"artwork_choices": {str(path): choice}}
    preview = service.preview_full_auto([path], **options)
    events: list[dict[str, Any]] = []
    result = service.execute_full_auto(
        [path],
        confirmation_id=str(preview["confirmation_id"]),
        event_callback=events.append,
        **options,
    )
    return {"preview": preview, "result": result, "item": result["items"][0], "events": events}


def _approve_kept_album(service: AutomationService, seeded: Any, *, retitle: bool) -> None:
    """A manual approval that keeps the file's album ("no-change" row, or a title fix)."""

    service.approve_values(
        seeded.source_path,
        **({"title": "Synthetic Verified Title"} if retitle else {"album": _KEPT_ALBUM}),
        evidence_note="The album is right; only the cover is a compilation sleeve.",
    )


def _cover(item: dict[str, Any], seeded: Any) -> bytes | None:
    target = Path(item.get("target_path") or seeded.source_path)
    cover = read_media_embedded_front_cover(target)
    return None if cover is None else cover.data


def _is_reviewed_cover(data: bytes | None) -> bool:
    if data is None:
        return False
    with Image.open(BytesIO(data)) as embedded:
        return embedded.size == (_SIDE, _SIDE) and embedded.convert("RGB").getpixel((5, 5)) == (
            0,
            0,
            128,
        )


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0764")
    assert inspect_media(seeded.source_path).metadata.album == _KEPT_ALBUM
    assert read_media_embedded_front_cover(seeded.source_path) is not None
    return seeded


# --- The fix: the reviewed cover replaces the current cover on a kept album ------------------


@pytest.mark.parametrize("retitle", [False, True], ids=["no_change_row", "title_fix"])
def test_a_reviewed_discovery_cover_replaces_the_current_cover_on_a_kept_album(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, retitle: bool
) -> None:
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=retitle)
        run = _full_auto(
            service, seeded, monkeypatch, {"provider_key": "coverartarchive", "image_id": 7}
        )
    finally:
        service.close()

    item, result = run["item"], run["result"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["outcome"] == "applied"
    assert item["artwork_choice"] == "reviewed"
    assert item["artwork_choice_replaced_current"] is True
    assert item["proposed"]["artwork"]["label"] == "Reviewed cover"
    assert item["proposed"]["artwork"]["provider"] == "coverartarchive"
    if retitle:
        # An MP3 with tag changes gets the cover in its metadata transaction (0.7.17).
        assert item["artwork_committed_with_metadata"] is True
    else:
        assert item["artwork_operation_ids"], item
    assert "artwork_choice_not_applied" not in item
    assert result["artwork_choice_not_applied_count"] == 0
    assert result["artwork_choice_not_applied_paths"] == []
    assert result["artwork_choice_replaced_current_count"] == 1
    assert result["artwork_embedded_count"] == 1
    embedded = _cover(item, seeded)
    assert embedded != old.data
    assert _is_reviewed_cover(embedded)
    target = Path(item.get("target_path") or seeded.source_path)
    assert inspect_media(target).metadata.album == _KEPT_ALBUM


def test_a_reviewed_url_cover_replaces_the_current_cover_on_a_kept_album(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewed choice: no discovery offers it; its reviewed URL and SHA-256 are used."""

    artwork = _Artwork(())
    _use_artwork(monkeypatch, artwork)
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
                "sha256": hashlib.sha256(_REVIEWED).hexdigest(),
            },
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    # 0.7.96 part C (store_first): the plan stored the checked bytes; the write reads them.
    assert item["artwork_choice_source"] == "reviewed_cover_store"
    assert item["artwork_choice_replaced_current"] is True
    assert item["proposed"]["artwork"]["provider"] == "deezer"
    assert artwork.fetched == [_DEEZER_URL]
    assert _is_reviewed_cover(_cover(item, seeded))
    assert run["result"]["artwork_choice_not_applied_count"] == 0


class _FakeTransport:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.requests: list[str] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request.url)
        return HttpResponse(
            status=200, headers={"content-type": "image/png"}, body=self.body, final_url=request.url
        )


def test_a_reviewer_image_url_replaces_the_current_cover_on_a_kept_album(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reviewer-chosen {image_url, sha256} (0.7.52), fetched by the provider's image client."""

    transport = _FakeTransport(_REVIEWED)
    _use_artwork(
        monkeypatch,
        ArtworkDiscoveryService(
            Mock(),
            None,
            provider_image_clients={
                "deezer": ArtworkImageClient(
                    transport=transport,
                    rate_limiter=RateLimiter(requests_per_second=100.0),
                    url_policy=DEEZER_IMAGE_POLICY,
                )
            },
        ),
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=False)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {"image_url": _DEEZER_URL, "sha256": hashlib.sha256(_REVIEWED).hexdigest()},
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_choice_source"] == "image_url"
    assert item["artwork_choice_replaced_current"] is True
    assert transport.requests == [_DEEZER_URL]
    assert _is_reviewed_cover(_cover(item, seeded))


def test_a_reviewer_image_file_replaces_the_current_cover_on_a_kept_album(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "cover.png"
    photo.write_bytes(_REVIEWED)
    _use_artwork(monkeypatch, _Artwork(()))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=False)
        run = _full_auto(service, seeded, monkeypatch, {"image_path": str(photo)})
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_choice_source"] == "image_path"
    assert item["proposed"]["artwork"]["label"] == "Reviewer-chosen image"
    assert _is_reviewed_cover(_cover(item, seeded))


def test_preview_and_apply_agree_on_the_reviewed_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The preview binds the reviewed cover; the execute embeds exactly that one."""

    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL), _image(8, _CAA_URL[:-5] + "8.jpg"))))
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=False)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": _CAA_URL,
                "sha256": hashlib.sha256(_REVIEWED).hexdigest(),
            },
        )
        artwork_events = list(
            ArtworkTransactionEventStore(service.session_factory).list_events(
                run["item"]["artwork_operation_ids"][0]
            )
        )
        unchosen = service.preview_full_auto([seeded.source_path])
    finally:
        service.close()

    # The preview says that the reviewed cover replaces the current one; without choices the
    # warning and the confirmation ID are what they were.
    assert "1 reviewed cover(s) from artwork_choices" in run["preview"]["warning"]
    assert "also on a kept album" in run["preview"]["warning"]
    assert "artwork_choices" not in unchosen["warning"]
    assert "artwork_choices" not in unchosen["preview"]
    assert unchosen["preview_id"] != run["preview"]["preview_id"]
    bound = run["preview"]["preview"]["artwork_choices"]
    assert bound == [
        {
            "path": str(seeded.source_path),
            "provider_key": "coverartarchive",
            "image_id": 7,
            "image_url": _CAA_URL,
            "sha256": hashlib.sha256(_REVIEWED).hexdigest(),
        }
    ]
    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    selected = next(event for event in run["events"] if event["event"] == "artwork_selected")
    assert selected["provider"] == "coverartarchive"
    provenance = artwork_events[0].payload["artwork_provenance"]
    assert (provenance["provider_key"], provenance["candidate_id"]) == ("coverartarchive", "7")
    assert provenance["expected_url"] == _CAA_URL
    assert provenance["payload_sha256"] == hashlib.sha256(_cover(item, seeded) or b"").hexdigest()


# --- Unchanged behaviour ------------------------------------------------------------------


def test_without_a_choice_a_kept_album_keeps_its_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    artwork = _Artwork((_image(7, _CAA_URL),))
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(service, seeded, monkeypatch, None)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["outcome"] == "applied"
    assert artwork.fetched == []
    assert _cover(item, seeded) == old.data
    assert "artwork_choice_not_applied" not in item
    assert "artwork_choice_replaced_current" not in item
    assert run["result"]["artwork_choice_not_applied_count"] == 0
    assert run["result"]["artwork_choice_replaced_current_count"] == 0


def test_keep_current_keeps_the_cover(seeded: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    artwork = _Artwork((_image(7, _CAA_URL),))
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        run = _full_auto(service, seeded, monkeypatch, {"keep_current": True})
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert artwork.fetched == []
    assert _cover(item, seeded) == old.data
    # Keeping the cover is the reviewer's choice applied, not a choice left unapplied.
    assert "artwork_choice_not_applied" not in item
    assert item["requires_attention"] is False
    assert run["result"]["artwork_choice_not_applied_count"] == 0


def test_keep_current_on_an_album_change_keeps_the_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Another Album", evidence_note="The single, 2002."
        )
        run = _full_auto(service, seeded, monkeypatch, {"keep_current": True})
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_kept_by_review"] is True
    assert item["artwork_embedded"] is False
    assert _cover(item, seeded) == old.data
    assert "artwork_choice_not_applied" not in item
    assert run["result"]["artwork_choice_not_applied_count"] == 0


# --- Never silent: every choice Full Auto does not embed is reported and counted -------------


def _force_release_preserved(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    original = service._full_auto_review_selection

    def preserved(source: Path) -> tuple[Any, bool]:
        review_item, _preserved = original(source)
        return review_item, True

    monkeypatch.setattr(service, "_full_auto_review_selection", preserved)


def _hold(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    def held(_source: Path) -> tuple[Any, bool]:
        raise _FullAutoExpectedOutcome(
            outcome="manual_release_review",
            requires_attention=True,
            message="The strongest remaining identity is explicitly marked for human review.",
        )

    monkeypatch.setattr(service, "_full_auto_review_selection", held)


def _fail(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    def failed(_source: Path) -> tuple[Any, bool]:
        raise RuntimeError("The Review projection could not be read.")

    monkeypatch.setattr(service, "_full_auto_review_selection", failed)


_CAA_7 = {"provider_key": "coverartarchive", "image_id": 7}


@pytest.mark.parametrize(
    ("case", "choice", "artwork", "reason", "message"),
    [
        (
            "release_preserved",
            _CAA_7,
            _Artwork((_image(7, _CAA_URL),)),
            "release_preserved",
            "held the release fields",
        ),
        (
            "not_offered",
            {"provider_key": "coverartarchive", "image_id": 99},
            _Artwork((_image(7, _CAA_URL),)),
            "reviewed_choice_unavailable",
            "could not be found",
        ),
        (
            "stale_image",
            {
                "provider_key": "coverartarchive",
                "image_id": 7,
                "image_url": _CAA_URL,
                "sha256": hashlib.sha256(_png("maroon")).hexdigest(),
            },
            _Artwork(()),
            "reviewed_image_mismatch",
            "SHA-256",
        ),
        (
            "web_policy",
            {"provider_key": "brave", "image_id": 5},
            _Artwork((_image(5, "https://images.example/cover.jpg", "brave"),)),
            "provider_not_allowed",
            "Web fallback policy",
        ),
        (
            "provider_failure",
            _CAA_7,
            _Artwork((_image(7, _CAA_URL),), fail_fetch=True),
            "provider_error",
            "failed",
        ),
        ("held", _CAA_7, _Artwork((_image(7, _CAA_URL),)), "track_held", "manual_release_review"),
        ("failed", _CAA_7, _Artwork((_image(7, _CAA_URL),)), "track_failed", "error"),
    ],
)
def test_a_choice_that_is_not_embedded_is_reported_and_counted(
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    choice: dict[str, Any],
    artwork: _Artwork,
    reason: str,
    message: str,
) -> None:
    old = read_media_embedded_front_cover(seeded.source_path)
    assert old is not None
    _use_artwork(monkeypatch, artwork)
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=True)
        if case == "release_preserved":
            _force_release_preserved(service, monkeypatch)
        elif case == "held":
            _hold(service, monkeypatch)
        elif case == "failed":
            _fail(service, monkeypatch)
        # 0.7.65 (C8): a held track gets its reviewed cover unless the setting is off.
        settings = {"full_auto_reviewed_cover_on_held_tracks": False} if case == "held" else {}
        run = _full_auto(service, seeded, monkeypatch, choice, **settings)
    finally:
        service.close()

    item, result = run["item"], run["result"]
    assert item["artwork_embedded"] is False
    assert item["artwork_choice_not_applied"] is True
    assert item["artwork_choice_not_applied_reason"] == reason
    text = item["artwork_choice_not_applied_message"]
    assert text.startswith("The reviewed cover from artwork_choices")
    assert message in text
    assert text in item["warnings"]
    assert item["requires_attention"] is True
    assert result["artwork_choice_not_applied_count"] == 1
    assert result["artwork_choice_not_applied_paths"] == [str(seeded.source_path)]
    assert result["attention_count"] >= 1
    assert "artwork_choice_replaced_current" not in item
    event = next(event for event in run["events"] if event["event"] == "artwork_choice_not_applied")
    assert (event["path"], event["reason"], event["requires_attention"]) == (
        str(seeded.source_path),
        reason,
        True,
    )
    completed = next(event for event in run["events"] if event["event"] == "batch_completed")
    assert completed["artwork_choice_not_applied_count"] == 1
    # The current cover is never removed or replaced by anything else.
    assert _cover(item, seeded) == old.data


def test_an_album_change_whose_reviewed_cover_is_unavailable_is_reported_twice(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 0.7.19 stale-cover report and the 0.7.64 choice report describe the same write."""

    _use_artwork(monkeypatch, _Artwork(()))
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Another Album", evidence_note="The single, 2002."
        )
        run = _full_auto(
            service, seeded, monkeypatch, {"provider_key": "coverartarchive", "image_id": 99}
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_stale_reason"] == "reviewed_choice_unavailable"
    assert item["artwork_choice_not_applied_reason"] == "reviewed_choice_unavailable"
    assert run["result"]["artwork_stale_count"] == 1
    assert run["result"]["artwork_choice_not_applied_count"] == 1


def test_a_choice_keeps_its_track_off_the_trusted_local_fast_path(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The trusted-local Plex fast path never writes a cover, so a choice takes the full path."""

    _use_artwork(monkeypatch, _Artwork((_image(7, _CAA_URL),)))
    monkeypatch.setattr(
        automation_module,
        "_full_auto_can_use_trusted_local_plex_fast_path",
        lambda _record, _candidate: True,
    )
    monkeypatch.setattr(
        automation_module, "_full_auto_local_tags_are_complete_for_fast_path", lambda _record: True
    )
    monkeypatch.setattr(
        automation_module, "_full_auto_integrity_audit_is_current", lambda _record: True
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_kept_album(service, seeded, retitle=False)
        _enable(
            service,
            seeded.backup_directory,
            plex_enabled=True,
            plex_sync_mode="automatic",
        )
        monkeypatch.setattr(
            service,
            "_automatic_plex_after_apply",
            lambda paths, **_kwargs: {
                "status": "accepted",
                "track_count": len(paths),
                "verification": {
                    "items": [
                        {"source_path": str(path.absolute()), "status": "synchronized"}
                        for path in paths
                    ]
                },
            },
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
        monkeypatch.setattr(service, "_delayed_plex_rechecks", lambda **_kwargs: (None, None, {}))
        path = seeded.source_path
        choices = {str(path): _CAA_7}
        preview = service.preview_full_auto([path], artwork_choices=choices)
        result = service.execute_full_auto(
            [path], confirmation_id=str(preview["confirmation_id"]), artwork_choices=choices
        )
        unchosen_preview = service.preview_full_auto([path])
        assert unchosen_preview["preview_id"] != preview["preview_id"]
    finally:
        service.close()

    item = result["items"][0]
    assert result["trusted_local_plex_fast_path_count"] == 0
    assert item.get("preparation_mode") != "trusted_local_plex_fast_path"
    assert item["artwork_embedded"] is True, item["warnings"]
    assert result["artwork_choice_not_applied_count"] == 0


# --- Interfaces -----------------------------------------------------------------------------


def test_the_capability_catalog_and_interfaces_describe_the_rule(seeded: Any) -> None:
    from beatneat.automation import api, mcp_server

    service = AutomationService.open(seeded.app_paths)
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    execute = catalog["library.full_auto.execute"]["summary"]
    preview = catalog["library.full_auto.preview"]["summary"]
    for text in (execute, preview):
        assert "kept album" in text
    assert "artwork_choice_not_applied" in execute
    assert "artwork_choice_not_applied_count" in execute
    mcp_source = Path(mcp_server.__file__).read_text(encoding="utf-8")
    api_source = Path(api.__file__).read_text(encoding="utf-8")
    assert "artwork_choice_not_applied" in mcp_source
    assert "artwork_choice_not_applied" in api_source
