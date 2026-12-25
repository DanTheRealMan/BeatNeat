"""Read-only check: past duplicate removals that kept a file made from a lossy one (0.9.9).

Before 0.9.9 the duplicate ranking could keep a FLAC file made from an MP3 or AAC file and remove a
real lossless copy for it. This script reads the removal journal and counts, among the completed
removals of a lossless file:

* ``kept_file_made_from_lossy``: BeatNeat's conversion journal says that the kept file was made
  from a lossy one (also after a rename or new tags); ``possibly``: another program changed it
  since its conversion;
* ``kept_file_ends_early``: the stored analysis of the kept file shows a clear cutoff. That is a
  hint only: many old recordings end there. ``same_audio``: the checksums in both FLAC headers are
  equal, so nothing was lost; ``other_audio``: they differ; ``not_compared``: a file is gone, can't
  be read or holds no checksum;
* ``kept_by_bit_depth_or_sample_rate``: the kept file won only by a higher bit depth or sample
  rate; ``detail_not_shown``: its stored analysis doesn't show that the detail is real, or there
  is none.

Each entry says where the removed file is: ``in_recovery``, ``restored``, ``recovery_file_missing``
or ``recycle_bin``. Look-alike removals name no kept file and are only counted. Removed M4A, WMA and
WavPack files are left out: their names don't say whether they are lossless.

The database is opened with SQLite's ``mode=ro`` and ``PRAGMA query_only``. Of the media files only
the headers of the FLAC pairs under ``kept_file_ends_early`` are read. The result has counts and
operation ids alone: no names, titles or paths.

Usage: ``uv run python scripts/check_lossy_made_removals.py --database <inventory.sqlite3>``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from beatneat.application.audio_origins import AudioOrigins, ScannedFile, flac_stream_md5
from beatneat.db.audio_origin_repository import AudioOriginRepository, KnownFile, moment_of
from beatneat.db.audio_quality_repository import AudioQualityStore, profile_key
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.audio_quality import STAGE_LABELS, QualitySettings
from beatneat.domain.duplicate_copies import lossless_suffix
from beatneat.domain.lossy_origin import early_end, resolution_is_real

# How a removal's journal says that the bit depth and the sample rate decided.
_BY_DETAIL: Final = f"the kept copy has {STAGE_LABELS['resolution.depth']}"
_STATES: Final = ("in_recovery", "restored", "recovery_file_missing", "recycle_bin")


def read_only_factory(database: Path) -> sessionmaker[Session]:
    """Sessions on a database that SQLite itself refuses to write to."""

    from beatneat.db import sqlite_library
    from beatneat.db.engine import register_sqlite_validation_functions

    sqlite_library.activate(None)
    module = sqlite_library.dbapi()
    uri = Path(os.path.abspath(database)).as_uri() + "?mode=ro"

    def connect() -> Any:
        connection = module.connect(uri, uri=True, timeout=60, check_same_thread=False)
        register_sqlite_validation_functions(connection)
        connection.execute("PRAGMA query_only=ON")
        return connection

    engine = create_engine("sqlite://", creator=connect, poolclass=QueuePool)
    return sessionmaker(engine, expire_on_commit=False)


class _Tally:
    """Operation ids by where the removed file is now."""

    def __init__(self) -> None:
        self.ids: dict[str, list[str]] = {state: [] for state in _STATES}

    def add(self, state: str, operation_id: str) -> None:
        self.ids[state].append(operation_id)

    def document(self) -> dict[str, Any]:
        return {
            "count": sum(map(len, self.ids.values())),
            "by_state": {state: len(ids) for state, ids in self.ids.items()},
            "operation_ids": {state: ids for state, ids in self.ids.items() if ids},
        }


def _state(
    operation_id: str,
    details: Mapping[str, Any],
    restored: set[str],
    exists: Callable[[str], bool],
) -> str:
    if operation_id in restored:
        return "restored"
    place = details.get("recovery_path")
    if details.get("destination") != "managed_recovery" or not isinstance(place, str):
        return "recycle_bin"
    return "in_recovery" if exists(place) else "recovery_file_missing"


def _same_audio(
    kept: str, details: Mapping[str, Any], checksum: Callable[[str], str | None]
) -> bool | None:
    """Whether both FLAC headers state the same audio; None when that can't be compared."""

    place = details.get("recovery_path")
    if details.get("destination") != "managed_recovery" or not isinstance(place, str):
        return None
    first = checksum(kept)
    second = None if first is None else checksum(place)
    return None if first is None or second is None else first == second


def check(
    factory: sessionmaker[Session],
    *,
    exists: Callable[[str], bool] = os.path.exists,
    checksum: Callable[[str], str | None] = flac_stream_md5,
) -> dict[str, Any]:
    """The counts and operation ids (see the module)."""

    removals: list[tuple[str, Any, dict[str, Any]]] = []
    restored: set[str] = set()
    unnamed = 0
    with factory() as session:
        for operation_id, kind, moment, document in session.execute(
            text(
                "SELECT operation_id, transaction_kind, occurred_at, payload_document "
                "FROM duplicate_recovery_events WHERE event_type = 'COMPLETED' ORDER BY sequence"
            )
        ):
            payload = json.loads(document)
            details = payload.get("details") or {}
            if kind == "duplicate_restore":
                parent = details.get("parent_operation_id")
                if isinstance(parent, str):
                    restored.add(parent)
                continue
            removed = str(details.get("path") or payload.get("source_path") or "")
            if not lossless_suffix(PureWindowsPath(removed).suffix):
                continue
            if details.get("duplicate_kept_path"):
                removals.append((str(operation_id), moment, {**details, "path": removed}))
            elif kind == "duplicate_remove":
                unnamed += 1
        repository = AudioOriginRepository(session)
        places = [
            (normalize_path(details[key]), moment_of(moment))
            for _operation, moment, details in removals
            for key in ("duplicate_kept_path", "path")
        ]
        ids = repository.records_at(places)
        records = repository.records(record_id for record_id in ids if record_id is not None)
    files = [None if record_id is None else records.get(record_id) for record_id in ids]
    kept_files = [file for file in files[::2] if file is not None]
    profiles = AudioQualityStore(factory).current(
        [(file.path, file.size_bytes, file.modified_time_ns) for file in kept_files]
    )
    # No header is read: a file changed by another program stays uncertain.
    origins = AudioOrigins(factory, stream_md5=lambda _path: None)

    def origin_of(file: KnownFile) -> Any:
        return origins.of(
            ScannedFile(file.record_id, file.path, file.size_bytes, file.modified_time_ns)
        )

    known, possible = _Tally(), _Tally()
    same, other, not_compared = _Tally(), _Tally(), _Tally()
    shown, not_shown = _Tally(), _Tally()
    record_gone = 0
    settings = QualitySettings()
    for (operation_id, _moment, details), kept, removed_file in zip(
        removals, files[::2], files[1::2], strict=True
    ):
        made = None if removed_file is None else origin_of(removed_file)
        if made is not None and made.certain:
            continue  # the removed file was made from a lossy one itself
        state = _state(operation_id, details, restored, exists)
        by_detail = str(details.get("duplicate_quality_reason") or "").startswith(_BY_DETAIL)
        if kept is None:
            record_gone += 1
            if by_detail:
                not_shown.add(state, operation_id)
            continue
        profile = profiles.get(profile_key(kept.path))
        found = origin_of(kept) if lossless_suffix(PureWindowsPath(kept.path).suffix) else None
        if found is not None and found.certain:
            known.add(state, operation_id)
        elif found is not None:
            possible.add(state, operation_id)
        elif early_end(profile, settings) is not None:
            equal = _same_audio(kept.path, details, checksum)
            tally = not_compared if equal is None else same if equal else other
            tally.add(state, operation_id)
        if by_detail:
            real = resolution_is_real(profile, settings.transcode_sensitivity)
            (shown if real else not_shown).add(state, operation_id)
    return {
        "lossless_files_removed": len(removals),
        "kept_file_made_from_lossy": {
            "by_the_conversion_journal": known.document(),
            "possibly": possible.document(),
        },
        "kept_file_ends_early": {
            "same_audio": same.document(),
            "other_audio": other.document(),
            "not_compared": not_compared.document(),
        },
        "kept_by_bit_depth_or_sample_rate": {
            "detail_shown": shown.document(),
            "detail_not_shown": not_shown.document(),
        },
        "kept_file_no_longer_known": record_gone,
        "look_alike_removals_without_a_kept_file": unnamed,
    }


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=str(__doc__).partition("\n")[0])
    parser.add_argument("--database", type=Path, required=True)
    chosen = parser.parse_args(arguments)
    if not chosen.database.is_file():
        parser.error("There is no database file at that place.")
    print(json.dumps(check(read_only_factory(chosen.database)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
