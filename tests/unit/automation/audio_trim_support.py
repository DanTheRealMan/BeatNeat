"""A sandboxed library with one generated song, for the trim tests."""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import COMM, ID3, POPM, TIT2, TPE1, TXXX
from tests.unit.audio import trim_fixtures as fx

from beatneat.audio.fingerprint import ChromaprintAdapter, FingerprintAvailability
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository

RATE = 44_100
type Library = tuple[AutomationService, Path]


@dataclass(frozen=True)
class Computed:
    fingerprint: str
    duration_seconds: float


@pytest.fixture(autouse=True)
def fingerprints(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fingerprint that says which bytes it was made from (fpcalc is not needed)."""

    def made(_self: object, path: Path) -> Computed:
        return Computed(f"FP-{hashlib.sha256(path.read_bytes()).hexdigest()[:12]}", 3.0)

    monkeypatch.setattr(ChromaprintAdapter, "fingerprint", made)
    # BeatNeat looks for fpcalc first, and the Linux test computers have none.
    ready = FingerprintAvailability(available=True, executable="fpcalc", reason="")
    monkeypatch.setattr(ChromaprintAdapter, "availability", lambda _self: ready)


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Library]:
    song = write_song(tmp_path / "Music" / "Album")
    service = open_library(tmp_path)
    try:
        yield service, song
    finally:
        service.close()


def tagged(audio: bytes) -> bytes:
    tag = ID3()
    tag.add(TIT2(encoding=3, text=["Generated Song"]))
    tag.add(TPE1(encoding=3, text=["Generated Artist"]))
    tag.add(POPM(email="player@example.com", rating=196, count=12))
    tag.add(TXXX(encoding=3, desc="FMPS_Rating", text=["0.8"]))
    tag.add(TXXX(encoding=3, desc="replaygain_track_gain", text=["-7.1 dB"]))
    tag.add(COMM(encoding=0, lang="eng", desc="iTunNORM", text=[" 00000317"]))
    stream = io.BytesIO()
    tag.save(stream, v2_version=3)
    return stream.getvalue() + audio


def write_song(folder: Path, name: str = "Song.mp3", *, quality: str = "2") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    song = folder / name
    song.write_bytes(tagged(fx.mp3("-q:a", quality)))
    return song


def open_library(tmp_path: Path) -> AutomationService:
    """The service over ``tmp_path/Music``, with a backup folder."""

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    (tmp_path / "backups").mkdir()
    service.add_root(tmp_path / "Music")
    service.scan(roots=[tmp_path / "Music"])
    service.update_settings({"backup_directory": str(tmp_path / "backups")})
    return service


def reopen_library(tmp_path: Path) -> AutomationService:
    return AutomationService.open(AppPaths.from_base(tmp_path / "app"))


def request(song: Path, keep_from: int = 30_000, cut_end: int = 20_000) -> dict[str, Any]:
    total = len(fx.pcm(song)[0]) // 8
    found = song.stat()
    return {
        "path": str(song),
        "size_bytes": found.st_size,
        "modified_time_ns": found.st_mtime_ns,
        "sample_rate": RATE,
        "total_samples": total,
        "keep_from": keep_from,
        "keep_to": total - cut_end,
        "start_reason": "previous_song" if keep_from else None,
        "end_reason": "silence" if cut_end else None,
    }


def preview(service: AutomationService, *requests: dict[str, Any]) -> dict[str, Any]:
    return service.invoke("audio.trim.preview", {"requests": list(requests)})


def execute(service: AutomationService, *requests: dict[str, Any]) -> dict[str, Any]:
    confirmation = preview(service, *requests)["confirmation_id"]
    return service.invoke(
        "audio.trim.execute", {"requests": list(requests), "confirmation_id": confirmation}
    )


def record(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        found = InventoryRepository(session).get_by_path(path)
    assert found is not None
    return found


def records(service: AutomationService) -> list[Any]:
    from sqlalchemy import select

    from beatneat.db.models import InventoryRecordModel

    with service.session_factory() as session:
        return list(session.scalars(select(InventoryRecordModel)))


def measure(service: AutomationService, song: Path) -> Any:
    """Store a tempo measurement bound to the song as it is; returns its Library row."""

    from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements

    found = record(service, song)
    with service.session_factory.begin() as session:
        saved = TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(
                    track_id=found.id,
                    size_bytes=found.size_bytes,
                    modified_time_ns=found.modified_time_ns,
                    outcome="too_short_or_unknown",
                )
            ],
            run_id=None,
        )
    assert saved == 1
    return found


def measured(service: AutomationService, track: int) -> bool:
    from beatneat.db.track_measurements import TrackMeasurements

    with service.session_factory() as session:
        return TrackMeasurements(session).get(track, "tempo_key") is not None


def names(folder: Path) -> list[str]:
    return sorted(found.name for found in folder.iterdir())
