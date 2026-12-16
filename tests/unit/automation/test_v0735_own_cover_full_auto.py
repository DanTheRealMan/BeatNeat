"""v0.7.35: the file's own cover shown by Plex is never offered as the new album's cover.

Example: after Full Auto changed Perry Como "O Holy Night" to "Season's Greetings From
Perry Como" (no safe cover), Plex filed the file under the new album with the compilation's cover
still embedded in it as that album's poster. ``artwork.discover`` then recommended that "current
Plex artwork", and an exact-scope embed put the compilation's cover back. A file with no cover of
its new album keeps reporting ``no_safe_candidate``.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscoveryService
from beatneat.application.plex_artwork import PlexArtworkGateway
from beatneat.application.plex_integration import PlexTrack
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtRelease

_NEW_ALBUM = "Can't Get Enough"


def _other_cover() -> bytes:
    buffer = BytesIO()
    image = Image.new("RGB", (48, 48), "navy")
    for x in range(0, 48, 6):
        for y in range(48):
            image.putpixel((x, y), (250, 250, 0))
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class _PlexClient:
    server_url = "http://plex.invalid:32400"

    def list_tracks(self, library_key: str, **_kwargs: Any) -> tuple[PlexTrack, ...]:
        # Plex has rescanned the file: it is in the new album, whose poster Plex took from it.
        return (
            PlexTrack(
                rating_key="195121",
                file_path="/music/Synthetic Source.mp3",
                title="Synthetic Source",
                artist=None,
                album=_NEW_ALBUM,
                date=None,
                has_artwork=True,
                artwork_path="/library/metadata/266777/thumb/1790890752",
                parent_rating_key="266777",
                album_artist="MP3 Cleaner UAT",
            ),
        )


class _Mapper:
    def to_plex(self, path: Path) -> str:
        return "/music/Synthetic Source.mp3"


class _PlexImages:
    def __init__(self, poster: bytes) -> None:
        self._poster = poster

    def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
        return ArtworkImageBytes(
            url=url,
            content_type="image/png",
            data=self._poster,
            width=48,
            height=48,
            final_url=url,
        )


class _NoArchive:
    def release(self, release_id: str) -> CoverArtRelease:
        raise AssertionError("no release is attached to the reviewer's album")


def _discovery_service(poster: bytes) -> ArtworkDiscoveryService:
    return ArtworkDiscoveryService(
        _NoArchive(),  # type: ignore[arg-type]
        None,
        contextual_gateways=(
            PlexArtworkGateway(_PlexClient(), _Mapper(), "1"),  # type: ignore[arg-type]
        ),
        provider_image_clients={"plex": _PlexImages(poster)},  # type: ignore[dict-item]
    )


def _approve_new_album(service: AutomationService, path: Path) -> str:
    approved = service.approve_values(
        path, album=_NEW_ALBUM, evidence_note="The 2002 single, not the later compilation."
    )
    return str(approved["candidate_id"])


def test_artwork_discover_does_not_recommend_the_files_own_cover_from_plex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-own-cover-discover")
    own = read_media_embedded_front_cover(seeded.source_path)
    assert own is not None
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _discovery_service(own.data),
    )
    poster = PlexArtworkGateway(_PlexClient(), _Mapper(), "1").search_context(  # type: ignore[arg-type]
        source_path=seeded.source_path,
        artist="MP3 Cleaner UAT",
        album=_NEW_ALBUM,
        title="Synthetic Source",
    )[0]
    service = AutomationService.open(seeded.app_paths)
    try:
        candidate_id = _approve_new_album(service, seeded.source_path)
        document = service.discover_artwork(seeded.source_path, candidate_id)
        # The exact-scope embed that put the compilation's cover back is refused.
        with pytest.raises(ValueError, match="not present in the current discovery result"):
            service.preview_artwork_embed(
                seeded.source_path,
                candidate_id,
                image_id=poster.image_id,
                provider_key="plex",
                scope="exact",
            )
    finally:
        service.close()

    assert document["candidates"] == []
    assert document["recommended_candidate"] is None
    assert any(
        outcome["source"] == "Plex own cover" and outcome["state"] == "no_match"
        for outcome in document["source_outcomes"]
    )


@pytest.mark.parametrize(
    ("poster", "warning"),
    [
        ("own", "No safe album artwork candidate was discovered."),
        # Another image of the Plex album is offered, but Full Auto never embeds Plex artwork.
        ("other", "Contextual folder, current Plex, and broad web artwork require manual review"),
    ],
)
def test_full_auto_keeps_reporting_no_safe_candidate_instead_of_the_old_poster(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, poster: str, warning: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-own-cover-full-auto-{poster}")
    own = read_media_embedded_front_cover(seeded.source_path)
    assert own is not None
    poster_bytes = own.data if poster == "own" else _other_cover()
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: _discovery_service(poster_bytes),
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        _approve_new_album(service, seeded.source_path)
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
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    item = result["items"][0]
    assert item["metadata_operation_id"], item
    assert item["artwork_embedded"] is False
    assert item["artwork_stale"] is True
    assert item["artwork_stale_reason"] == "no_safe_candidate"
    assert any(warning in text for text in item["warnings"]), item["warnings"]
    target = Path(item.get("target_path") or seeded.source_path)
    kept = read_media_embedded_front_cover(target)
    assert kept is not None and kept.data == own.data
