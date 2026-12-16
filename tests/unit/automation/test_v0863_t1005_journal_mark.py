"""T1005 finding 7: every writer that puts a copy in the recovery folder moves the journals' mark.

The mark (``application/recovery_usage.recovery_journal_mark``) proves that no write changed the
recovery folder since a count began: Settings' "current" figures and the re-check just before a
desktop write rely on it. It omitted three journals whose writers keep copies there:

* ``audio_repair_events``: the MP3 duration header, the FLAC rebuild, the audio taken from a
  backup copy, and 0.8.63's MP4 container repair (the original goes to recovery);
* ``plex_nfo_events``: Plex sidecars (``plex-nfo/`` copies);
* ``artist_image_events``: artist images (``artist-images/`` copies).

Each test runs its writer once and compares the mark before and after (Codex's MP4 probe kept as
written). Before the fix the mark did not move.
"""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TPE2, TXXX
from PIL import Image
from tests.unit.automation.test_v0861_repair_on_apply import _library_service
from tests.unit.automation.test_v0863_audit_false_positives import (
    _aac_m4a,
    _stale_media_size,
    needs_ffmpeg,
)

from beatneat.application.artist_image_discovery import ArtistImageResults
from beatneat.application.recovery_usage import RECOVERY_JOURNALS, recovery_journal_mark
from beatneat.application.scan_service import ScanService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation import artist_image_operations
from beatneat.automation.service import AutomationService
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.providers.artist_images import ArtistImage
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.representative_sources import MusicBrainzArtworkArtist


def test_the_mark_reads_every_journal_of_a_recovery_writer(tmp_path: Path) -> None:
    for journal in ("audio_repair_events", "plex_nfo_events", "artist_image_events"):
        assert journal in RECOVERY_JOURNALS
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-journal-mark")
    with closing(AutomationService.open(seed.app_paths)) as service:
        mark = recovery_journal_mark(service.session_factory)
    assert len(mark) == len(RECOVERY_JOURNALS) and -1 not in mark  # every table is there


# --- the MP4 container repair (Codex's probe) -------------------------------------------------


def _preview_mp4(service: Any, song: Path) -> str:
    preview = service.invoke("audio.repair_mp4_container.preview", {"paths": [str(song)]})
    assert preview["ready_count"] == 1
    return str(preview["confirmation_id"])


def _execute_mp4(service: Any, song: Path, confirmation: str) -> dict[str, Any]:
    result = service.invoke(
        "audio.repair_mp4_container.execute",
        {"paths": [str(song)], "confirmation_id": confirmation},
    )
    (member,) = result["results"]
    return member


@needs_ffmpeg
def test_mp4_recovery_changes_the_capacity_journal_mark(tmp_path: Path) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Original.m4a")
    _stale_media_size(source)
    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        before = recovery_journal_mark(service.session_factory)
        repaired = _execute_mp4(service, source, confirmation)
        assert repaired["state"] == "REPAIRED"
        assert Path(repaired["recovery_path"]).is_file()

        assert recovery_journal_mark(service.session_factory) != before


# --- a Plex sidecar ---------------------------------------------------------------------------


def test_a_plex_sidecar_write_changes_the_mark(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nfo-mark")
    root = tmp_path / "Example Library"
    track = root / "Example Artist" / "Example Album" / "01 Example.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(root, recursive=True),))
        )
        service.update_settings({"plex_music_nfo_enabled": True})
        preview = service.invoke("plex.nfo.preview", {"path": str(track), "kind": "album"})
        before = recovery_journal_mark(service.session_factory)
        committed = service.invoke(
            "plex.nfo.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        assert committed["status"] == "committed"
        assert recovery_journal_mark(service.session_factory) != before


# --- an artist image --------------------------------------------------------------------------

_ARTIST = "01234567-0123-4123-8123-012345678901"
_IMAGE_URL = f"https://assets.fanart.tv/fanart/music/{_ARTIST}/artistthumb/portrait.jpg"
_IMAGE = ArtistImage(
    _ARTIST,
    "fanarttv",
    _IMAGE_URL,
    f"https://fanart.tv/artist/{_ARTIST}",
    _IMAGE_URL,
    author="Fixture Photographer",
)


def test_an_artist_image_write_changes_the_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-artist-image-mark")
    root = tmp_path / "Library"
    track = root / "North Quay" / "A Quiet Sound" / "01 Tide.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    tags = ID3(track)
    tags.setall("TPE2", [TPE2(encoding=3, text=["North Quay"])])
    tags.setall("TALB", [TALB(encoding=3, text=["A Quiet Sound"])])
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist ID", text=[_ARTIST]))
    tags.save(track)
    output = BytesIO()
    Image.new("RGB", (240, 240), "blue").save(output, format="JPEG")
    image_data = output.getvalue()

    class Discovery:
        def discover(self, artist_id: str) -> ArtistImageResults:
            return ArtistImageResults(
                MusicBrainzArtworkArtist(_ARTIST, "North Quay", None),
                (_IMAGE,),
                (),
                {_IMAGE.selection_id: (240, 240)},
            )

        def image(self, image: ArtistImage, *, thumbnail: bool) -> ArtworkImageBytes:
            return ArtworkImageBytes(_IMAGE_URL, "image/jpeg", image_data, 240, 240)

    monkeypatch.setattr(
        artist_image_operations,
        "build_artist_image_discovery",
        lambda _factory, _settings, *, include_wikimedia: Discovery(),
    )
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(root, recursive=True),))
        )
        args = {"path": str(track), "selection_id": _IMAGE.selection_id}
        service.invoke("artwork.artist_images.discover", {"path": str(track)})
        preview = service.invoke("artwork.artist_images.preview", {**args, "destination": "folder"})
        before = recovery_journal_mark(service.session_factory)
        receipt = service.invoke(
            "artwork.artist_images.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        assert receipt["status"] == "committed"
        assert recovery_journal_mark(service.session_factory) != before
