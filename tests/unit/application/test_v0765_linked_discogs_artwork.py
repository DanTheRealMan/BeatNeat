"""0.7.65: artwork discovery asks the linked Discogs release for its images on request.

A pre-LP single without a picture sleeve has only a label scan, usually on Discogs, and
MusicBrainz links the release there. Discovery asked the linked Discogs release only when it
found fewer than three covers of the act, so store graphics (Deezer, Apple) met the threshold
and the scan was never offered (Billy Bland "Let the Little Girl Dance": MusicBrainz release
90be3fd7, Discogs 8160036). ``include_linked_discogs`` (``artwork.discover`` and
``artwork.discover_many``; default the setting ``artwork_include_linked_discogs``, off) always
asks. Fake gateways only; no network.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery, ArtworkDiscoveryService
from beatneat.application.provider_runtime import create_artwork_discovery_service
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease

_RELEASE = "90be3fd7-0b2c-4b5e-9a5d-8e1b2f4c6d10"
_LABEL_SCAN = CoverArtImage(
    image_id=816003601,
    image_url="https://i.discogs.com/signed/rs:fit/h:600/label.jpeg",
    thumbnail_urls=(),
    types=("Primary",),
    front=False,
    back=False,
    approved=True,
    comment="Billy Bland · Let the Little Girl Dance (Old Town 1076)",
    provider_key="discogs",
    provider_name="Discogs",
    provider_url="https://www.discogs.com/release/8160036",
)


def _store_graphic(image_id: int, provider_key: str) -> CoverArtImage:
    return CoverArtImage(
        image_id=image_id,
        image_url=f"https://cdn-images.dzcdn.net/images/cover/{image_id:032x}/1000x1000-000000-80-0-0.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Billy Bland · Let the Little Girl Dance",
        provider_key=provider_key,  # type: ignore[arg-type]
        provider_name="Deezer album",
    )


class _Archive:
    def release(self, requested_release_id: str) -> CoverArtRelease:
        return CoverArtRelease(
            release_id=requested_release_id,
            images=(),
            retrieved_at=datetime(2026, 10, 10, tzinfo=UTC),
            from_cache=False,
        )


class _Store:
    """Three store graphics of the act: the structured-cover threshold is met."""

    provider_name = "Deezer album"

    def search(
        self, *, artist: str, album: str | None, title: str | None
    ) -> tuple[CoverArtImage, ...]:
        return tuple(_store_graphic(image_id, "deezer") for image_id in (1, 2, 3))


class _Linked:
    provider_name = "Discogs linked release"

    def __init__(self) -> None:
        self.asked: list[str] = []

    def release_artwork(self, requested_release_id: str) -> tuple[CoverArtImage, ...]:
        self.asked.append(requested_release_id)
        return (_LABEL_SCAN,)


def _discover(service: ArtworkDiscoveryService, **options: Any) -> ArtworkDiscovery:
    return service.discover(
        _RELEASE,
        artist="Billy Bland",
        album="Let the Little Girl Dance",
        title="Let the Little Girl Dance",
        context_id="billy-bland",
        load_previews=False,
        **options,
    )


def _service(linked: _Linked, *, default: bool = False) -> ArtworkDiscoveryService:
    return ArtworkDiscoveryService(
        _Archive(),
        None,
        catalog_gateways=(_Store(),),
        linked_release_gateways=(linked,),
        include_linked_discogs=default,
    )


def test_by_default_enough_store_graphics_skip_the_linked_discogs_release() -> None:
    linked = _Linked()
    discovery = _discover(_service(linked))

    assert linked.asked == []
    assert "discogs" not in {candidate.image.provider_key for candidate in discovery.candidates}


def test_include_linked_discogs_always_offers_the_label_scan() -> None:
    linked = _Linked()
    discovery = _discover(_service(linked), include_linked_discogs=True)

    assert linked.asked == [_RELEASE]
    offered = [candidate.image for candidate in discovery.candidates]
    assert _LABEL_SCAN.image_id in {image.image_id for image in offered}
    outcome = next(
        item for item in discovery.source_outcomes if item.source == "Discogs linked release"
    )
    assert outcome.state == "succeeded"
    assert "requested: include_linked_discogs" in outcome.summary


def test_the_service_default_is_the_setting_and_a_call_overrides_it() -> None:
    linked = _Linked()
    _discover(_service(linked, default=True))
    assert linked.asked == [_RELEASE]

    linked = _Linked()
    _discover(_service(linked, default=True), include_linked_discogs=False)
    assert linked.asked == []


def test_the_runtime_takes_the_default_from_the_setting(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    off = create_artwork_discovery_service(
        session_factory, UserSettings(online_lookup_enabled=True)
    )
    on = create_artwork_discovery_service(
        session_factory,
        UserSettings(online_lookup_enabled=True, artwork_include_linked_discogs=True),
    )

    assert off._include_linked_discogs is False  # type: ignore[attr-defined]
    assert on._include_linked_discogs is True  # type: ignore[attr-defined]
    # The linked gateway is the existing Discogs provider (rate limit, cache, token handling).
    assert [gateway.provider_name for gateway in on._linked_release_gateways] == [  # type: ignore[attr-defined]
        "Discogs linked release"
    ]
    assert UserSettings().artwork_include_linked_discogs is False


class _Recording:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def discover(self, _release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        self.calls.append(kwargs)
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0765-discogs")


def test_artwork_discover_passes_the_option_and_reports_it(
    seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    recording = _Recording()
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: recording
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        default = service.discover_artwork(seeded.source_path, seeded.candidate_id)
        requested = service.discover_artwork(
            seeded.source_path, seeded.candidate_id, include_linked_discogs=True
        )
        invoked = service.invoke(
            "artwork.discover",
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "include_linked_discogs": True,
            },
        )
        many = service.invoke(
            "artwork.discover_many",
            {
                "items": [{"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}],
                "include_linked_discogs": True,
            },
        )
        with pytest.raises(ValueError, match='"include_linked_discogs" must be true or false'):
            service.invoke(
                "artwork.discover",
                {
                    "path": str(seeded.source_path),
                    "candidate_id": seeded.candidate_id,
                    "include_linked_discogs": "yes",
                },
            )
        service.update_settings({"artwork_include_linked_discogs": True})
        from_setting = service.discover_artwork(seeded.source_path, seeded.candidate_id)
    finally:
        service.close()

    # Not named: the processor's own default (the setting) applies; the result says which.
    assert "include_linked_discogs" not in recording.calls[0]
    assert default["include_linked_discogs"] is False
    assert recording.calls[1]["include_linked_discogs"] is True
    assert requested["include_linked_discogs"] is True
    assert recording.calls[2]["include_linked_discogs"] is True
    assert invoked["include_linked_discogs"] is True
    assert recording.calls[3]["include_linked_discogs"] is True
    assert many["items"][0]["discovery"]["include_linked_discogs"] is True
    assert "include_linked_discogs" not in recording.calls[4]
    assert from_setting["include_linked_discogs"] is True


@pytest.mark.allow_loopback
def test_http_and_mcp_forward_include_linked_discogs() -> None:
    service = Mock(spec=AutomationService)
    service.discover_artwork.return_value = {"candidates": [], "include_linked_discogs": True}
    request = {"path": "track.mp3", "candidate_id": "candidate"}
    client = TestClient(create_api_app(service, api_token="test-token"))
    headers = {"Authorization": "Bearer test-token"}

    response = client.post(
        "/v1/artwork/discover",
        json={**request, "include_linked_discogs": True},
        headers=headers,
    )
    assert response.status_code == 200
    assert service.discover_artwork.call_args.kwargs["include_linked_discogs"] is True
    client.post("/v1/artwork/discover", json=request, headers=headers)
    assert service.discover_artwork.call_args.kwargs["include_linked_discogs"] is None

    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as mcp:
            await mcp.call_tool("artwork_discover", {**request, "include_linked_discogs": True})

    asyncio.run(exercise())
    assert service.discover_artwork.call_args.kwargs["include_linked_discogs"] is True
