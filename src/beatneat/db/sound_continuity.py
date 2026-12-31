"""Keep exact-source measurements through a verified, sound-preserving projection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Table
from sqlalchemy.orm import Session

from beatneat.db.models import (
    InventoryRecordModel,
    MeasurementDecoderEvidenceModel,
    TrackMeasurementModel,
    TrackMoodObservationModel,
)


@dataclass
class SoundFacts:
    source: tuple[str, int, int]
    rows: list[tuple[Table, dict[str, Any]]]

    @classmethod
    def capture(
        cls,
        session: Session,
        song: InventoryRecordModel,
        *,
        hashes: tuple[str, str] | None = None,
        rename: bool = False,
    ) -> SoundFacts:
        """Read before the inventory triggers discard rows for the old path or stat."""
        source = (song.normalized_path, song.size_bytes, song.modified_time_ns)
        facts = cls(source, [])
        connection = session.connection()
        for model in (
            TrackMeasurementModel,
            MeasurementDecoderEvidenceModel,
            TrackMoodObservationModel,
        ):
            if model is TrackMoodObservationModel and not (hashes or rename):
                continue
            table = model.__table__
            if not isinstance(table, Table):
                raise TypeError(model)
            rows = connection.exec_driver_sql(
                f"SELECT * FROM {table.name} WHERE track_id=? "  # nosec B608 - fixed tables
                "AND size_bytes=? AND modified_time_ns=?",
                (song.id, source[1], source[2]),
            )
            for record in rows.mappings():
                row = dict(record)
                if model is TrackMoodObservationModel and hashes:
                    if row["sha256"] != hashes[0]:
                        continue
                    row["sha256"] = hashes[1]
                facts.rows.append((table, row))
        return facts

    def restore(self, session: Session, song: InventoryRecordModel) -> None:
        """Only after the inventory update, still under the same projection lock."""
        session.flush()
        connection = session.connection()
        for table, row in self.rows:
            row.update(size_bytes=song.size_bytes, modified_time_ns=song.modified_time_ns)
            connection.execute(table.insert(), row)
        # Keep only the payload check. The whole-file digest no longer describes the bytes.
        connection.exec_driver_sql(
            "UPDATE OR IGNORE file_check_memory SET normalized_path=?,size_bytes=?,"
            "modified_time_ns=? WHERE check_kind='audio_payload' AND normalized_path=? "
            "AND size_bytes=? AND modified_time_ns=?",
            (song.normalized_path, song.size_bytes, song.modified_time_ns, *self.source),
        )
        for name in ("audio_quality_profiles", "decode_verifications"):
            connection.exec_driver_sql(
                f"UPDATE OR IGNORE {name} SET normalized_path=?, path=?, size_bytes=?, "  # nosec B608 - fixed table names
                "modified_time_ns=? WHERE normalized_path=? AND size_bytes=? "
                "AND modified_time_ns=?",
                (
                    song.normalized_path,
                    song.path,
                    song.size_bytes,
                    song.modified_time_ns,
                    *self.source,
                ),
            )
