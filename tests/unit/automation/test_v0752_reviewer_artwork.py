"""0.7.52: reviewer-chosen covers through artwork.embed and Full Auto.

Albums no provider describes (live bootleg shows such as "2004-08-15 Coventry, VT",
a "Test Tones" and a "Comedy" album under Various Artists) get the cover the reviewer names: a
local image file (a photo the taper put in the show folder) or a trusted provider's image URL.
The same plan, journals, verification (embedded bytes are the planned rendition), Undo and Plex
follow-up apply as to a discovered cover; a file changed after its preview is refused.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from PIL import Image

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.application.written_twin import _carried_cover
from beatneat.audio.media import (
    inspect_media,
    media_audio_payload_digest,
    read_media_embedded_front_cover,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.providers.artwork import ArtworkImageBytes, ArtworkImageClient
from beatneat.providers.artwork_policy import COVER_ART_ARCHIVE_IMAGE_POLICY
from beatneat.providers.http import HttpRequest, HttpResponse, RateLimiter
from beatneat.providers.reviewer_artwork import ReviewerArtworkError

_RELEASE = "0a1b2c3d-1111-4222-8333-444455556666"
_CAA_URL = f"https://coverartarchive.org/release/{_RELEASE}/12345.jpg"


# 0.7.83: a reviewed cover is at least reviewed_cover_min_pixels (300) on its short side.
def _image(fmt: str = "PNG", size: tuple[int, int] = (400, 300), color: str = "navy") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


class _NoDiscovery:
    """Discovery offers nothing (no provider describes a bootleg); fetching is a test error."""

    def __init__(self) -> None:
        self.discovered = 0

    def discover(self, *_args: object, **kwargs: object) -> ArtworkDiscovery:
        self.discovered += 1
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))

    def fetch_full_resolution(
        self, _discovery: ArtworkDiscovery, _candidate: ArtworkCandidate
    ) -> ArtworkImageBytes:
        raise AssertionError("A reviewer image file is read directly, never fetched.")


class _FakeTransport:
    def __init__(self, body: bytes, *, final_url: str | None = None) -> None:
        self.body = body
        self.final_url = final_url
        self.requests: list[str] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request.url)
        return HttpResponse(
            status=200,
            headers={"content-type": "image/jpeg"},
            body=self.body,
            final_url=self.final_url or request.url,
        )


def _url_service(transport: _FakeTransport) -> ArtworkDiscoveryService:
    """The real discovery service with the real Cover Art Archive image client (fake network)."""

    return ArtworkDiscoveryService(
        Mock(),
        None,
        provider_image_clients={
            "coverartarchive": ArtworkImageClient(
                transport=transport,
                rate_limiter=RateLimiter(requests_per_second=100.0),
                url_policy=COVER_ART_ARCHIVE_IMAGE_POLICY,
            )
        },
    )


@pytest.fixture
def seeded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0752")
    discovery = _NoDiscovery()
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: discovery
    )
    return seeded


def _open(seeded: Any, monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    service = AutomationService.open(seeded.app_paths)
    plex_calls: list[list[Path]] = []

    def plex_after_apply(paths: list[Path], **_kwargs: object) -> None:
        plex_calls.append(list(paths))

    monkeypatch.setattr(service, "_automatic_plex_after_apply", plex_after_apply)
    service.plex_calls = plex_calls  # type: ignore[attr-defined]
    return service


def _artwork_events(service: AutomationService, operation_id: str) -> list[Any]:
    return list(ArtworkTransactionEventStore(service.session_factory).list_events(operation_id))


def test_a_folder_photo_is_previewed_bound_embedded_verified_and_undone(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "sci2016-07-16.akg481.pic01.jpeg"
    photo.write_bytes(_image("JPEG", size=(96, 72)))
    original = seeded.source_path.read_bytes()
    service = _open(seeded, monkeypatch)
    try:
        preview = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, image_path=str(photo), scope="exact"
        )
        reviewer = preview["reviewer_image"]
        assert reviewer["kind"] == "image_path" and reviewer["path"] == str(photo)
        assert reviewer["sha256"] == hashlib.sha256(photo.read_bytes()).hexdigest()
        assert (reviewer["width"], reviewer["height"]) == (96, 72)
        assert preview["provider_key"] == "reviewer_file"
        assert (preview["scope"], preview["cohort_count"]) == ("exact", 1)

        receipt = service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_path=str(photo),
            confirmation_id=preview["confirmation_id"],
            scope="exact",
        )

        cover = read_media_embedded_front_cover(seeded.source_path)
        assert cover is not None
        # The embedded bytes are the planned rendition, the payload the preview reported.
        assert hashlib.sha256(cover.data).hexdigest() == preview["payload_sha256"]
        operation_id = receipt["operation_id"]
        events = _artwork_events(service, operation_id)
        assert events[-1].event_type == "COMMITTED"
        provenance = events[0].payload["artwork_provenance"]
        assert provenance["provider_key"] == "reviewer_file"
        assert provenance["expected_url"] == photo.as_uri()
        assert provenance["payload_sha256"] == preview["payload_sha256"]
        # The same Plex follow-up as every cover embed.
        assert [str(path) for path in service.plex_calls[-1]] == [  # type: ignore[attr-defined]
            str(seeded.source_path)
        ]

        service.undo_artwork(operation_id)
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_a_changed_image_file_is_refused_at_execute(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "show.png"
    photo.write_bytes(_image(color="navy"))
    original = seeded.source_path.read_bytes()
    service = _open(seeded, monkeypatch)
    try:
        preview = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, image_path=str(photo), scope="exact"
        )
        photo.write_bytes(_image(color="maroon"))

        with pytest.raises(ReviewerArtworkError, match="changed since it was reviewed"):
            service.execute_artwork_embed(
                seeded.source_path,
                seeded.candidate_id,
                image_path=str(photo),
                confirmation_id=preview["confirmation_id"],
                scope="exact",
            )
        assert seeded.source_path.read_bytes() == original
        # A confirmation never executes for another image, nor with another bound SHA-256.
        again = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, image_path=str(photo), scope="exact"
        )
        assert again["confirmation_id"] != preview["confirmation_id"]
        with pytest.raises(ValueError, match="does not match"):
            service.execute_artwork_embed(
                seeded.source_path,
                seeded.candidate_id,
                image_path=str(photo),
                sha256="0" * 64,
                confirmation_id=again["confirmation_id"],
                scope="exact",
            )
        with pytest.raises(ValueError, match="does not match"):
            service.execute_artwork_embed(
                seeded.source_path,
                seeded.candidate_id,
                image_path=str(seeded.media_directory / "other.png"),
                confirmation_id=again["confirmation_id"],
                scope="exact",
            )
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_bad_images_and_argument_combinations_are_refused_before_a_plan(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = seeded.media_directory / "not-a-photo.jpg"
    text.write_bytes(b"liner notes, not an image")
    photo = seeded.media_directory / "cover.png"
    photo.write_bytes(_image())
    original = seeded.source_path.read_bytes()
    service = _open(seeded, monkeypatch)
    arguments = {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}
    try:
        cases: list[tuple[dict[str, Any], str]] = [
            ({"image_path": str(text)}, "not a JPEG or PNG"),
            ({"image_path": "relative/cover.png"}, "must be absolute"),
            ({"image_path": str(photo), "sha256": "1" * 64}, "changed since it was reviewed"),
            ({"image_path": str(photo), "image_url": _CAA_URL}, "not both"),
            ({"image_path": str(photo), "provider_key": "coverartarchive"}, "takes no"),
            ({"image_url": _CAA_URL, "image_id": 7}, "takes no image_id"),
            ({"image_url": "https://example.com/cover.jpg"}, "trusted artwork host"),
            ({"provider_key": "coverartarchive", "image_id": 7, "sha256": "1" * 64}, "sha256"),
            ({"provider_key": "reviewer_file", "image_id": 7}, "previewed by its image_path"),
            ({}, "Name the cover"),
        ]
        for extra, message in cases:
            with pytest.raises(ValueError, match=message):
                service.invoke("artwork.embed.preview", {**arguments, **extra})
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_a_large_photo_is_embedded_as_the_maximum_dimension_rendition(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "stage.png"
    photo.write_bytes(_image("PNG", size=(1200, 800)))
    service = _open(seeded, monkeypatch)
    try:
        service.update_settings({"artwork_max_dimension": 300})
        preview = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, image_path=str(photo), scope="exact"
        )
        assert (preview["selected_width"], preview["selected_height"]) == (1200, 800)
        service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_path=str(photo),
            confirmation_id=preview["confirmation_id"],
            scope="exact",
        )
        cover = read_media_embedded_front_cover(seeded.source_path)
        assert cover is not None
        assert hashlib.sha256(cover.data).hexdigest() == preview["payload_sha256"]
        with Image.open(BytesIO(cover.data)) as embedded:
            assert max(embedded.size) == 300
    finally:
        service.close()


def test_the_cohort_scope_binds_the_same_album_files_for_one_photo(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "pic01.jpeg"
    photo.write_bytes(_image("JPEG"))
    service = _open(seeded, monkeypatch)
    try:
        cohort = service.invoke(
            "artwork.embed.preview",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "image_path": str(photo),
            },
        )
        exact = service.invoke(
            "artwork.embed.preview",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "image_path": str(photo),
                "scope": "exact",
            },
        )
        assert cohort["scope"] == "cohort" and exact["scope"] == "exact"
        assert cohort["confirmation_id"] != exact["confirmation_id"]
        assert cohort["reviewer_image"]["sha256"] == exact["reviewer_image"]["sha256"]
        receipt = service.invoke(
            "artwork.embed.execute",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "image_path": str(photo),
                "confirmation_id": cohort["confirmation_id"],
            },
        )
        assert receipt["cohort_count"] == cohort["cohort_count"]
    finally:
        service.close()


def test_a_trusted_provider_url_is_fetched_by_its_image_client(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _image("JPEG", size=(80, 80))
    transport = _FakeTransport(body)
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _url_service(transport),
    )
    service = _open(seeded, monkeypatch)
    try:
        preview = service.preview_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_url=_CAA_URL,
            sha256=hashlib.sha256(body).hexdigest(),
            scope="exact",
        )
        assert transport.requests == [_CAA_URL]
        reviewer = preview["reviewer_image"]
        assert reviewer["kind"] == "image_url" and reviewer["provider_key"] == "coverartarchive"
        assert reviewer["final_url"] == _CAA_URL
        assert reviewer["sha256"] == hashlib.sha256(body).hexdigest()
        receipt = service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_url=_CAA_URL,
            confirmation_id=preview["confirmation_id"],
            scope="exact",
        )
        # The plan's bytes are written; execute downloads nothing.
        assert transport.requests == [_CAA_URL]
        cover = read_media_embedded_front_cover(seeded.source_path)
        assert cover is not None
        assert hashlib.sha256(cover.data).hexdigest() == preview["payload_sha256"]
        provenance = _artwork_events(service, receipt["operation_id"])[0].payload[
            "artwork_provenance"
        ]
        assert (provenance["provider_key"], provenance["final_url"]) == (
            "coverartarchive",
            _CAA_URL,
        )
    finally:
        service.close()


def test_url_refusals_off_the_allow_list_and_wrong_downloads_write_nothing(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _image("JPEG")
    redirected = _FakeTransport(body, final_url="https://images.evil.example/cover.jpg")
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _url_service(redirected),
    )
    original = seeded.source_path.read_bytes()
    service = _open(seeded, monkeypatch)
    try:
        with pytest.raises(ValueError, match="trusted artwork host"):
            service.preview_artwork_embed(
                seeded.source_path,
                seeded.candidate_id,
                image_url="https://images.evil.example/cover.jpg",
            )
        assert redirected.requests == []
        with pytest.raises(ValueError, match="outside the provider allowlist"):
            service.preview_artwork_embed(
                seeded.source_path, seeded.candidate_id, image_url=_CAA_URL, scope="exact"
            )
        # The original and (the 0.7.31 archive fallback) its 1200 px thumbnail were asked for;
        # each answer ended off the allow-list and was refused.
        assert redirected.requests == [_CAA_URL, _CAA_URL.replace(".jpg", "-1200.jpg")]
        honest = _FakeTransport(body)
        monkeypatch.setattr(
            automation_module,
            "create_artwork_discovery_service",
            lambda *_a, **_k: _url_service(honest),
        )
        with pytest.raises(ValueError, match="does not match the reviewed artwork SHA-256"):
            service.preview_artwork_embed(
                seeded.source_path,
                seeded.candidate_id,
                image_url=_CAA_URL,
                sha256="2" * 64,
                scope="exact",
            )
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def _full_auto(
    service: AutomationService,
    seeded: Any,
    choice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    *,
    during_preparation: Any = None,
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )

    def prepare(_paths: object, **_kwargs: object) -> dict[str, Any]:
        if during_preparation is not None:
            during_preparation()
        return {}

    monkeypatch.setattr(service, "process_library", prepare)
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    path = seeded.source_path
    choices = {str(path): choice}
    preview = service.preview_full_auto([path], artwork_choices=choices)
    result = service.execute_full_auto(
        [path], confirmation_id=str(preview["confirmation_id"]), artwork_choices=choices
    )
    return {"preview": preview, "item": dict(result["items"][0])}


def _approve_show(service: AutomationService, seeded: Any) -> str:
    approved = service.approve_values(
        seeded.source_path,
        artist="Phish",
        album="2004-08-15 Coventry, VT",
        album_artist="Phish",
        evidence_note="Audience recording; taper's folder photo pic01.",
    )
    return str(approved["candidate_id"])


def test_full_auto_embeds_a_reviewer_image_file_bound_by_its_preview(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "sci2016-07-16.akg481.pic01.jpeg"
    photo.write_bytes(_image("JPEG", size=(310, 310)))
    digest = hashlib.sha256(photo.read_bytes()).hexdigest()
    service = _open(seeded, monkeypatch)
    try:
        _approve_show(service, seeded)
        run = _full_auto(service, seeded, {"image_path": str(photo)}, monkeypatch)
    finally:
        service.close()

    preview_choices = run["preview"]["preview"]["artwork_choices"]
    assert preview_choices[0]["image_path"] == str(photo)
    assert preview_choices[0]["image_sha256"] == digest
    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    # An MP3 with tag changes gets its cover in the metadata transaction (0.7.17 single rewrite).
    assert item["artwork_committed_with_metadata"] is True
    assert item["artwork_choice"] == "reviewed"
    assert item["artwork_choice_source"] == "image_path"
    assert item["artwork_choice_image"]["path"] == str(photo)
    target = Path(item.get("target_path") or seeded.source_path)
    cover = read_media_embedded_front_cover(target)
    assert cover is not None
    with Image.open(BytesIO(cover.data)) as embedded:
        assert embedded.size == (310, 310)
    assert inspect_media(target).metadata.album == "2004-08-15 Coventry, VT"


def test_full_auto_refuses_an_image_file_changed_after_its_preview(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "pic01.png"
    photo.write_bytes(_image(color="navy"))
    service = _open(seeded, monkeypatch)
    try:
        _approve_show(service, seeded)
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        choices = {str(seeded.source_path): {"image_path": str(photo)}}
        preview = service.preview_full_auto([seeded.source_path], artwork_choices=choices)
        photo.write_bytes(_image(color="maroon"))
        before = seeded.source_path.read_bytes()
        with pytest.raises(ValueError, match="chosen image file"):
            service.execute_full_auto(
                [seeded.source_path],
                confirmation_id=str(preview["confirmation_id"]),
                artwork_choices=choices,
            )
        assert seeded.source_path.read_bytes() == before
    finally:
        service.close()


def test_full_auto_keeps_the_cover_when_the_image_changes_before_its_write(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "pic01.png"
    photo.write_bytes(_image(color="navy"))
    service = _open(seeded, monkeypatch)
    try:
        _approve_show(service, seeded)
        run = _full_auto(
            service,
            seeded,
            {"image_path": str(photo)},
            monkeypatch,
            during_preparation=lambda: photo.write_bytes(_image(color="maroon")),
        )
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert item["artwork_retry_required"] is True
    assert any("changed since it was reviewed" in warning for warning in item["warnings"])
    # A reviewer's image that is unavailable is not a provider failure: the album is written.
    assert not item.get("album_change_deferred")
    target = Path(item.get("target_path") or seeded.source_path)
    assert inspect_media(target).metadata.album == "2004-08-15 Coventry, VT"


def test_full_auto_refuses_an_image_changed_between_its_plan_and_the_write(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The single rewrite (and the two-step fallback) re-check the file right before writing."""

    photo = seeded.media_directory / "pic01.png"
    photo.write_bytes(_image(color="navy"))
    cover_before = read_media_embedded_front_cover(seeded.source_path)
    service = _open(seeded, monkeypatch)

    def edit_photo_before_the_write(_source: Path) -> None:
        photo.write_bytes(_image(color="maroon"))
        return None

    monkeypatch.setattr(
        service, "_full_auto_repair_truncated_frame_before_write", edit_photo_before_the_write
    )
    try:
        _approve_show(service, seeded)
        run = _full_auto(service, seeded, {"image_path": str(photo)}, monkeypatch)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is False
    assert "changed since it was reviewed" in item["single_rewrite_fallback"]
    assert any("changed since it was reviewed" in warning for warning in item["warnings"])
    target = Path(item.get("target_path") or seeded.source_path)
    cover_after = read_media_embedded_front_cover(target)
    assert (None if cover_after is None else cover_after.data) == (
        None if cover_before is None else cover_before.data
    )
    assert inspect_media(target).metadata.album == "2004-08-15 Coventry, VT"


def test_full_auto_embeds_a_reviewer_url_through_the_provider_client(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _image("JPEG", size=(330, 330))
    transport = _FakeTransport(body)
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _url_service(transport),
    )
    service = _open(seeded, monkeypatch)
    try:
        _approve_show(service, seeded)
        run = _full_auto(
            service,
            seeded,
            {"image_url": _CAA_URL, "sha256": hashlib.sha256(body).hexdigest()},
            monkeypatch,
        )
    finally:
        service.close()

    assert run["preview"]["preview"]["artwork_choices"][0]["provider_key"] == "coverartarchive"
    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert item["artwork_choice_source"] == "image_url"
    assert transport.requests == [_CAA_URL]


@pytest.mark.parametrize(
    ("choice", "message"),
    [
        ({"image_path": "relative.png"}, "must be absolute"),
        ({"image_path": "{missing}"}, "cannot be read"),
        ({"image_path": "{photo}", "provider_key": "coverartarchive"}, "takes only image_path"),
        ({"image_url": "https://example.com/a.jpg"}, "trusted artwork host"),
        ({"image_url": _CAA_URL, "keep": True}, "takes only image_url"),
    ],
)
def test_full_auto_preview_refuses_unusable_reviewer_images(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, choice: dict[str, Any], message: str
) -> None:
    photo = seeded.media_directory / "photo.png"
    photo.write_bytes(_image())
    missing = seeded.media_directory / "missing.png"
    resolved = {
        key: value.format(photo=photo, missing=missing) if isinstance(value, str) else value
        for key, value in choice.items()
    }
    service = _open(seeded, monkeypatch)
    try:
        with pytest.raises(ValueError, match=message):
            service.preview_full_auto(
                [seeded.source_path], artwork_choices={str(seeded.source_path): resolved}
            )
    finally:
        service.close()


def test_a_twin_cover_from_a_reviewer_file_is_named_not_carried() -> None:
    cover, note = _carried_cover(
        {
            "provider_key": "reviewer_file",
            "provider_name": "Reviewer image file",
            "candidate_id": "17",
            "expected_url": "file:///C:/Shows/pic01.jpeg",
            "final_url": "file:///C:/Shows/pic01.jpeg",
            "payload_sha256": "0" * 64,
        }
    )
    assert cover is None
    assert note is not None and "reviewer-chosen image file" in note and "image_path" in note


@pytest.mark.allow_loopback
def test_http_mcp_and_generic_invoke_forward_reviewer_images() -> None:
    service = Mock(spec=AutomationService)
    service.preview_artwork_embed.return_value = {"reviewer_image": {"kind": "image_path"}}
    service.execute_artwork_embed.return_value = {"cohort_count": 1}
    service.invoke.return_value = {"reviewer_image": {"kind": "image_url"}}
    base = {"path": "track.mp3", "candidate_id": "candidate"}
    by_path = {**base, "image_path": "C:/Shows/pic01.jpeg", "sha256": "a" * 64}
    by_url = {**base, "image_url": _CAA_URL}
    client = TestClient(create_api_app(service, api_token="test-token"))
    headers = {"Authorization": "Bearer test-token"}

    response = client.post("/v1/artwork/embed/preview", json=by_path, headers=headers)
    assert response.status_code == 200
    kwargs = service.preview_artwork_embed.call_args.kwargs
    assert (kwargs["image_path"], kwargs["sha256"], kwargs["image_id"]) == (
        "C:/Shows/pic01.jpeg",
        "a" * 64,
        None,
    )
    response = client.post(
        "/v1/artwork/embed/execute",
        json={**by_url, "confirmation_id": "confirm", "scope": "exact"},
        headers=headers,
    )
    assert response.status_code == 200
    kwargs = service.execute_artwork_embed.call_args.kwargs
    assert (kwargs["image_url"], kwargs["confirmation_id"], kwargs["scope"]) == (
        _CAA_URL,
        "confirm",
        "exact",
    )
    assert client.post("/v1/artwork/embed/preview", json=base, headers=headers).status_code == 400
    assert (
        client.post("/v1/artwork/embed/execute", json=by_path, headers=headers).status_code == 400
    )
    service.preview_artwork_embed.side_effect = ValueError("image_url is not trusted")
    refused = client.post("/v1/artwork/embed/preview", json=by_url, headers=headers)
    assert (refused.status_code, refused.json()["detail"]) == (400, "image_url is not trusted")
    service.preview_artwork_embed.side_effect = None
    operation = client.post(
        "/v1/operations/artwork.embed.preview", json={"arguments": by_url}, headers=headers
    )
    assert operation.status_code == 200
    assert service.invoke.call_args.args == ("artwork.embed.preview", by_url)
    schema = client.get("/openapi.json").json()["components"]["schemas"]["ArtworkRequest"]
    assert {"image_path", "image_url", "sha256"} <= set(schema["properties"])

    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as mcp:
            await mcp.call_tool("artwork_embed_preview", by_path)
            await mcp.call_tool("artwork_embed_execute", {**by_url, "confirmation_id": "confirm"})

    asyncio.run(exercise())
    assert service.preview_artwork_embed.call_args.kwargs["image_path"] == "C:/Shows/pic01.jpeg"
    assert service.execute_artwork_embed.call_args.kwargs["image_url"] == _CAA_URL


def test_the_capability_catalog_names_reviewer_images(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _open(seeded, monkeypatch)
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    assert "image_path" in catalog["artwork.embed.preview"]["summary"]
    assert "image_url" in catalog["artwork.embed.preview"]["summary"]
    assert "image_path" in catalog["artwork.embed.execute"]["summary"]
    assert "image_path" in catalog["library.full_auto.preview"]["summary"]
    assert "image_path" in catalog["library.full_auto.execute"]["summary"]


def test_audio_is_unchanged_by_a_reviewer_cover(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "cover.png"
    photo.write_bytes(_image())
    audio = media_audio_payload_digest(seeded.source_path)
    service = _open(seeded, monkeypatch)
    try:
        preview = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, image_path=str(photo), scope="exact"
        )
        service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_path=str(photo),
            confirmation_id=preview["confirmation_id"],
            scope="exact",
        )
    finally:
        service.close()
    assert media_audio_payload_digest(seeded.source_path) == audio


def test_an_image_file_needs_no_provider_or_online_lookups(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def offline(*_args: object, **_kwargs: object) -> None:
        raise ValueError("Online provider lookups are disabled in Settings.")

    monkeypatch.setattr(automation_module, "create_artwork_discovery_service", offline)
    photo = seeded.media_directory / "Comedy.png"
    photo.write_bytes(_image())
    service = _open(seeded, monkeypatch)
    try:
        service.update_settings({"online_lookup_enabled": False})
        preview = service.preview_artwork_embed(
            seeded.source_path, seeded.candidate_id, image_path=str(photo), scope="exact"
        )
        service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_path=str(photo),
            confirmation_id=preview["confirmation_id"],
            scope="exact",
        )
        with pytest.raises(ValueError, match="Online provider lookups are disabled"):
            service.preview_artwork_embed(
                seeded.source_path, seeded.candidate_id, image_url=_CAA_URL, scope="exact"
            )
    finally:
        service.close()
    cover = read_media_embedded_front_cover(seeded.source_path)
    assert cover is not None and hashlib.sha256(cover.data).hexdigest() == preview["payload_sha256"]


def test_the_cli_previews_a_reviewer_image_through_the_shared_operation(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    photo = seeded.media_directory / "Test Tones.png"
    photo.write_bytes(_image())
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    arguments = {
        "path": str(seeded.source_path),
        "candidate_id": seeded.candidate_id,
        "image_path": str(photo),
        "scope": "exact",
    }

    assert (
        main(["automation", "call", "artwork.embed.preview", "--input", json.dumps(arguments)]) == 0
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload["reviewer_image"]["path"] == str(photo)
    assert payload["reviewer_image"]["sha256"] == hashlib.sha256(photo.read_bytes()).hexdigest()
    assert payload["provider_key"] == "reviewer_file"


def test_execute_may_name_the_returned_provider_key_and_image_id(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seeded.media_directory / "pic01.png"
    photo.write_bytes(_image())
    service = _open(seeded, monkeypatch)
    try:
        preview = service.invoke(
            "artwork.embed.preview",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "image_path": str(photo),
                "scope": "exact",
            },
        )
        photo.write_bytes(_image(color="maroon"))
        arguments = {
            "path": str(seeded.source_path),
            "candidate_id": seeded.candidate_id,
            "provider_key": preview["provider_key"],
            "image_id": preview["image_id"],
            "confirmation_id": preview["confirmation_id"],
            "scope": "exact",
        }
        # Named by its ids, the plan is still bound to the file's content.
        with pytest.raises(ValueError, match="changed since it was reviewed"):
            service.invoke("artwork.embed.execute", arguments)
        photo.write_bytes(_image())
        again = service.invoke(
            "artwork.embed.preview",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "image_path": str(photo),
                "scope": "exact",
            },
        )
        receipt = service.invoke(
            "artwork.embed.execute", {**arguments, "confirmation_id": again["confirmation_id"]}
        )
        assert receipt["cohort_count"] == 1
    finally:
        service.close()


def test_full_auto_embeds_a_reviewer_file_in_a_flac_through_the_two_step_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0752-flac", media_format="flac")
    discovery = _NoDiscovery()
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: discovery
    )
    photo = seeded.media_directory / "Test Tones.png"
    photo.write_bytes(_image(size=(350, 350)))
    service = _open(seeded, monkeypatch)
    try:
        service.approve_values(
            seeded.source_path,
            album="Test Tones",
            album_artist="Various Artists",
            evidence_note="Calibration tones; no commercial release.",
        )
        run = _full_auto(service, seeded, {"image_path": str(photo)}, monkeypatch)
    finally:
        service.close()

    item = run["item"]
    assert item["artwork_embedded"] is True, item["warnings"]
    assert not item.get("artwork_committed_with_metadata")
    assert item["artwork_operation_ids"]
    target = Path(item.get("target_path") or seeded.source_path)
    cover = read_media_embedded_front_cover(target)
    assert cover is not None
    with Image.open(BytesIO(cover.data)) as embedded:
        assert embedded.size == (350, 350)
    assert discovery.discovered == 0
