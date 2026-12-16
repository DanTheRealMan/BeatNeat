"""0.7.52: a reviewer-chosen cover is embedded and verified in every format the tool writes.

For each container (MP3, MP2, M4A, FLAC, Ogg Vorbis, APE, WMA) a reviewer image file and a trusted
provider URL go through ``artwork.embed.preview`` / ``.execute``: the embedded front cover is
exactly the planned rendition (the preview's ``payload_sha256``), the audio payload is unchanged,
and Undo restores the original bytes. Synthetic fixtures only.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess  # nosec B404
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscoveryService
from beatneat.application.uat_seed import UAT_MEDIA_FORMATS, seed_synthetic_uat
from beatneat.audio.media import media_audio_payload_digest, read_media_embedded_front_cover
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.artwork import ArtworkImageClient
from beatneat.providers.artwork_policy import ITUNES_IMAGE_POLICY
from beatneat.providers.http import HttpRequest, HttpResponse, RateLimiter

_APPLE_URL = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/aa/bb/cc/600x600bb.jpg"


def _image(fmt: str, color: str) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (72, 72), color).save(buffer, format=fmt)
    return buffer.getvalue()


class _Transport:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def send(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse(
            status=200,
            headers={"content-type": "image/jpeg"},
            body=self.body,
            final_url=request.url,
        )


def _m4a(path: Path) -> Path:
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.skip("ffmpeg is required for the synthetic M4A fixture")
    subprocess.run(  # nosec B603
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-metadata",
            "title=Synthetic Source",
            "-metadata",
            "artist=MP3 Cleaner UAT",
            "-metadata",
            "album=Synthetic Source Album",
            str(path),
        ],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return path


def _source(service: AutomationService, seeded: Any, media_format: str) -> tuple[Path, str]:
    if media_format != "m4a":
        return seeded.source_path, seeded.candidate_id
    source = _m4a(seeded.media_directory / "Synthetic M4A Source.m4a")
    service.scan(selected_files=[source])
    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).replace_candidates(
            source,
            (
                CandidateProposal(
                    provider="synthetic",
                    provider_recording_id="m4a-recording",
                    provider_release_id=None,
                    title="Synthetic Source",
                    artist="MP3 Cleaner UAT",
                    album="Test Tones",
                    release_group_id=None,
                    release_date=None,
                    original_release_date=None,
                    edition=None,
                    source_url=None,
                    confidence_score=0.9,
                    recording_confidence_score=0.9,
                    release_confidence_score=0.5,
                    rank=1,
                    query_summary="Synthetic M4A candidate.",
                    retrieved_at=datetime.now(UTC),
                ),
            ),
        )
        candidates = IdentificationReviewRepository(session).list_current_candidates(
            source, limit=10
        )
    return source, candidates[0].id


@pytest.mark.parametrize("source_kind", ["image_path", "image_url"])
@pytest.mark.parametrize("media_format", [*UAT_MEDIA_FORMATS, "m4a"])
def test_a_reviewer_cover_is_embedded_verified_and_undone_in_every_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, media_format: str, source_kind: str
) -> None:
    seeded = seed_synthetic_uat(
        tmp_path / f"mp3-cleaner-uat-v0752-{media_format}",
        media_format="mp3" if media_format == "m4a" else media_format,
    )
    body = _image("JPEG", "teal")
    monkeypatch.setattr(
        automation_module,
        "create_artwork_discovery_service",
        lambda *_a, **_k: ArtworkDiscoveryService(
            None,  # type: ignore[arg-type]
            None,
            provider_image_clients={
                "itunes": ArtworkImageClient(
                    transport=_Transport(body),
                    rate_limiter=RateLimiter(requests_per_second=100.0),
                    url_policy=ITUNES_IMAGE_POLICY,
                )
            },
        ),
    )
    service = AutomationService.open(seeded.app_paths)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    try:
        source, candidate_id = _source(service, seeded, media_format)
        photo = seeded.media_directory / "Test Tones cover.png"
        photo.write_bytes(_image("PNG", "olive"))
        image = (
            {"image_path": str(photo)} if source_kind == "image_path" else {"image_url": _APPLE_URL}
        )
        original = source.read_bytes()
        audio = media_audio_payload_digest(source)

        preview = service.preview_artwork_embed(source, candidate_id, scope="exact", **image)
        receipt = service.execute_artwork_embed(
            source,
            candidate_id,
            confirmation_id=preview["confirmation_id"],
            scope="exact",
            **image,
        )

        cover = read_media_embedded_front_cover(source)
        assert cover is not None
        assert hashlib.sha256(cover.data).hexdigest() == preview["payload_sha256"]
        assert media_audio_payload_digest(source) == audio
        service.undo_artwork(str(receipt["operation_id"]))
        assert source.read_bytes() == original
    finally:
        service.close()
