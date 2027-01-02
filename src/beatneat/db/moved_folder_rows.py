"""The library database's side of taking a moved music folder over, and of its Undo.

One mapping of songs (``_moving``: where each record was and where it is now) drives everything,
so that the Undo is the same work with the two places exchanged. All of it belongs to one
transaction of the caller: after an interruption either every song is at the new place or none.

What stands for a file (measurements, checks, research) names its size and time. The new file is
proven to be the same one, but a copy may have another time, so that is carried along too. Tables
that the inventory's triggers clear when a path or time changes are kept aside and put back.
``db/path_decisions.py`` says for each table why it is here or not.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Any, Final, NamedTuple
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from beatneat.db.data_generations import next_generation
from beatneat.db.duplicate_exclusion_repository import ExcludedCopy, exclusion_id
from beatneat.db.repositories import RETIRED_PATH_KEY_MARKER, retired_path_key
from beatneat.db.review_repository import PROVIDER_MATCHES_CURRENT_TAGS_REASON
from beatneat.domain.pipeline import confidence_band_for, release_confidence_band_for

MOVED_REASON: Final = "folder_moved"
REPLACED: Final = "Replaced by the same song from the folder that moved here."
_NO_MATCH: Final = "No provider-backed candidates met the acceptance threshold."
_ROWS: Final = 5_000

# Tables with a song's Library key: table, key column, the column with the path as it is shown,
# and whether the row has the file's modification time.
_KEYED: Final = (
    ("audio_quality_profiles", "normalized_path", "path", True),
    ("audio_trim_findings", "normalized_path", "path", True),
    ("audio_trim_findings", "copy_normalized_path", "copy_path", False),
    ("audio_trim_scans", "normalized_path", None, True),
    ("decode_verifications", "normalized_path", "path", True),
    ("file_check_memory", "normalized_path", None, True),
    ("intake_entries", "normalized_path", None, True),
    ("lossy_origin_results", "normalized_path", None, True),
    ("media_server_history_entries", "path_key", "local_path", False),
)
# Cleared by the inventory's triggers, and only accepted for the exact file.
_CLEARED: Final = ("track_measurements", "track_mood_observations", "measurement_decoder_evidence")


class Moving(NamedTuple):
    """One record, where it was and where it is now."""

    record: int
    old_key: str
    new_key: str
    old_path: str
    new_path: str
    size: int
    old_time: int
    new_time: int


def _run(session: Session, statement: str, rows: Any = None) -> Any:
    connection: Connection = session.connection()
    return (
        connection.exec_driver_sql(statement)
        if rows is None
        else connection.exec_driver_sql(statement, rows)
    )


def small_when_done(session: Session) -> None:
    """Call it before the transaction. SQLite keeps temporary tables in a file. That file shrinks
    with the commit then; otherwise closing the connection later deletes hundreds of megabytes and
    holds the whole program meanwhile."""

    _run(session, "PRAGMA temp.auto_vacuum=FULL")


def _fill(session: Session, name: str, rows: Iterable[Moving]) -> None:
    """A mapping as a temporary table with an index on both keys. The rows are made a part at a
    time: Python would look through 300,000 of them at once and hold the window meanwhile."""

    _run(session, f"DROP TABLE IF EXISTS temp.{name}")
    _run(
        session,
        f"CREATE TEMP TABLE {name}(record INTEGER PRIMARY KEY,old_key TEXT NOT NULL UNIQUE,"
        "new_key TEXT NOT NULL UNIQUE,old_path TEXT NOT NULL,new_path TEXT NOT NULL,"
        "name TEXT NOT NULL,size INTEGER NOT NULL,old_time INTEGER NOT NULL,"
        "new_time INTEGER NOT NULL,old_hash BLOB NOT NULL,new_hash BLOB NOT NULL)",
    )
    for some in batched(rows, _ROWS):
        _run(
            session,
            f"INSERT INTO temp.{name} VALUES (?,?,?,?,?,?,?,?,?,?,?)",  # nosec B608 - fixed names
            [
                (
                    row.record,
                    row.old_key,
                    row.new_key,
                    row.old_path,
                    row.new_path,
                    Path(row.new_path).name,
                    row.size,
                    row.old_time,
                    row.new_time,
                    _hash(row.old_key),
                    _hash(row.new_key),
                )
                for row in some
            ],
        )


def _hash(key: str) -> bytes:
    return hashlib.sha256(key.encode("utf-8")).digest()


def _rekey(session: Session, mapping: str) -> None:
    """Give every row that is kept by a song's key the new key."""

    for table, key, path, timed in _KEYED:
        values = [f"{key}=m.new_key"]
        if path is not None:
            values.append(f"{path}=m.new_path")
        if timed:
            values.append(
                "modified_time_ns=CASE WHEN t.modified_time_ns=m.old_time THEN m.new_time "
                "ELSE t.modified_time_ns END"
            )
        _run(
            session,
            f"UPDATE OR REPLACE {table} AS t SET {','.join(values)} "  # nosec B608 - fixed names
            f"FROM temp.{mapping} AS m WHERE t.{key}=m.old_key",
        )
    _run(
        session,
        "UPDATE intake_entries AS t SET library_path=m.new_path "  # nosec B608
        f"FROM temp.{mapping} AS m WHERE t.library_path=m.old_path",
    )
    _run(
        session,
        "UPDATE OR REPLACE provider_cache_entries AS t SET cache_key=m.new_key "  # nosec B608
        f"FROM temp.{mapping} AS m WHERE t.provider='sound-new-songs' AND t.cache_key=m.old_key",
    )
    _run(
        session,
        "UPDATE inventory_custom_tag_values AS t SET normalized_path=m.new_key,"  # nosec B608
        "modified_time_ns=CASE WHEN t.modified_time_ns=m.old_time THEN m.new_time "
        f"ELSE t.modified_time_ns END FROM temp.{mapping} AS m "
        "WHERE t.inventory_record_id=m.record AND t.normalized_path=m.old_key",
    )
    if _run(
        session,
        f"SELECT 1 FROM temp.{mapping} AS m JOIN file_comparisons AS t "  # nosec B608
        "ON t.inventory_record_id=m.record AND t.path_key=m.old_hash LIMIT 1",
    ).first():
        number = next_generation(session, "comparison_saves")
        _run(
            session,
            f"UPDATE file_comparisons AS t SET path_key=m.new_hash,generation={number:d},"  # nosec B608
            "modified_time_ns=CASE WHEN t.modified_time_ns=m.old_time THEN m.new_time "
            "ELSE t.modified_time_ns END,"
            "observed_mtime_ns=CASE WHEN t.observed_mtime_ns=m.old_time THEN m.new_time "
            f"ELSE t.observed_mtime_ns END FROM temp.{mapping} AS m "
            "WHERE t.inventory_record_id=m.record AND t.path_key=m.old_hash",
        )
    _exclusions(session, mapping)


def _exclusions(session: Session, mapping: str) -> None:
    """*Not duplicates*: the two songs are named in the order of their keys, and the row's ID is
    made of what tells the songs apart."""

    rows = _run(
        session,
        "SELECT e.id,e.remembered_at,e.entry_id,e.kept_mask,"
        "e.first_key,e.first_size,e.first_sha256,e.first_record_id,"  # nosec B608
        "coalesce(a.new_path,e.first_path),a.new_key,e.second_key,e.second_size,e.second_sha256,"
        "e.second_record_id,coalesce(b.new_path,e.second_path),b.new_key "
        "FROM duplicate_exclusions AS e "
        f"LEFT JOIN temp.{mapping} AS a ON a.old_key=e.first_key "
        f"LEFT JOIN temp.{mapping} AS b ON b.old_key=e.second_key "
        "WHERE a.record IS NOT NULL OR b.record IS NOT NULL",
    ).all()
    if not rows:
        return
    fresh = []
    for _old, remembered, entry, mask, *sides in rows:
        pair = sorted(
            (new_key or key, ExcludedCopy(path, size, digest, record))
            for key, size, digest, record, path, new_key in (sides[:6], sides[6:])
        )
        (one_key, one), (other_key, other) = pair
        # The bits follow the copies, even when their paths now sort in reverse.
        if one_key != (sides[5] or sides[0]):
            mask = ((mask & 1) << 1) | ((mask & 2) >> 1)
        fresh.append(
            (
                exclusion_id(one, other, entry),
                one_key,
                other_key,
                one.path,
                other.path,
                one.size_bytes,
                other.size_bytes,
                one.sha256,
                other.sha256,
                one.record_id,
                other.record_id,
                remembered,
                entry,
                mask,
            )
        )
    _run(session, "DELETE FROM duplicate_exclusions WHERE id=?", [(row[0],) for row in rows])
    _run(
        session,
        "INSERT INTO duplicate_exclusions (id,first_key,second_key,first_path,"
        "second_path,first_size,second_size,first_sha256,second_sha256,first_record_id,"
        "second_record_id,remembered_at,entry_id,kept_mask) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        fresh,
    )


def carry_songs(session: Session, songs: Iterable[Moving], *, move_id: str) -> None:
    """Rewrite where these records are. Their new keys must be free (``free_places``)."""

    _fill(session, "moving", songs)
    _run(session, "DROP TABLE IF EXISTS temp.kept_covers")
    _run(
        session,
        "CREATE TEMP TABLE kept_covers AS SELECT c.inventory_record_id AS record,c.stale_at "
        "FROM cover_facts AS c JOIN temp.moving AS m ON m.record=c.inventory_record_id "
        "WHERE m.old_time<>m.new_time AND c.size_bytes=m.size AND c.modified_time_ns=m.old_time",
    )
    for table in _CLEARED:
        _run(session, f"DROP TABLE IF EXISTS temp.kept_{table}")
        _run(
            session,
            f"CREATE TEMP TABLE kept_{table} AS SELECT t.* FROM {table} AS t "  # nosec B608
            "JOIN temp.moving AS m ON m.record=t.track_id "
            "WHERE t.size_bytes=m.size AND t.modified_time_ns=m.old_time",
        )
        _run(
            session,
            f"UPDATE temp.kept_{table} AS t SET modified_time_ns=m.new_time "  # nosec B608
            "FROM temp.moving AS m WHERE m.record=t.track_id AND m.old_time<>m.new_time",
        )
    _remember_places(session, "moving", MOVED_REASON, move_id)
    _rekey(session, "moving")
    _run(
        session,
        "UPDATE inventory_records AS t SET path=m.new_path,normalized_path=m.new_key,"
        "filename=m.name,modified_time_ns=m.new_time FROM temp.moving AS m WHERE t.id=m.record",
    )
    _run(
        session,
        "UPDATE identification_runs AS t SET source_modified_time_ns=m.new_time "
        "FROM temp.moving AS m WHERE t.inventory_record_id=m.record AND m.old_time<>m.new_time "
        "AND t.source_size_bytes=m.size AND t.source_modified_time_ns=m.old_time",
    )
    _run(
        session,
        "UPDATE cover_facts AS t SET modified_time_ns=m.new_time,stale_at=k.stale_at "
        "FROM temp.moving AS m,temp.kept_covers AS k "
        "WHERE t.inventory_record_id=m.record AND k.record=m.record",
    )
    for table in _CLEARED:
        # Rows of a song whose path and time stayed the same were not cleared.
        _run(session, f"INSERT OR REPLACE INTO {table} SELECT * FROM temp.kept_{table}")  # nosec B608
        _run(session, f"DROP TABLE temp.kept_{table}")
    _run(session, "DROP TABLE temp.kept_covers")


def _remember_places(session: Session, mapping: str, reason: str, move_id: str) -> None:
    """``inventory_path_history``: where each record was. A record that had lost its place to
    another one has its last real place there already."""

    _run(
        session,
        "INSERT INTO inventory_path_history (inventory_record_id,normalized_path,path,reason,"
        f"operation_id,recorded_at) SELECT record,old_key,old_path,?,?,? FROM temp.{mapping} "  # nosec B608
        "WHERE instr(old_key,?)=0 ORDER BY record",
        (
            reason,
            move_id,
            datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
            RETIRED_PATH_KEY_MARKER,
        ),
    )


# ---- records that are at the new place already --------------------------------------------------
_RECORD_STATE: Final = (
    "status",
    "error_message",
    "current_fingerprint_id",
    "current_identification_run_id",
    "fingerprint_state",
    "fingerprint_shared",
    "fingerprint_duration_seconds",
    "fingerprinted_at",
    "provider_lookup_state",
    "identification_state",
    "confidence_score",
    "recording_confidence_band",
    "release_confidence_score",
    "release_confidence_band",
    "review_state",
    "unresolved_reason",
    "candidate_count",
    "identified_at",
    "fingerprint_engine_version",
    "fingerprint_failure_kind",
    "fingerprint_decoded_share",
    "audio_integrity_state",
    "audio_integrity_summary",
    "audio_integrity_findings",
    "audio_integrity_version",
    "audio_integrity_checked_at",
)
# What ``repositories._reset_current_identification`` leaves of a record whose file is gone.
_WIPED: Final[Mapping[str, Any]] = {
    **dict.fromkeys(_RECORD_STATE[2:]),
    "fingerprint_state": "not_started",
    "fingerprint_shared": 0,
    "provider_lookup_state": "not_started",
    "identification_state": "not_started",
    "recording_confidence_band": "unmatched",
    "release_confidence_band": "unmatched",
    "review_state": "not_ready",
    "candidate_count": 0,
    "audio_integrity_state": "not_checked",
}


class Occupant(NamedTuple):
    """A record that had a song's new place before the song came there."""

    record: int
    key: str
    path: str
    before: dict[str, Any]


def occupants(session: Session, keys: Sequence[str]) -> list[Occupant]:
    """The records at these places now, with what an Undo needs to put them back."""

    found: list[Occupant] = []
    for some in batched(keys, _ROWS):
        rows = _run(
            session,
            f"SELECT id,normalized_path,path,{','.join(_RECORD_STATE)} "  # nosec B608
            "FROM inventory_records WHERE normalized_path IN (SELECT value FROM json_each(?))",
            (json.dumps(some),),
        )
        found.extend(
            Occupant(row[0], row[1], row[2], dict(zip(_RECORD_STATE, row[3:], strict=True)))
            for row in rows
        )
    return found


def free_places(
    session: Session, there: Sequence[Occupant], songs: Sequence[Moving], *, move_id: str
) -> None:
    """Take the records at the new places aside, with everything kept by their keys. They stay in
    the library database as records of files that are not there any more."""

    by_key = {row.key: row for row in there}

    def aside() -> Iterator[Moving]:
        for song in songs:
            row = by_key.get(song.new_key)
            record, path = (song.record, song.new_path) if row is None else (row.record, row.path)
            retired = retired_path_key(song.new_key, record)
            yield Moving(record, song.new_key, retired, path, path, 0, 0, 0)

    _fill(session, "aside", aside())
    _rekey(session, "aside")
    _run(
        session,
        "DELETE FROM temp.aside WHERE record IN (SELECT value FROM json_each(?))",
        (json.dumps([song.record for song in songs]),),
    )
    _remember_places(session, "aside", "superseded_row", move_id)
    _run(
        session,
        "UPDATE inventory_records AS t SET normalized_path=a.new_key,status='unavailable',"
        f"error_message=?,fingerprint=NULL,{_assigned(_WIPED)} "  # nosec B608
        "FROM temp.aside AS a WHERE t.id=a.record",
        (REPLACED, *_WIPED.values()),
    )


def _assigned(values: Iterable[str]) -> str:
    return ",".join(f"{name}=?" for name in values)


def put_back_occupants(
    session: Session, there: Sequence[Occupant], songs: Iterable[Moving]
) -> None:
    """The other way round, after the songs left."""

    by_key = {row.key: row for row in there}
    _fill(
        session,
        "aside",
        (
            Moving(
                row.record if (row := by_key.get(song.new_key)) else song.record,
                retired_path_key(song.new_key, row.record if row else song.record),
                song.new_key,
                row.path if row else song.new_path,
                row.path if row else song.new_path,
                0,
                0,
                0,
            )
            for song in songs
        ),
    )
    _rekey(session, "aside")
    for some in batched(there, _ROWS):
        # Its own copy of the fingerprint was not kept: the shared one is the same text.
        _run(
            session,
            f"UPDATE inventory_records SET normalized_path=?,{_assigned(_RECORD_STATE)} "  # nosec B608
            "WHERE id=?",
            [
                (
                    row.key,
                    *(
                        1
                        if name == "fingerprint_shared" and row.before["current_fingerprint_id"]
                        else row.before[name]
                        for name in _RECORD_STATE
                    ),
                    row.record,
                )
                for row in some
            ],
        )


# ---- songs that a scan had found gone -----------------------------------------------------------
def forget_absence(session: Session, records: Sequence[int]) -> None:
    """A scan that finds a song gone takes its current state off the record. The song is here
    again, so its state is made again from its own research and choices: those are all there."""

    _run(session, "DROP TABLE IF EXISTS temp.back")
    _run(
        session,
        "CREATE TEMP TABLE back(record INTEGER PRIMARY KEY,run TEXT,approved INTEGER)",
    )
    for some in batched(records, _ROWS):
        _run(session, "INSERT INTO temp.back(record) VALUES (?)", [(record,) for record in some])
    _run(
        session,
        # Without tags the reader names the kind of file.
        "UPDATE inventory_records SET error_message=NULL,status=CASE "
        "WHEN metadata_state<>'read' THEN 'discovered' "
        "WHEN title IS NULL AND artist IS NULL AND album IS NULL AND artwork_count=0 THEN "
        "CASE WHEN lower(filename) LIKE '%.mp3' OR lower(filename) LIKE '%.mp2' THEN 'no_id3' "
        "ELSE 'no_tags' END ELSE 'ok' END WHERE id IN (SELECT record FROM temp.back)",
    )
    # A choice that stands belongs to its own research, also when newer research came after it.
    _run(
        session,
        "UPDATE temp.back AS b SET run=c.identification_run_id,approved=1 "
        "FROM review_decisions AS d,identification_candidates AS c,identification_runs AS r,"
        "inventory_records AS i WHERE i.id=b.record AND i.current_identification_run_id IS NULL "
        "AND i.fingerprint_state='not_started' AND d.sequence=(SELECT max(sequence) "
        "FROM review_decisions WHERE inventory_record_id=b.record) AND d.decision='approved' "
        "AND c.id=d.candidate_id AND c.status='selected' AND c.inventory_record_id=b.record "
        "AND r.id=c.identification_run_id AND r.status='completed' "
        "AND r.source_size_bytes=i.size_bytes AND r.source_modified_time_ns=i.modified_time_ns",
    )
    _run(
        session,
        "UPDATE temp.back AS b SET run=(SELECT r.id FROM identification_runs AS r "
        "WHERE r.inventory_record_id=b.record AND r.status='completed' "
        "AND r.source_size_bytes=i.size_bytes AND r.source_modified_time_ns=i.modified_time_ns "
        "ORDER BY r.completed_at DESC,r.created_at DESC LIMIT 1),approved=0 "
        "FROM inventory_records AS i WHERE i.id=b.record AND b.run IS NULL "
        "AND i.current_identification_run_id IS NULL AND i.fingerprint_state='not_started'",
    )
    rows = _run(
        session,
        "SELECT b.record,b.run,b.approved,r.settled_values_json IS NOT NULL,r.completed_at,"
        "f.id,f.algorithm,f.duration_ms,f.generated_at,count(c.id),"
        "sum(c.status='selected'),sum(c.status='applied'),sum(c.status='rejected'),"
        "max(c.confidence_score),max(c.release_confidence_score) "
        "FROM temp.back AS b JOIN identification_runs AS r ON r.id=b.run "
        "LEFT JOIN fingerprints AS f ON f.id=r.fingerprint_id "
        "LEFT JOIN identification_candidates AS c ON c.identification_run_id=b.run "
        "GROUP BY b.record",
    )
    for found in batched(rows.all(), _ROWS):
        values = [(*_state(row), row[0]) for row in found]
        _run(
            session,
            f"UPDATE inventory_records SET fingerprint=NULL,{_assigned(_GIVEN_BACK)} WHERE id=?",  # nosec B608
            values,
        )
    _run(session, "DROP TABLE temp.back")


_GIVEN_BACK: Final = (
    "current_identification_run_id",
    "current_fingerprint_id",
    "fingerprint_state",
    "fingerprint_shared",
    "fingerprint_duration_seconds",
    "fingerprinted_at",
    "provider_lookup_state",
    "identification_state",
    "review_state",
    "unresolved_reason",
    "candidate_count",
    "confidence_score",
    "recording_confidence_band",
    "release_confidence_score",
    "release_confidence_band",
    "identified_at",
)


def _state(row: Sequence[Any]) -> tuple[Any, ...]:
    """The current state that belongs to a finished research run (see ``_GIVEN_BACK``)."""

    _record, run, approved, settled, completed, print_id, algorithm, duration, made = row[:9]
    count, selected, applied, rejected, confidence, release = row[9:]
    known = algorithm == "chromaprint"
    reason = None
    if applied:
        found, review, count = "identified", "not_ready", 0
    elif approved and selected:
        found, review = "identified", "approved"
    elif settled:
        found, review, reason = "identified", "not_ready", PROVIDER_MATCHES_CURRENT_TAGS_REASON
    elif not count:
        found, review, reason = "unresolved", "not_ready", _NO_MATCH
    elif rejected == count:
        found, review = "unresolved", "rejected"
    else:
        found, review = ("identified" if count == 1 else "ambiguous"), "required"
    return (
        run,
        print_id,
        "ready" if known else "failed",
        int(known),
        duration / 1000 if known else None,
        made if known else None,
        "completed",
        found,
        review,
        reason,
        count,
        confidence,
        confidence_band_for(confidence).value,
        release,
        release_confidence_band_for(release).value,
        completed if found == "identified" and review != "required" else None,
    )


def mark_absent(session: Session, before: Mapping[int, Mapping[str, Any]]) -> None:
    """For an Undo: these records had a file that was gone, as a scan leaves them."""

    names = ("status", "error_message")
    for some in batched(before.items(), _ROWS):
        _run(
            session,
            f"UPDATE inventory_records SET fingerprint=NULL,{_assigned((*names, *_WIPED))} "  # nosec B608
            "WHERE id=?",
            [
                (*(state[name] for name in names), *_WIPED.values(), record)
                for record, state in some
            ],
        )


_DECISION_ID: Final = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


# ---- choices ------------------------------------------------------------------------------------
_DECISION_COPY: Final = (
    "inventory_record_id",
    "candidate_id",
    "decision",
    "reason",
    "provider",
    "provider_recording_id",
    "provider_release_id",
    "proposed_title",
    "proposed_artist",
    "proposed_album",
    "confidence_score",
    "decided_at",
    "proposed_date",
    "proposed_genre",
    "proposed_composer",
    "proposed_producer",
    "proposed_publisher",
    "keep_current_filename",
    "origin",
    "proposed_lyrics",
    "kept_release_values_json",
    "review_choices_json",
)


def restate_approvals(session: Session) -> dict[str, str]:
    """An approval that waits for its Apply names the file it was given for, and the database
    refuses to apply it to another path. Say the same approval again for the new place. The first
    one stays in the history. Returns the new ID of each."""

    rows = _run(
        session,
        "SELECT d.id,i.path FROM temp.moving AS m JOIN inventory_records AS i ON i.id=m.record "
        "JOIN identification_candidates AS c "
        "ON c.identification_run_id=i.current_identification_run_id AND c.status='selected' "
        "JOIN review_decisions AS d ON d.sequence=(SELECT max(sequence) FROM review_decisions "
        "WHERE inventory_record_id=i.id AND candidate_id=c.id AND decision='approved') "
        "WHERE i.review_state='approved' AND d.path<>i.path ORDER BY d.sequence",
    ).all()
    if not rows:
        return {}
    batch = str(uuid4())
    fresh = {old: str(uuid4()) for old, _path in rows}
    names = ",".join(_DECISION_COPY)
    for some in batched(rows, _ROWS):
        _run(
            session,
            f"INSERT INTO review_decisions (id,batch_id,path,{names}) "  # nosec B608
            f"SELECT ?,?,?,{names} FROM review_decisions WHERE id=?",
            [(fresh[old], batch, path, old) for old, path in some],
        )
        _run(
            session,
            "INSERT INTO review_decision_clears (decision_id,fields_document,recorded_at) "
            "SELECT ?,fields_document,recorded_at FROM review_decision_clears WHERE decision_id=?",
            [(fresh[old], old) for old, _path in some],
        )
    # What an approval said about its cover is kept under its ID.
    for key, value in _run(
        session, "SELECT key,value FROM app_settings WHERE key LIKE 'saved-cover-%'"
    ).all():
        changed = _DECISION_ID.sub(lambda found: fresh.get(found[0], found[0]), value)
        if changed != value:
            session.execute(
                text("UPDATE app_settings SET value=:value WHERE key=:key"),
                {"key": key, "value": changed},
            )
    return fresh


def clear_up(session: Session) -> None:
    """Drop the working tables."""

    for name in ("moving", "aside"):
        _run(session, f"DROP TABLE IF EXISTS temp.{name}")


__all__ = [
    "MOVED_REASON",
    "REPLACED",
    "Moving",
    "Occupant",
    "carry_songs",
    "clear_up",
    "forget_absence",
    "free_places",
    "mark_absent",
    "occupants",
    "put_back_occupants",
    "restate_approvals",
    "small_when_done",
]
