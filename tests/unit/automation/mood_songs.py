"""Test helpers: synthetic songs with saved mood readings, without measuring them (0.9.10)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from pathlib import Path

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.mood_profile import MOOD_PROFILE
from beatneat.automation.service import AutomationService
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.mood_observations import MoodObservations
from beatneat.domain.mood_measurements import AxisReading, MoodReading


def reading(
    energy: tuple[str | None, float | None],
    feel: tuple[str | None, float | None],
    mood: str | None = None,
) -> MoodReading:
    """``("High", 0.9)`` is a sure band, ``(None, 0.6)`` an unsure one, ``(None, None)`` none."""

    def axis(band: str | None, confidence: float | None, low: str) -> AxisReading:
        raw = None if confidence is None else (-0.4 if band == low else 0.4)
        return AxisReading(raw, band, confidence)  # type: ignore[arg-type]

    return MoodReading(
        axis(*energy, "Low"),
        axis(*feel, "Negative"),
        mood,  # type: ignore[arg-type]
        0.9 if mood else 0.4,
    )


@contextmanager
def mood_library(
    tmp_path: Path, readings: Mapping[str, MoodReading], *, profile: str = MOOD_PROFILE
) -> Iterator[tuple[AutomationService, dict[str, Path]]]:
    """A Library of synthetic MP3 files, one for each name, with these saved readings."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-mood-readings")
    paths: dict[str, Path] = {}
    for name in readings:
        paths[name] = seeded.source_path.with_name(f"{name}.mp3")
        paths[name].write_bytes(seeded.source_path.read_bytes())
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[seeded.source_path.parent])
        for name, saved in readings.items():
            save_reading(service, paths[name], saved, profile=profile)
        yield service, paths


def track_id(service: AutomationService, path: Path) -> int:
    with service.session_factory() as session:
        found = (
            session.query(InventoryRecordModel.id)
            .filter(InventoryRecordModel.normalized_path == normalize_path(path))
            .one()
        )
    return int(found[0])


def save_reading(
    service: AutomationService, path: Path, saved: MoodReading, *, profile: str = MOOD_PROFILE
) -> None:
    song = track_id(service, path)
    with service.session_factory.begin() as session:
        MoodObservations(session).save(
            song, capture_source_identity(path), profile=profile, reading=saved
        )
