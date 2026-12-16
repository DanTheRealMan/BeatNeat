"""Persist local mood readings and exact, independently confirmed bands."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sqlalchemy import ColumnElement, Select, or_, select, text, update
from sqlalchemy.orm import Session

from beatneat.application.mutation_plan import SourceIdentity
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON
from beatneat.db.models import InventoryRecordModel, TrackMoodObservationModel
from beatneat.domain.mood_measurements import (
    AxisReading,
    EnergyBand,
    EnergyChoice,
    MoodReading,
    ValenceBand,
    ValenceChoice,
)

_STALE = "The mood review was updated or the file changed. Reload it before confirming."
_LOW_CONFIDENCE = text(
    "((energy_confidence < 0.8 AND confirmed_energy IS NULL) "
    "OR (valence_confidence < 0.8 AND confirmed_valence IS NULL))"
)
_AVAILABLE = ("ok", "no_id3")


@dataclass(frozen=True, slots=True)
class MoodObservation:
    track_id: int
    path: Path
    source_sha256: str
    review_id: str
    profile: str
    reading: MoodReading
    confirmed_energy: EnergyBand | None
    confirmed_valence: ValenceBand | None
    title: str | None = None
    artist: str | None = None


def _observation(
    record: TrackMoodObservationModel,
    path: str,
    title: str | None = None,
    artist: str | None = None,
) -> MoodObservation:
    return MoodObservation(
        track_id=record.track_id,
        path=Path(path),
        source_sha256=record.sha256,
        review_id=record.review_id,
        profile=record.profile,
        reading=MoodReading(
            AxisReading(record.energy_raw, record.energy_band, record.energy_confidence),
            AxisReading(record.valence_raw, record.valence_band, record.valence_confidence),
            record.mood,
            record.mood_confidence,
        ),
        confirmed_energy=record.confirmed_energy,
        confirmed_valence=record.confirmed_valence,
        title=title,
        artist=artist,
    )


class StaleMoodSource(ValueError):
    """The inventory snapshot changed before the measurement could be saved."""


class MoodObservations:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _query(self) -> Select[tuple[TrackMoodObservationModel, str, str | None, str | None]]:
        return (
            select(
                TrackMoodObservationModel,
                InventoryRecordModel.path,
                InventoryRecordModel.title,
                InventoryRecordModel.artist,
            )
            .join(
                InventoryRecordModel, InventoryRecordModel.id == TrackMoodObservationModel.track_id
            )
            .where(InventoryRecordModel.status.in_(_AVAILABLE))
        )

    def get(self, track_id: int) -> MoodObservation | None:
        row = self._session.execute(
            self._query().where(TrackMoodObservationModel.track_id == track_id)
        ).one_or_none()
        return None if row is None else _observation(*row)

    def for_exact_source(self, source: SourceIdentity) -> MoodObservation | None:
        """Read the current observation for a verified transaction's prior bytes."""
        model = TrackMoodObservationModel
        row = self._session.execute(
            self._query().where(
                InventoryRecordModel.path == str(source.path),
                model.sha256 == source.sha256_hex,
                model.size_bytes == source.size_bytes,
                model.modified_time_ns == source.modified_time_ns,
            )
        ).one_or_none()
        return None if row is None else _observation(*row)

    def carry_after_tag_write(self, previous: MoodObservation, source: SourceIdentity) -> None:
        """Rebind evidence to a verified audio-preserving tag write and refresh its Review ID."""
        current = self.save(
            previous.track_id, source, profile=previous.profile, reading=previous.reading
        )
        if previous.confirmed_energy is not None or previous.confirmed_valence is not None:
            self.confirm(
                previous.track_id,
                current.review_id,
                source,
                energy=previous.confirmed_energy,
                valence=previous.confirmed_valence,
            )

    def listing(
        self, *, limit: int, after: int = 0, low_confidence: bool = False
    ) -> list[MoodObservation]:
        model = TrackMoodObservationModel
        filters = (
            _LOW_CONFIDENCE
            if low_confidence
            else or_(
                model.energy_band.is_not(None),
                model.valence_band.is_not(None),
                model.mood.is_not(None),
                model.confirmed_energy.is_not(None),
                model.confirmed_valence.is_not(None),
            )
        )
        rows = self._session.execute(
            self._query()
            .where(model.track_id > after, filters)
            .order_by(model.track_id)
            .limit(limit)
        )
        return [_observation(record, path, title, artist) for record, path, title, artist in rows]

    def _inventory_source_matches(
        self, track_id: int, source: SourceIdentity, *, returned_after_scan: bool = False
    ) -> bool:
        model = InventoryRecordModel
        available: ColumnElement[bool] = model.status.in_(_AVAILABLE)
        if returned_after_scan:
            # Keep the reading until the next scan. Review and confirmation
            # still require an available inventory record.
            available = or_(
                available,
                (model.status == "unavailable") & (model.error_message == MISSING_FROM_SCAN_REASON),
            )
        return (
            self._session.scalar(
                select(model.id).where(
                    model.id == track_id,
                    model.path == str(source.path),
                    available,
                    model.size_bytes == source.size_bytes,
                    model.modified_time_ns == source.modified_time_ns,
                )
            )
            is not None
        )

    def save(
        self,
        track_id: int,
        source: SourceIdentity,
        *,
        profile: str,
        reading: MoodReading,
        returned_after_scan: bool = False,
    ) -> MoodObservation:
        if not self._inventory_source_matches(
            track_id, source, returned_after_scan=returned_after_scan
        ):
            raise StaleMoodSource(
                "The Library source changed. Rescan the track before measuring mood."
            )
        row = self._session.get(TrackMoodObservationModel, track_id)
        if row is None:
            row = TrackMoodObservationModel(track_id=track_id)
            self._session.add(row)
        elif row.sha256 != source.sha256_hex:
            row.confirmed_energy = row.confirmed_valence = None
        row.size_bytes = source.size_bytes
        row.modified_time_ns = source.modified_time_ns
        row.sha256 = source.sha256_hex
        row.review_id = uuid4().hex
        row.profile = profile
        row.energy_raw, row.energy_band, row.energy_confidence = (
            reading.energy.raw,
            reading.energy.band,
            reading.energy.confidence,
        )
        row.valence_raw, row.valence_band, row.valence_confidence = (
            reading.valence.raw,
            reading.valence.band,
            reading.valence.confidence,
        )
        row.mood, row.mood_confidence = reading.mood, reading.mood_confidence
        self._session.flush()
        return _observation(row, str(source.path))

    def confirm(
        self,
        track_id: int,
        review_id: str,
        source: SourceIdentity,
        *,
        energy: EnergyChoice | None = None,
        valence: ValenceChoice | None = None,
    ) -> MoodObservation:
        if energy is None and valence is None:
            raise ValueError("Choose an Energy or Valence band to confirm.")
        if energy not in (None, "Low", "High", "Unknown") or valence not in (
            None,
            "Negative",
            "Positive",
            "Unknown",
        ):
            raise ValueError("Choose one of the Energy or Valence bands.")
        if not self._inventory_source_matches(track_id, source):
            raise ValueError(_STALE)
        model = TrackMoodObservationModel
        fields: dict[str, str | None] = {"review_id": uuid4().hex}
        if energy is not None:
            fields["confirmed_energy"] = None if energy == "Unknown" else energy
        if valence is not None:
            fields["confirmed_valence"] = None if valence == "Unknown" else valence
        row = self._session.scalar(
            update(model)
            .where(
                model.track_id == track_id,
                model.review_id == review_id,
                model.sha256 == source.sha256_hex,
                model.size_bytes == source.size_bytes,
                model.modified_time_ns == source.modified_time_ns,
            )
            .values(**fields)
            .returning(model)
        )
        if row is None:
            raise ValueError(_STALE)
        return _observation(row, str(source.path))
