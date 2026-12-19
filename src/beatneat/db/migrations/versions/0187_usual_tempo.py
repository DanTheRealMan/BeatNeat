"""Put measured tempos at the speed people count (0.9.1).

A measurement could name half or twice a song's tempo. New measurements settle that themselves
(``domain/usual_tempo``); this does the same once for the ones already kept, so nothing has to be
measured again. Only a measurement of the file as the Library knows it changes: the table's own
trigger refuses any other, and the next scan removes it. Running it twice changes nothing, so an
interrupted upgrade starts it again. A downgrade keeps the values: the older program reads them
like any other measurement.
"""

from __future__ import annotations

from alembic import op

revision = "0187_usual_tempo"
down_revision = "0186_album_cover_groups"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_UPDATES = (
    """
    UPDATE track_measurements
    SET bpm = CASE WHEN bpm < 75 THEN round(bpm * 2, 1)
                   WHEN bpm >= 165 THEN round(bpm / 2, 1) ELSE bpm END,
        retained_bpm = CASE WHEN retained_bpm < 75 THEN round(retained_bpm * 2, 1)
                            WHEN retained_bpm >= 165 THEN round(retained_bpm / 2, 1)
                            ELSE retained_bpm END
    WHERE kind = 'tempo_key'
      AND ((bpm > 0 AND (bpm < 75 OR bpm >= 165))
           OR (retained_bpm > 0 AND (retained_bpm < 75 OR retained_bpm >= 165)))
      AND EXISTS (SELECT 1 FROM inventory_records AS track
                  WHERE track.id = track_measurements.track_id
                    AND track.size_bytes = track_measurements.size_bytes
                    AND track.modified_time_ns = track_measurements.modified_time_ns)
    """,
)


def upgrade() -> None:
    for statement in _UPDATES:
        op.execute(statement)


def downgrade() -> None:
    """The values stay: an older program reads them as it reads its own."""
