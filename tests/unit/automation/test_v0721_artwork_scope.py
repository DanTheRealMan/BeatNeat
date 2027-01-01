"""v0.7.21: the public artwork embed can bind exactly the selected path.

Example: ``artwork.embed.preview``/``execute`` always bound every accessible file of
the same album (current Album and album owner, or the Review proposal's Album and artist), which
reached iPod-backup copies and other folders. Replacing the stale covers of 237 reviewed files
needed the native ``_preview_artwork_embed(..., scope_paths=(source,))``. ``scope: "exact"`` binds
only the given path; the default ``"cohort"`` is unchanged and a confirmation executes only with the
scope it was prepared for.
"""

from __future__ import annotations

import asyncio
import base64
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TALB

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_IMAGE_URL = "https://coverartarchive.org/release/test/front"


def _discovery(context_id: str) -> ArtworkDiscovery:
    image = CoverArtImage(
        image_id=7,
        image_url=_IMAGE_URL,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment="Synthetic automation artwork",
        provider_key="coverartarchive",
    )
    thumbnail = ArtworkImageBytes(
        url=_IMAGE_URL,
        content_type="image/png",
        data=_ONE_PIXEL_PNG,
        width=1,
        height=1,
        final_url=_IMAGE_URL,
    )
    return ArtworkDiscovery(
        release=None,
        candidates=(ArtworkCandidate(image=image, thumbnail=thumbnail),),
        context_id=context_id,
    )


@pytest.fixture
def album(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """A reviewed source and a same-album sibling in the inventory (the cohort is both)."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-artwork-scope")
    sibling = seeded.source_path.with_name("Synthetic Album Sibling.mp3")
    shutil.copy2(seeded.source_path, sibling)
    tags = ID3(sibling)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=["Legacy Sibling Album"]))
    tags.save(sibling)
    discovery = _discovery(seeded.candidate_id)

    class SyntheticArtworkService:
        @staticmethod
        def discover(*_args: object, **_kwargs: object) -> ArtworkDiscovery:
            return discovery

        @staticmethod
        def fetch_full_resolution(
            _discovery: ArtworkDiscovery, _candidate: ArtworkCandidate
        ) -> ArtworkImageBytes:
            return ArtworkImageBytes(
                url=_IMAGE_URL,
                content_type="image/png",
                data=_ONE_PIXEL_PNG,
                width=1,
                height=1,
                final_url=_IMAGE_URL,
            )

    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_args, **_kwargs: SyntheticArtworkService(),
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.scan(selected_files=[sibling])
        with service.session_factory.begin() as session:
            IdentificationReviewRepository(session).replace_candidates(
                sibling,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id="artwork-sibling-recording",
                        provider_release_id="synthetic-release",
                        title="Synthetic Album Sibling",
                        artist="MP3 Cleaner UAT",
                        album="Synthetic Verified Album",
                        release_group_id="synthetic-release-group",
                        release_date="2026-01-01",
                        original_release_date="2026-01-01",
                        edition="Synthetic test edition",
                        source_url=None,
                        confidence_score=0.93,
                        recording_confidence_score=0.93,
                        release_confidence_score=0.82,
                        rank=1,
                        query_summary="Sibling proposal shares the selected original album.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )
        service.discover_artwork(seeded.source_path, seeded.candidate_id)
        yield service, seeded, sibling
    finally:
        service.close()


def _arguments(seeded: Any, **extra: object) -> dict[str, object]:
    return {
        "path": str(seeded.source_path),
        "candidate_id": seeded.candidate_id,
        "image_id": 7,
        "provider_key": "coverartarchive",
        **extra,
    }


def test_exact_scope_binds_and_writes_only_the_selected_path(album) -> None:  # type: ignore[no-untyped-def]
    service, seeded, sibling = album
    sibling_before = sibling.read_bytes()

    cohort = service.invoke("artwork.embed.preview", _arguments(seeded))
    exact = service.invoke("artwork.embed.preview", _arguments(seeded, scope="exact"))

    assert (cohort["scope"], cohort["cohort_count"]) == ("cohort", 2)
    assert (exact["scope"], exact["cohort_count"]) == ("exact", 1)
    assert exact["cohort_paths"] == [str(seeded.source_path)]
    assert exact["cohort_shareable"] is False
    assert "Exact scope requested" in exact["cohort_scope_reason"]
    assert exact["confirmation_id"] != cohort["confirmation_id"]

    # The exact confirmation never executes as a cohort write, and stays usable.
    with pytest.raises(ValueError, match="scope"):
        service.invoke(
            "artwork.embed.execute",
            _arguments(seeded, confirmation_id=exact["confirmation_id"]),
        )
    receipt = service.invoke(
        "artwork.embed.execute",
        _arguments(seeded, confirmation_id=exact["confirmation_id"], scope="exact"),
    )

    assert receipt["cohort_count"] == 1
    assert [item["source_path"] for item in receipt["receipts"]] == [str(seeded.source_path)]
    assert inspect_mp3(seeded.source_path).metadata.artwork_count >= 1
    assert sibling.read_bytes() == sibling_before


def test_the_default_cohort_scope_is_unchanged_and_bound(album) -> None:  # type: ignore[no-untyped-def]
    service, seeded, sibling = album

    cohort = service.preview_artwork_embed(
        seeded.source_path, seeded.candidate_id, image_id=7, provider_key="coverartarchive"
    )
    with pytest.raises(ValueError, match="scope"):
        service.execute_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_id=7,
            provider_key="coverartarchive",
            confirmation_id=str(cohort["confirmation_id"]),
            scope="exact",
        )
    receipt = service.execute_artwork_embed(
        seeded.source_path,
        seeded.candidate_id,
        image_id=7,
        provider_key="coverartarchive",
        confirmation_id=str(cohort["confirmation_id"]),
    )

    assert receipt["cohort_count"] == 2
    assert inspect_mp3(sibling).metadata.artwork_count >= 1


@pytest.mark.parametrize("scope", ["album", "", 3])
def test_an_unknown_scope_is_refused(album, scope: object) -> None:  # type: ignore[no-untyped-def]
    service, seeded, _sibling = album

    # A non-text argument stops at the operation boundary, before the scope check.
    expected = "'cohort' or 'exact'" if isinstance(scope, str) else '"scope" must be text'
    with pytest.raises(ValueError, match=expected):
        service.invoke("artwork.embed.preview", _arguments(seeded, scope=scope))
    with pytest.raises(ValueError, match="'cohort' or 'exact'"):
        service.preview_artwork_embed(
            seeded.source_path,
            seeded.candidate_id,
            image_id=7,
            provider_key="coverartarchive",
            scope=scope,
        )


def test_changing_the_saved_scope_requires_another_preview(album: Any) -> None:
    service, seeded, sibling = album
    paths = (seeded.source_path, sibling)
    before = [path.read_bytes() for path in paths]
    plan = service.invoke("artwork.embed.preview", _arguments(seeded, scope="cohort"))
    service.update_settings({"artwork_scope": "selected"})
    with pytest.raises(ValueError, match="scope"):
        service.invoke(
            "artwork.embed.execute",
            _arguments(seeded, scope="cohort", confirmation_id=plan["confirmation_id"]),
        )
    assert [path.read_bytes() for path in paths] == before


@pytest.mark.allow_loopback
def test_http_and_mcp_forward_the_scope() -> None:
    service = Mock(spec=AutomationService)
    service.preview_artwork_embed.return_value = {"scope": "exact"}
    service.execute_artwork_embed.return_value = {"cohort_count": 1}
    service.invoke.return_value = {"scope": "exact"}
    request = {
        "path": "track.mp3",
        "candidate_id": "candidate",
        "image_id": 1,
        "provider_key": "coverartarchive",
    }
    client = TestClient(create_api_app(service, api_token="test-token"))
    headers = {"Authorization": "Bearer test-token"}

    assert (
        client.post(
            "/v1/artwork/embed/preview", json={**request, "scope": "exact"}, headers=headers
        ).status_code
        == 200
    )
    assert service.preview_artwork_embed.call_args.kwargs["scope"] == "exact"
    assert (
        client.post(
            "/v1/artwork/embed/execute",
            json={**request, "confirmation_id": "confirm"},
            headers=headers,
        ).status_code
        == 200
    )
    assert service.execute_artwork_embed.call_args.kwargs["scope"] == "cohort"
    assert (
        client.post(
            "/v1/artwork/embed/preview", json={**request, "scope": "album"}, headers=headers
        ).status_code
        == 422
    )
    operation = client.post(
        "/v1/operations/artwork.embed.preview",
        json={"arguments": {**request, "scope": "exact"}},
        headers=headers,
    )
    assert operation.status_code == 200
    assert service.invoke.call_args.args == (
        "artwork.embed.preview",
        {**request, "scope": "exact"},
    )

    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as mcp:
            await mcp.call_tool("artwork_embed_preview", {**request, "scope": "exact"})
            await mcp.call_tool(
                "artwork_embed_execute",
                {**request, "confirmation_id": "confirm", "scope": "exact"},
            )

    asyncio.run(exercise())
    assert service.preview_artwork_embed.call_args.kwargs["scope"] == "exact"
    assert service.execute_artwork_embed.call_args.kwargs["scope"] == "exact"
