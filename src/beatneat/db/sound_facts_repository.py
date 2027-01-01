"""What the library already knows of how its songs sound: the scan and the quality check."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from itertools import batched
from pathlib import Path
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.orm import Session

from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.lossy_origin_repository import origin_verdict_facts
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.sound_sample import KnownSong

_BATCH: Final = 350
_inventory = InventoryRecordModel
_profiles = sa.table(
    "audio_quality_profiles",
    sa.column("normalized_path", sa.Text),
    sa.column("size_bytes", sa.BigInteger),
    sa.column("modified_time_ns", sa.BigInteger),
    sa.column("profile_document", sa.Text),
)
# Measured on the file as it is now.
_current = sa.and_(
    _inventory.normalized_path == _profiles.c.normalized_path,
    _inventory.size_bytes == _profiles.c.size_bytes,
    _inventory.modified_time_ns == _profiles.c.modified_time_ns,
)
_checked = sa.table(
    "audio_leveling_measurements",
    sa.column("run_id", sa.Text),
    sa.column("source_path", sa.Text),
    sa.column("measurement_document", sa.Text),
)
# What the quality check knows, and the same in the answer of a check that read the song now.
_FACTS: Final[dict[str, str | None]] = {
    "$.header.codec": None,
    "$.header.lossless": None,
    "$.header.bitrate_kbps": None,
    "$.decoded.loudness_lufs": "$.row.before.loudness_lufs",
    "$.decoded.loudness_range_lu": "$.row.before.range_lu",
    "$.decoded.peak_dbfs": None,
    "$.decoded.cutoff_hz": None,
    "$.decoded.clipped_runs": None,
    "$.decoded.stereo_side_db": None,
}
_READINGS: Final = ("digital", "near")


def _from_check(part: str) -> Any:
    return sa.func.json_extract(_checked.c.measurement_document, part)


def _quiet_seconds() -> Any:
    """How long both ends of a song are quiet, by the longer of the two readings of each."""

    def edge(name: str) -> Any:
        readings = (_from_check(f"$.reading.silence.{name}.{one}.seconds") for one in _READINGS)
        return sa.func.max(*(sa.func.coalesce(one, 0.0) for one in readings))

    return sa.case(
        (_from_check("$.reading.silence").is_not(None), edge("start") + edge("end")), else_=None
    )


def known_songs(
    session: Session, paths: Sequence[Path] | None = None, *, check_run_id: str | None = None
) -> tuple[KnownSong, ...]:
    """The songs of ``paths`` that the library has, in the order of their paths; None: all.

    ``check_run_id``: only songs that this check of the Sound workshop found ready. What it read of
    them counts first, and only it knows the silence at their ends."""

    origins, current_origin, verdict = origin_verdict_facts()
    checked = check_run_id is not None

    def read(found: Any, by_check: str | None) -> Any:
        return sa.func.coalesce(_from_check(by_check), found) if checked and by_check else found

    songs: Any = _inventory
    if checked:
        songs = sa.outerjoin(
            _checked, _inventory, _checked.c.source_path == _inventory.normalized_path
        )
    statement = (
        sa.select(
            read(_inventory.path, "$.row.path"),
            _inventory.title,
            _inventory.artist,
            _inventory.album,
            read(_inventory.duration_seconds, "$.row.before.seconds"),
            _inventory.bitrate,
            verdict,
            *(
                read(sa.func.json_extract(_profiles.c.profile_document, fact), by_check)
                for fact, by_check in _FACTS.items()
            ),
            _quiet_seconds() if checked else sa.null(),
        )
        .select_from(
            sa.outerjoin(sa.outerjoin(songs, _profiles, _current), origins, current_origin)
        )
        .where(
            sa.or_(
                _inventory.status.is_(None),
                _inventory.status.not_in(("unavailable", "missing", "error")),
            )
        )
        .order_by(_checked.c.source_path if checked else _inventory.normalized_path)
    )
    if checked:
        statement = statement.where(
            _checked.c.run_id == check_run_id, _from_check("$.row.status") == "ready"
        )
    if paths is None:
        if not checked:
            statement = statement.where(*library_files(session))
        return tuple(_songs(session.execute(statement)))
    keys = sorted({normalize_path(path) for path in paths})
    return tuple(
        song
        for batch in batched(keys, _BATCH)
        for song in _songs(session.execute(statement.where(_inventory.normalized_path.in_(batch))))
    )


def _songs(rows: Any) -> Iterator[KnownSong]:
    for row in rows:
        (path, title, artist, album, seconds, bitrate, verdict, codec, lossless, said) = row[:10]
        (loudness, wide, peak, cutoff, clipped, side, quiet) = row[10:]
        yield KnownSong(
            Path(path),
            title or "",
            artist or "",
            album or "",
            seconds,
            codec or "",
            None if lossless is None else bool(lossless),
            said or (bitrate / 1000 if bitrate else None),
            verdict in ("probably_lossy_origin", "upsampled"),
            loudness,
            wide,
            peak,
            cutoff,
            int(clipped or 0),
            silence_seconds=quiet,
            stereo_side_db=side,
        )
