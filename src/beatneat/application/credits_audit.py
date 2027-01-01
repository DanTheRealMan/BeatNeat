"""Credits lost by earlier writes: a read-only audit and the exact plan a repair writes (0.7.54).

Until 0.7.51 an ID3 write that managed ``producer`` replaced the whole involved-people frame (TIPL,
or IPLS of an ID3v2.3 tag) with the producer alone, dropping engineer, mix, DJ-mix and arranger
credits; every writer collapsed several producers into one "A; B" entry; until 0.7.54 a
multi-valued ID3 composer or publisher frame set to its own first value was replaced by that value
alone, and the Vorbis, MP4, APEv2 and ASF writers collapsed several composer or label values.
Under the "Database history only" backup policy most original bytes are gone; this audit finds the
files whose credits provably changed and plans an exact restoration from what evidence remains.

**Population.** A current inventory file is audited when a committed, not undone metadata write
of the tool (``file_apply`` ``COMMITTED``/``RECOVERED_COMMITTED``) produced it and some write of
its lineage (the chain of writes ending at the file: each write's source is the previous write's
target, cover writes included) set a composer, producer or publisher.

**Evidence** of the file's credits before the oldest such write, searched from the oldest write
of the lineage to the newest (the first found wins):

* ``journal_before_state``: the write's PREPARED event holds the source's tags (0.7.54 on);
* ``retained_backup``: the write's backup still holds exactly its recorded ``before`` bytes
  (size, then SHA-256);
* ``byte_identical_copy``: a current inventory file elsewhere holds exactly those bytes (same
  size, the audio window 256 KB before the end equal to the written file's, then SHA-256).

**Comparison** (``compare_credits``) of the evidence's credits with the file's now. The approved
writes managed composer, producer and publisher, so a field whose reader value changed (the
producer joined, the composer's first value) was changed on purpose and only its other entries
are compared; no write ever managed the other involved-people roles, so every one of them the
evidence has and the file lacks was lost. ``lost`` files get a ``CreditPlan``: ID3 files the
exact involved-people list (the evidence's pairs in order, the producer entries as the evidence
had them when the producer is unchanged, else the file's own, then any role added since) in the
frame the evidence used when the file is ID3v2.3, and the exact TCOM/TPUB values; the other
formats the exact composer, producer or label values.

**Statuses**: ``lost`` (repairable), ``ok`` (the evidence matches), ``unverifiable`` (no evidence;
``probable_collapse`` notes a "; " joined credit the tool wrote), ``changed_since_write`` (the
file is no longer what the tool's last write produced; left alone), ``unreadable``.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal, cast

from sqlalchemy import bindparam, select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.gui_yield import pause_for_gui, pausing_sql_reads, sort_pausing
from beatneat.application.parallel_work import ordered_map
from beatneat.application.worker_reads import (
    key_slices,
    read_connection,
    slice_count,
    slice_processes,
    worker_database,
)
from beatneat.application.write_history_progress import history_poll, history_row, reading_history
from beatneat.audio import tag_preservation
from beatneat.audio.credit_values import PRODUCER_ROLE, is_role, replace_role_entries
from beatneat.audio.formats import media_format_for_path
from beatneat.audio.id3_writer import (
    EXACT_GENRE_KEY,
    ID3V1_COMMENT_FIELD,
    MAX_EXACT_FRAMES,
    ExactCredits,
    InvolvedPeople,
    exact_frame_refusal,
    id3v1_comment_refusal,
)
from beatneat.audio.tag_preservation import CreditView, TagItem, TagSnapshot
from beatneat.db.compressed_text import journal_document_sql
from beatneat.db.left_out_files import UNUSABLE_STATES, LeftOut
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.filesystem.path_identity import mapped_drive_roots
from beatneat.filesystem.path_identity import path_key as shared_path_key
from beatneat.media_reads import read_slot

CREDITS_AUDIT_VERSION: Final = "credits-audit-v2"
type CreditStatus = Literal[
    "lost", "ok", "unverifiable", "changed_since_scan", "changed_since_write", "unreadable"
]
STATUSES: Final[tuple[str, ...]] = (
    "lost",
    "ok",
    "unverifiable",
    "changed_since_scan",
    "changed_since_write",
    "unreadable",
)
DEFAULT_ITEM_STATUSES: Final[tuple[str, ...]] = (
    "lost",
    "unverifiable",
    "changed_since_scan",
    "changed_since_write",
)
STATUS_MESSAGES: Final[dict[str, str]] = {
    "lost": (
        "Evidence of the file's original credits shows credits an earlier write dropped or "
        "collapsed; a repair writes them back exactly."
    ),
    "ok": "The evidence's credits are all in the file.",
    "unverifiable": (
        "No evidence of the original credits remains (no retained backup, no byte-identical "
        "copy, no journaled tags); what an earlier write dropped cannot be known."
    ),
    "changed_since_scan": (
        "The file changed after the last scan, so nobody knows its credits; it is not touched. "
        "Scan its folder, then check again."
    ),
    "changed_since_write": (
        "The file is no longer exactly what the tool's last write produced; it is left alone."
    ),
    "unreadable": "The file or its evidence could not be read.",
}
# 0.7.56: what each ``not_repaired`` code means and what the user can do about it. A code
# names a loss the evidence proves but the repair does not write back.
NOT_REPAIRED_REASONS: Final[dict[str, str]] = {
    "joined_frame_not_writable": (
        'An earlier ID3v2.3 save joined several values of an ID3 text frame with "/", and '
        "the frame is beyond what a repair writes back exactly: more than 64 values, a value "
        "over 32,768 characters (65,536 for the frame), a NUL character, a description over "
        "200 characters or a comment language that is not three characters, or the file's "
        "65th such frame. It stays joined. The evidence named in this item (a retained backup "
        "or a byte-identical copy) still holds the original values; copy them with a tag "
        "editor if they matter."
    ),
    "joined_frame_not_representable": (
        'An earlier ID3v2.3 save joined several values of an ID3 text frame with "/", and '
        "no ID3 text encoding stores these values so that they read back exactly (for example "
        "a lone UTF-16 surrogate). It stays joined. The evidence named in this item still "
        "holds the original values."
    ),
    "genre_values_not_writable": (
        'An earlier ID3v2.3 save joined the file\'s genres with "/", and they are beyond '
        "what a repair restores exactly: more than 64 genres, or one over 1,024 characters or "
        "with a NUL character. The genre stays joined; set the genres you want in Review."
    ),
    "genre_values_translated": (
        'An earlier ID3v2.3 save joined the file\'s genres with "/", and one of them is '
        'blank, padded with spaces, or an ID3v1 genre reference such as "(17)" or '
        '"17" that the reader would read as another name, so restoring them would change '
        "the managed genre. The genre stays joined; set the genres you want in Review."
    ),
    "genre_values_not_representable": (
        'An earlier ID3v2.3 save joined the file\'s genres with "/", and no ID3 text '
        "encoding stores them so that they read back exactly. The genre stays joined; set the "
        "genres you want in Review."
    ),
    "genre_values_joined": (
        'An earlier ID3v2.3 save joined the file\'s genres with "/". Restoring joined genres '
        "is off (Settings > Backups and recovery > Writes > Restore joined genres); turn it on "
        "and audit again to plan the repair. Reports of older BeatNeat versions name every "
        "joined genre this way."
    ),
    "id3v1_comment": (
        "An earlier save emptied the comment of the file's ID3v1 trailer (the trailer is rebuilt "
        "from the ID3v2 tag, and no ID3v2 frame holds it). Restoring it is off (Settings > "
        "Backups and recovery > Writes > Restore ID3v1 comments); turn it on and audit again to "
        "plan the repair. Reports of older BeatNeat versions name every emptied comment this "
        "way."
    ),
    "id3v1_comment_not_writable": (
        "An earlier save emptied the comment of the file's ID3v1 trailer, and the evidence's "
        "comment does not fit the trailer exactly (over 30 characters, a NUL character or a "
        "character outside Latin-1). It stays empty; the evidence named in this item still "
        "holds it."
    ),
    "id3v1_trailer_missing": (
        "An earlier save emptied the comment of the file's ID3v1 trailer, and the file no "
        "longer has an ID3v1 trailer at all: a repair rewrites a trailer but never adds one, "
        "so the comment is not restored. The evidence named in this item still holds it."
    ),
}


def not_repaired_reasons(codes: Iterable[str]) -> list[dict[str, str]]:
    """Each ``not_repaired`` code with what it means and what to do (0.7.56)."""

    return [
        {
            "code": str(code),
            "message": NOT_REPAIRED_REASONS.get(
                str(code), "A loss the repair does not write back."
            ),
        }
        for code in codes
    ]


@dataclass(frozen=True, slots=True)
class RepairScope:
    """Which 0.7.56 restorations a repair plans (settings ``credits_restore_genres`` and
    ``credits_restore_id3v1_comment``); off, the loss is named ``genre_values_joined`` or
    ``id3v1_comment`` as before."""

    restore_genres: bool = True
    restore_id3v1_comment: bool = True


DEFAULT_REPAIR_SCOPE: Final = RepairScope()

_BATCH: Final = 500
_WINDOW_BEFORE_END: Final = 256 * 1024
_WINDOW_SIZE: Final = 64 * 1024
_MAX_CHAIN: Final = 64
MAX_READ_WORKERS: Final = 8


@dataclass(frozen=True, slots=True)
class JournalWrite:
    """One committed, not undone write of the tool (metadata or cover)."""

    operation_id: str
    sequence: int
    kind: Literal["metadata", "cover"]
    occurred_at: str
    source: str
    target: str
    backup: str | None
    before_size: int
    before_sha256: str
    after_size: int | None
    after_modified_time_ns: int | None
    after_sha256: str | None
    credit_fields: tuple[str, ...] = ()
    # 0.8.37 (part SC): the tags the file had before the write (its PREPARED event's
    # ``tag_before_state``) as compact JSON text, parsed only when :attr:`before_state` is read.
    # A journal of 150,000 writes carries as many snapshots, and only the few an audit reaches
    # are read: as text a worker's slice crosses to this process as short strings (unpickling
    # the parsed documents took most of a 17 s whole-journal read on production's copy).
    before_state_text: str | None = None

    @property
    def before_state(self) -> dict[str, Any] | None:
        """The tags the file had before the write (None: the write journaled none)."""

        return parse_before_state(self.before_state_text)

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "kind": self.kind,
            "occurred_at": self.occurred_at,
            "credit_fields": list(self.credit_fields),
            "journaled_before_state": self.before_state_text is not None,
        }


@dataclass(slots=True)
class WriteJournal:
    """The tool's committed writes by target path (normalized), oldest first."""

    by_target: dict[str, list[JournalWrite]] = field(default_factory=dict)
    writes_read: int = 0
    undone: int = 0
    roots: tuple[tuple[str, str], ...] = ()


def _mapped_drive_roots() -> tuple[tuple[str, str], ...]:
    """(casefolded UNC root, drive root) of each mapped network drive (Windows)."""

    return mapped_drive_roots()


def path_key(path: str | Path, roots: tuple[tuple[str, str], ...] = ()) -> str:
    """A write's path as the inventory spells it: a UNC path under a mapped drive becomes the
    drive's spelling (cover writes journal the resolved UNC path), then normalized (shared with
    the 0.7.55 superseded rules: ``filesystem/path_identity``)."""

    return shared_path_key(path, roots)


def _json(value: object) -> dict[str, Any] | None:
    if not isinstance(value, str):
        return None
    try:
        document = json.loads(value)
    except (TypeError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def _undone(session: Session, table: str, kind: str) -> set[str]:
    return {
        str(row[0])
        for row in session.execute(
            text(
                f"SELECT parent_operation_id FROM {table} "  # nosec B608 # table is one of the two fixed journal names; kind is bound
                "WHERE transaction_kind = :kind AND parent_operation_id IS NOT NULL "
                "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')"
            ),
            {"kind": kind},
        )
    }


# 0.8.x (unreleased; part Z): a journal payload is text or compressed (migration 0091).
_DOCUMENT: Final = journal_document_sql()
_FILE_COMMITS: Final = (
    "FROM file_transaction_events WHERE transaction_kind = 'file_apply' "
    "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')"
)
_COVER_COMMITS: Final = (
    "FROM artwork_transaction_events WHERE transaction_kind = 'artwork_apply' "
    "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')"
)


def _before_state(payload_document: object) -> str | None:
    """A PREPARED event's tag snapshot as compact JSON text (None: it holds none); 0.8.37 (part
    SC): the text a :class:`JournalWrite` keeps, parsed back by :func:`parse_before_state` into
    exactly the document the payload held (JSON text round-trips a JSON document unchanged)."""

    payload = _json(payload_document)
    state = None if payload is None else payload.get("tag_before_state")
    if not isinstance(state, dict):
        return None
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"))


def parse_before_state(value: str | None) -> dict[str, Any] | None:
    """A :class:`JournalWrite`'s tag snapshot text as its document (None for None)."""

    if value is None:
        return None
    document = json.loads(value)
    return document if isinstance(document, dict) else None


def _metadata_write(
    operation: str,
    sequence: object,
    occurred_at: object,
    payload_document: object,
    states: dict[str, str],
) -> JournalWrite | None:
    """One committed metadata write as the journal keeps it (``None``: not a usable write)."""

    payload = _json(payload_document)
    manifest = None if payload is None else _json(payload.get("manifest_document"))
    before = None if payload is None else payload.get("before")
    after = None if payload is None else payload.get("after")
    if payload is None or manifest is None or not isinstance(before, dict):
        return None
    managed = manifest.get("managed_values")
    managed = managed if isinstance(managed, dict) else {}
    return JournalWrite(
        operation_id=operation,
        sequence=int(cast(int, sequence)),
        kind="metadata",
        occurred_at=str(occurred_at),
        source=str(payload.get("source")),
        target=str(payload.get("target")),
        backup=payload.get("backup") if isinstance(payload.get("backup"), str) else None,
        before_size=int(before.get("size_bytes", -1)),
        before_sha256=str(before.get("sha256_hex", "")),
        after_size=None if not isinstance(after, dict) else after.get("size_bytes"),
        after_modified_time_ns=(
            None if not isinstance(after, dict) else after.get("modified_time_ns")
        ),
        after_sha256=None if not isinstance(after, dict) else after.get("sha256_hex"),
        credit_fields=tuple(
            name for name in ("composer", "producer", "publisher") if managed.get(name) is not None
        ),
        before_state_text=states.get(operation),
    )


def _cover_write(
    operation: str, sequence: object, occurred_at: object, payload_document: object
) -> JournalWrite | None:
    """One committed cover write as the journal keeps it (``None``: not a usable write)."""

    payload = _json(payload_document)
    if payload is None:
        return None
    before = payload.get("before")
    after = payload.get("after")
    source = payload.get("source_path")
    if not isinstance(before, dict) or not isinstance(source, str):
        return None
    return JournalWrite(
        operation_id=operation,
        # Cover events have their own sequence; order them by time with the metadata writes
        # (sequence breaks ties within one table).
        sequence=int(cast(int, sequence)),
        kind="cover",
        occurred_at=str(occurred_at),
        source=source,
        target=source,
        backup=(
            payload.get("backup_path") if isinstance(payload.get("backup_path"), str) else None
        ),
        before_size=int(before.get("size_bytes", -1)),
        before_sha256=str(before.get("sha256", "")),
        after_size=None if not isinstance(after, dict) else after.get("size_bytes"),
        after_modified_time_ns=(
            None if not isinstance(after, dict) else after.get("modified_time_ns")
        ),
        after_sha256=None if not isinstance(after, dict) else after.get("sha256"),
    )


def _write_order(write: JournalWrite) -> tuple[str, str, int]:
    return (write.occurred_at, write.kind, write.sequence)


@pausing_sql_reads
def load_write_journal(
    session_factory: sessionmaker[Session],
    *,
    before_states: bool = True,
    processes: int | None = None,
) -> WriteJournal:
    """Every committed, not undone metadata and cover write (read-only).

    ``before_states`` False (0.8.12, the duplicates audit): the writes without the tags each
    file had before them (``JournalWrite.before_state`` None), which only the credits and
    comment repairs read; the same writes, chains and order, without parsing every prepared
    event's tag snapshot.

    0.8.36 (part RC): a journal of :data:`~beatneat.application.worker_reads.MINIMUM_ROWS`
    events or more is decoded in ``processes`` worker processes (default: the
    ``worker_processes`` setting), by slices of its sequence (``_journal_slice``); this process
    takes the slices in order and keeps exactly the writes, order and chains the one read below
    gives (175,000 committed applies on production: 48 s on one core before)."""

    database = worker_database(session_factory)
    if database is not None:
        parallel = _load_write_journal_in_workers(
            session_factory, database, before_states=before_states, processes=processes
        )
        if parallel is not None:
            return parallel
    journal = WriteJournal()
    writes: list[JournalWrite] = []
    with session_factory() as session, reading_history(session):
        undone = _undone(session, "file_transaction_events", "file_undo")
        undone_covers = _undone(session, "artwork_transaction_events", "artwork_undo")
        journal.undone = len(undone) + len(undone_covers)
        states: dict[str, str] = {}
        for operation_id, payload_document in (
            session.execute(
                text(
                    f"SELECT operation_id, {_DOCUMENT} FROM file_transaction_events "  # nosec B608 # fixed column expression
                    "WHERE transaction_kind = 'file_apply' AND event_type = 'PREPARED' "
                    f"AND json_type({_DOCUMENT}, '$.tag_before_state') = 'object'"
                )
            )
            if before_states
            else ()
        ):
            # 0.8.34 (part SB): a whole-journal read (290,000 documents on production, each
            # decompressed and parsed) leaves the GIL to a busy GUI thread between rows.
            pause_for_gui()
            history_row()
            state = _before_state(payload_document)
            if state is not None:
                states[str(operation_id)] = state
        seen: set[str] = set()
        for operation_id, sequence, occurred_at, payload_document in session.execute(
            text(
                f"SELECT operation_id, sequence, occurred_at, {_DOCUMENT} "  # nosec B608 # fixed column expression
                + _FILE_COMMITS
                + " ORDER BY sequence"
            )
        ):
            pause_for_gui()
            history_row()
            operation = str(operation_id)
            journal.writes_read += 1
            if operation in undone or operation in seen:
                continue
            write = _metadata_write(operation, sequence, occurred_at, payload_document, states)
            if write is None:
                continue
            seen.add(operation)
            writes.append(write)
        for operation_id, sequence, occurred_at, payload_document in session.execute(
            text(
                f"SELECT operation_id, sequence, occurred_at, {_DOCUMENT} "  # nosec B608 # fixed column expression
                + _COVER_COMMITS
                + " ORDER BY sequence"
            )
        ):
            pause_for_gui()
            history_row()
            operation = str(operation_id)
            if operation in undone_covers or operation in seen:
                continue
            write = _cover_write(operation, sequence, occurred_at, payload_document)
            if write is None:
                continue
            seen.add(operation)
            writes.append(write)
    sort_pausing(writes, _write_order)  # 0.8.35 (part QB): 231,000 writes on production
    journal.roots = _mapped_drive_roots()
    for write in writes:
        pause_for_gui()
        history_row()
        journal.by_target.setdefault(path_key(write.target, journal.roots), []).append(write)
    return journal


# -- the whole journal decoded in worker processes (0.8.36, part RC) --------------------
#
# A slice is (kind, database, first sequence, last sequence, before states, mapped drive roots);
# its worker reads, in sequence order on its own read connection, the slice's committed events
# (each returned as (operation, its write or None, the write's ``path_key``)) and, for metadata
# writes, the slice's PREPARED tag snapshots. Every slice is a range of the sequence read
# through the (event type, sequence) index, as the one read does: looking the snapshots up by
# operation instead walked every PREPARED event per batch of operations.

type _JournalSlice = tuple[str, str, int, int, bool, tuple[tuple[str, str], ...]]
type _SliceRow = tuple[str, JournalWrite | None, str | None]


def _journal_slice(task: _JournalSlice) -> tuple[dict[str, str], list[_SliceRow]]:
    """In a worker: one slice of a journal, decoded (see above); 0.8.37 (part SC): each tag
    snapshot as its text (``_before_state``), so the slice crosses back as short strings."""

    kind, database, low, high, before_states, roots = task
    states: dict[str, str] = {}
    found: list[_SliceRow] = []
    with read_connection(database) as connection:
        if kind == "file" and before_states:
            for operation_id, payload_document in connection.execute(
                f"SELECT operation_id, {_DOCUMENT} FROM file_transaction_events "  # nosec B608 # fixed column expression
                "WHERE transaction_kind = 'file_apply' AND event_type = 'PREPARED' "
                "AND sequence BETWEEN ? AND ? "
                f"AND json_type({_DOCUMENT}, '$.tag_before_state') = 'object' "
                "ORDER BY sequence",
                (low, high),
            ):
                state = _before_state(payload_document)
                if state is not None:
                    states[str(operation_id)] = state
        commits = _COVER_COMMITS if kind == "cover" else _FILE_COMMITS
        for operation_id, sequence, occurred_at, payload_document in connection.execute(
            f"SELECT operation_id, sequence, occurred_at, {_DOCUMENT} "  # nosec B608 # fixed column expression and clause
            + commits
            + " AND sequence BETWEEN ? AND ? ORDER BY sequence",
            (low, high),
        ):
            operation = str(operation_id)
            write = (
                _cover_write(operation, sequence, occurred_at, payload_document)
                if kind == "cover"
                else _metadata_write(operation, sequence, occurred_at, payload_document, {})
            )
            found.append(
                (operation, write, None if write is None else path_key(write.target, roots))
            )
    return states, found


def _load_write_journal_in_workers(
    session_factory: sessionmaker[Session],
    database: str,
    *,
    before_states: bool,
    processes: int | None,
) -> WriteJournal | None:
    """``load_write_journal`` with the decoding in worker processes; None: read it here."""

    with session_factory() as session, reading_history(session):
        undone = _undone(session, "file_transaction_events", "file_undo")
        undone_covers = _undone(session, "artwork_transaction_events", "artwork_undo")
        file_low, file_high, file_rows = session.execute(
            text(
                "SELECT coalesce(min(sequence), 0), coalesce(max(sequence), -1), count(*) "
                "FROM file_transaction_events"
            )
        ).one()
        cover_low, cover_high, cover_rows = session.execute(
            text(
                "SELECT coalesce(min(sequence), 0), coalesce(max(sequence), -1), count(*) "
                "FROM artwork_transaction_events"
            )
        ).one()
    count = slice_processes(int(file_rows) + int(cover_rows), processes)
    if count <= 1:
        return None
    roots = _mapped_drive_roots()
    tasks: list[_JournalSlice] = [
        ("file", database, low, high, before_states, roots)
        for low, high in key_slices(
            int(file_low), int(file_high), slice_count(int(file_rows), count)
        )
    ] + [
        ("cover", database, low, high, False, roots)
        for low, high in key_slices(
            int(cover_low), int(cover_high), slice_count(int(cover_rows), count)
        )
    ]
    journal = WriteJournal(undone=len(undone) + len(undone_covers), roots=roots)
    states: dict[str, str] = {}
    keyed: list[tuple[JournalWrite, str]] = []
    seen: set[str] = set()
    for task, (slice_states, rows) in zip(
        tasks,
        ordered_map(
            _journal_slice,
            tasks,
            processes=count,
            chunk_size=1,
            minimum_items=2,
            pause=pause_for_gui,
            should_stop=history_poll,
        ),
        strict=True,
    ):
        states.update(slice_states)  # in sequence order: the last snapshot of an operation wins
        cover = task[0] == "cover"
        for operation, write, key in rows:
            pause_for_gui()
            history_row()
            if not cover:
                journal.writes_read += 1
            if operation in (undone_covers if cover else undone) or operation in seen:
                continue
            if write is None or key is None:
                continue
            seen.add(operation)
            keyed.append((write, key))
    for write, _key in keyed:
        pause_for_gui()
        history_row()
        state = None if write.kind == "cover" else states.get(write.operation_id)
        if state is not None:
            # The write came over from its worker a moment ago and nothing else holds it yet: its
            # snapshot is set in place (as ``_metadata_write`` sets it in the one read).
            object.__setattr__(write, "before_state_text", state)
    sort_pausing(keyed, lambda pair: _write_order(pair[0]))
    for write, key in keyed:
        pause_for_gui()
        history_row()
        journal.by_target.setdefault(key, []).append(write)
    return journal


# -- the journal narrowed to some paths (0.8.10) ----------------------------------------
#
# Planning one group's removal asked for the tag history of a few files, but read and parsed the
# whole write journal (290,437 JSON documents on a production-size library: 13-22 s a plan). A
# ``JournalIndex`` holds only each committed write's target and source path, read in SQL (about
# 1.8 s there) and kept until the journal changes; ``extend_write_journal`` then reads and parses
# exactly the writes ``chain_of`` can reach from the paths asked about, with the same code as
# ``load_write_journal``, so every chain is the one the whole journal gives.

type JournalGeneration = tuple[int, int, int, int]


def journal_generation(session: Session) -> JournalGeneration:
    """Changes with every journaled event (appended or pruned) of either transaction journal."""

    file_last, file_count = session.execute(
        text("SELECT coalesce(max(sequence), 0), count(*) FROM file_transaction_events")
    ).one()
    cover_last, cover_count = session.execute(
        text("SELECT coalesce(max(sequence), 0), count(*) FROM artwork_transaction_events")
    ).one()
    return (int(file_last), int(file_count), int(cover_last), int(cover_count))


def name_key(path: str) -> str:
    """The last part of a path as ``path_key`` spells it (or "" when it has none): two paths with
    the same ``path_key`` always have the same name key, so the names find every candidate."""

    stripped = path.rstrip("\\/")
    name = stripped[max(stripped.rfind("\\"), stripped.rfind("/")) + 1 :].rstrip(". ")
    return os.path.normcase(name) if name else ""


@dataclass(frozen=True, slots=True)
class JournalIndex:
    """Each committed write's raw target and source paths by operation (read-only)."""

    generation: JournalGeneration
    # operation -> its committed events' (target, source), oldest first.
    events: dict[str, tuple[tuple[str, str], ...]]
    # name key of a target -> the operations writing a file of that name.
    by_name: dict[str, frozenset[str]]
    # Operations whose target has no name key: candidates for every path.
    unnamed: frozenset[str]
    # The operations of the cover journal (the others are metadata writes).
    covers: frozenset[str]
    undone: frozenset[str]
    undone_covers: frozenset[str]

    def candidates(self, key: str) -> Iterable[str]:
        yield from self.by_name.get(name_key(key), frozenset())
        yield from self.unnamed


_VALID: Final = (
    "CASE WHEN json_valid(" + _DOCUMENT + ") THEN json_extract(" + _DOCUMENT + ", '{}') END"
)
_FILE_PATHS: Final = (
    f"SELECT operation_id, {_VALID.format('$.target')}, {_VALID.format('$.source')} "  # nosec B608 # fixed JSON paths
    + _FILE_COMMITS
    + " ORDER BY sequence"
)
_COVER_PATHS: Final = (
    f"SELECT operation_id, {_VALID.format('$.source_path')} "  # nosec B608 # fixed JSON path
    + _COVER_COMMITS
    + " ORDER BY sequence"
)


# What a write did to its file's bytes, as one JSON array (each payload is unpacked once).
_FILE_SIZES: Final = _VALID.replace(
    "'{}'",
    "'$.before.size_bytes', '$.before.sha256_hex', '$.after.size_bytes', "
    "'$.after.sha256_hex', '$.after.modified_time_ns'",
)
_COVER_SIZES: Final = _VALID.replace(
    "'{}'",
    "'$.before.size_bytes', '$.before.sha256', '$.after.size_bytes', "
    "'$.after.sha256', '$.after.modified_time_ns'",
)

type WriteSizes = tuple[str, str, int, int, str | None, int | None, str | None, int | None]


@pausing_sql_reads
def read_write_sizes(
    session_factory: sessionmaker[Session],
    index: JournalIndex,
    operations: Sequence[str] | None = None,
) -> dict[str, WriteSizes]:
    """For each write of both journals (or only of ``operations``) its time, kind, sequence, and
    its file's size and SHA-256 before and after it, with the date after it (0.9.10). Undone
    writes are left out. No tags are read."""

    found: dict[str, WriteSizes] = {}
    for kind, commits, sizes, undone in (
        ("metadata", _FILE_COMMITS, _FILE_SIZES, index.undone),
        ("cover", _COVER_COMMITS, _COVER_SIZES, index.undone_covers),
    ):
        wanted = (
            None
            if operations is None
            else [item for item in operations if (item in index.covers) == (kind == "cover")]
        )
        for batch in (None,) if wanted is None else _batches(wanted):
            marks = "" if batch is None else ", ".join("?" * len(batch))
            with session_factory() as session:
                cursor = session.connection().connection.cursor()
                try:
                    cursor.execute(
                        f"SELECT operation_id, sequence, occurred_at, {sizes} "  # nosec B608 # fixed JSON paths and clause, bound ids
                        + commits
                        + (f" AND operation_id IN ({marks})" if marks else "")
                        + " ORDER BY sequence",
                        batch or [],
                    )
                    while rows := cursor.fetchmany(_BATCH):
                        for operation_id, sequence, occurred_at, document in rows:
                            pause_for_gui()
                            operation = str(operation_id)
                            if operation in undone or operation in found or document is None:
                                continue
                            before, before_sha, after, after_sha, modified = json.loads(document)
                            found[operation] = (
                                str(occurred_at),
                                kind,
                                int(sequence),
                                -1 if before is None else int(before),
                                before_sha or None,
                                after,
                                after_sha or None,
                                modified,
                            )
                finally:
                    cursor.close()
    return found


@pausing_sql_reads
def _fetch_all(session_factory: sessionmaker[Session], sql: str) -> list[tuple[Any, ...]]:
    """One read on its own connection, as the driver's plain tuples (many rows, little work)."""

    with session_factory() as session:
        cursor = session.connection().connection.cursor()
        try:
            cursor.execute(sql)
            return [tuple(row) for row in cursor.fetchall()]
        finally:
            cursor.close()


def _fetch_undone(session_factory: sessionmaker[Session]) -> tuple[set[str], set[str]]:
    with session_factory() as session:
        return (
            _undone(session, "file_transaction_events", "file_undo"),
            _undone(session, "artwork_transaction_events", "artwork_undo"),
        )


def _target_name(target: str, spelled: dict[str, str]) -> str:
    """``name_key`` of a target's last part, each distinct part spelled once."""

    stripped = target.rstrip("\\/")
    raw = stripped[max(stripped.rfind("\\"), stripped.rfind("/")) + 1 :]
    name = spelled.get(raw)
    if name is None:
        name = spelled[raw] = name_key(raw)
    return name


def _index_slice(task: tuple[str, str, int, int]) -> list[tuple[str, str, str, str]]:
    """In a worker (0.8.36, part RC): one slice of the journal index's committed events, in
    sequence order, as (operation, target, source, the target's name key)."""

    kind, database, low, high = task
    spelled: dict[str, str] = {}
    found: list[tuple[str, str, str, str]] = []
    with read_connection(database) as connection:
        if kind == "cover":
            for operation_id, source in connection.execute(
                f"SELECT operation_id, {_VALID.format('$.source_path')} "  # nosec B608 # fixed JSON path and clause
                + _COVER_COMMITS
                + " AND sequence BETWEEN ? AND ? ORDER BY sequence",
                (low, high),
            ):
                path = str(source)
                found.append((str(operation_id), path, path, _target_name(path, spelled)))
            return found
        for operation_id, target, source in connection.execute(
            f"SELECT operation_id, {_VALID.format('$.target')}, {_VALID.format('$.source')} "  # nosec B608 # fixed JSON paths and clause
            + _FILE_COMMITS
            + " AND sequence BETWEEN ? AND ? ORDER BY sequence",
            (low, high),
        ):
            path = str(target)
            found.append((str(operation_id), path, str(source), _target_name(path, spelled)))
    return found


def _read_journal_index_in_workers(
    session_factory: sessionmaker[Session],
    generation: JournalGeneration,
    database: str,
    processes: int | None,
) -> JournalIndex | None:
    """``read_journal_index`` decoded in worker processes (0.8.36, part RC); None: here."""

    with session_factory() as session:
        file_low, file_high, file_rows = session.execute(
            text(
                "SELECT coalesce(min(sequence), 0), coalesce(max(sequence), -1), count(*) "
                "FROM file_transaction_events"
            )
        ).one()
        cover_low, cover_high, cover_rows = session.execute(
            text(
                "SELECT coalesce(min(sequence), 0), coalesce(max(sequence), -1), count(*) "
                "FROM artwork_transaction_events"
            )
        ).one()
    count = slice_processes(int(file_rows) + int(cover_rows), processes)
    if count <= 1:
        return None
    undone_files, undone_covers = _fetch_undone(session_factory)
    tasks = [
        ("file", database, low, high)
        for low, high in key_slices(
            int(file_low), int(file_high), slice_count(int(file_rows), count)
        )
    ] + [
        ("cover", database, low, high)
        for low, high in key_slices(
            int(cover_low), int(cover_high), slice_count(int(cover_rows), count)
        )
    ]
    events: dict[str, list[tuple[str, str]]] = {}
    names: dict[str, set[str]] = {}
    unnamed: set[str] = set()
    covers: set[str] = set()
    for task, rows in zip(
        tasks,
        ordered_map(
            _index_slice, tasks, processes=count, chunk_size=1, minimum_items=2, pause=pause_for_gui
        ),
        strict=True,
    ):
        cover = task[0] == "cover"
        for operation, target, source, name in rows:
            pause_for_gui()
            if cover:
                covers.add(operation)
            events.setdefault(operation, []).append((target, source))
            if name:
                names.setdefault(name, set()).add(operation)
            else:
                unnamed.add(operation)
    return JournalIndex(
        generation=generation,
        events={operation: tuple(pairs) for operation, pairs in events.items()},
        by_name={name: frozenset(operations) for name, operations in names.items()},
        unnamed=frozenset(unnamed),
        covers=frozenset(covers),
        undone=frozenset(undone_files),
        undone_covers=frozenset(undone_covers),
    )


def read_journal_index(
    session_factory: sessionmaker[Session],
    generation: JournalGeneration,
    *,
    parallel: bool = True,
    processes: int | None = None,
) -> JournalIndex:
    """The index of both journals: the three reads run side by side on their own connections
    (SQLite reads them in parallel), then each distinct file name is spelled once.

    0.8.36 (part RC): a journal of ``worker_reads.MINIMUM_ROWS`` events or more is decoded in
    ``processes`` worker processes (default: the ``worker_processes`` setting), by slices of its
    sequence, the name keys spelled there too; the same index (Compare copies reads it while it
    compares: on threads its decoding held the window's interpreter lock)."""

    database = worker_database(session_factory) if parallel else None
    if database is not None:
        built = _read_journal_index_in_workers(session_factory, generation, database, processes)
        if built is not None:
            return built
    if parallel:
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="journal-index") as pool:
            file_rows = pool.submit(_fetch_all, session_factory, _FILE_PATHS)
            cover_rows = pool.submit(_fetch_all, session_factory, _COVER_PATHS)
            undone = pool.submit(_fetch_undone, session_factory)
            files, cover_paths, (undone_files, undone_covers) = (
                file_rows.result(),
                cover_rows.result(),
                undone.result(),
            )
    else:
        files = _fetch_all(session_factory, _FILE_PATHS)
        cover_paths = _fetch_all(session_factory, _COVER_PATHS)
        undone_files, undone_covers = _fetch_undone(session_factory)
    events: dict[str, list[tuple[str, str]]] = {}
    names: dict[str, set[str]] = {}
    unnamed: set[str] = set()
    covers: set[str] = set()
    spelled: dict[str, str] = {}

    def add(operation: str, target: str, source: str) -> None:
        pause_for_gui()  # 0.8.35 (part QB): 175,000 Apply events on production
        events.setdefault(operation, []).append((target, source))
        stripped = target.rstrip("\\/")
        raw = stripped[max(stripped.rfind("\\"), stripped.rfind("/")) + 1 :]
        name = spelled.get(raw)
        if name is None:
            name = spelled[raw] = name_key(raw)
        if name:
            names.setdefault(name, set()).add(operation)
        else:
            unnamed.add(operation)

    for operation_id, target, source in files:
        add(str(operation_id), str(target), str(source))
    for operation_id, source in cover_paths:
        operation = str(operation_id)
        covers.add(operation)
        add(operation, str(source), str(source))
    return JournalIndex(
        generation=generation,
        events={operation: tuple(pairs) for operation, pairs in events.items()},
        by_name={name: frozenset(operations) for name, operations in names.items()},
        unnamed=frozenset(unnamed),
        covers=frozenset(covers),
        undone=frozenset(undone_files),
        undone_covers=frozenset(undone_covers),
    )


_INDEX_LOCK = threading.Lock()
# One index per database (its URL), kept while the journals do not change.
_INDEXES: dict[str, JournalIndex] = {}


def journal_index(session_factory: sessionmaker[Session]) -> JournalIndex:
    """The journal index of the factory's database, read again only after the journal changed."""

    bind = session_factory.kw.get("bind")
    database = str(getattr(bind, "url", id(session_factory)))
    with session_factory() as session:
        generation = journal_generation(session)
    with _INDEX_LOCK:
        cached = _INDEXES.get(database)
        if cached is not None and cached.generation == generation:
            return cached
    # Read after the generation: the index holds at least that generation's writes (a later
    # write changes the generation, so the next call reads it again).
    index = read_journal_index(
        session_factory, generation, parallel=not _in_memory(getattr(bind, "url", None))
    )
    with _INDEX_LOCK:
        _INDEXES[database] = index
    return index


def _in_memory(url: object) -> bool:
    """An in-memory database is one connection's: its reads cannot run side by side."""

    database = getattr(url, "database", None)
    return not database or database == ":memory:" or "mode=memory" in str(url)


def _batches(values: Sequence[str]) -> Iterable[list[str]]:
    for start in range(0, len(values), _BATCH):
        yield list(values[start : start + _BATCH])


def _commits(
    session: Session, commits: str, operations: Sequence[str]
) -> list[tuple[str, int, object, object]]:
    """The committed events of ``operations`` in one journal, oldest first."""

    rows: list[tuple[str, int, object, object]] = []
    for batch in _batches(operations):
        rows.extend(
            (str(operation_id), int(sequence), occurred_at, payload_document)
            for operation_id, sequence, occurred_at, payload_document in session.execute(
                text(
                    f"SELECT operation_id, sequence, occurred_at, {_DOCUMENT} "  # nosec B608 # one of the two fixed commit clauses
                    + commits
                    + " AND operation_id IN :operations"
                ).bindparams(bindparam("operations", expanding=True)),
                {"operations": batch},
            )
        )
    rows.sort(key=lambda row: row[1])
    return rows


@pausing_sql_reads
def extend_write_journal(
    session_factory: sessionmaker[Session],
    journal: WriteJournal,
    index: JournalIndex,
    keys: Iterable[str],
    *,
    loaded_keys: set[str],
    loaded_operations: set[str],
    before_states: bool = True,
) -> list[JournalWrite]:
    """Add to ``journal`` every write ``chain_of`` can reach from ``keys`` (``path_key`` spellings)
    that it does not hold yet; returns the writes added.

    A key is loaded with every write whose target has that key, and the keys of their sources in
    turn, so ``chain_of`` over the journal gives each loaded key the chain the whole journal gives
    it. Lists are replaced, never changed in place (readers on other threads keep a whole list).
    ``before_states`` False (0.8.12): as for ``load_write_journal``, without the tag snapshots.
    """

    spelled: dict[str, str] = {}

    def key_of(path: str) -> str:
        found = spelled.get(path)
        if found is None:
            found = spelled[path] = path_key(path, journal.roots)
        return found

    pending = [key for key in keys if key not in loaded_keys]
    reached: set[str] = set()
    while pending:
        pause_for_gui()
        key = pending.pop()
        if key in loaded_keys:
            continue
        loaded_keys.add(key)
        for operation in index.candidates(key):
            for target, source in index.events[operation]:
                if key_of(target) != key:
                    continue
                if operation not in loaded_operations:
                    reached.add(operation)
                source_key = key_of(source)
                if source_key not in loaded_keys:
                    pending.append(source_key)
    if not reached:
        return []
    metadata = sorted(operation for operation in reached if operation not in index.covers)
    covers = sorted(operation for operation in reached if operation in index.covers)
    added: list[JournalWrite] = []
    with session_factory() as session:
        # Raw SQL as ``load_write_journal`` reads them: the same values (``occurred_at`` as
        # stored) and so the same order and chains.
        states: dict[str, str] = {}
        for batch in _batches(metadata) if before_states else ():
            for operation_id, payload_document in session.execute(
                text(
                    f"SELECT operation_id, {_DOCUMENT} FROM file_transaction_events "  # nosec B608 # fixed column expression
                    "WHERE transaction_kind = 'file_apply' AND event_type = 'PREPARED' "
                    "AND operation_id IN :operations ORDER BY sequence"
                ).bindparams(bindparam("operations", expanding=True)),
                {"operations": batch},
            ):
                pause_for_gui()
                state = _before_state(payload_document)
                if state is not None:
                    states[str(operation_id)] = state
        rows = _commits(session, _FILE_COMMITS, metadata)
        for operation, sequence, occurred_at, payload_document in rows:
            pause_for_gui()
            if operation in index.undone or operation in loaded_operations:
                continue
            write = _metadata_write(operation, sequence, occurred_at, payload_document, states)
            if write is None:
                continue
            loaded_operations.add(operation)
            added.append(write)
        cover_rows = _commits(session, _COVER_COMMITS, covers)
        for operation, sequence, occurred_at, payload_document in cover_rows:
            pause_for_gui()
            if operation in index.undone_covers or operation in loaded_operations:
                continue
            write = _cover_write(operation, sequence, occurred_at, payload_document)
            if write is None:
                continue
            loaded_operations.add(operation)
            added.append(write)
    grouped: dict[str, list[JournalWrite]] = {}
    for write in added:
        pause_for_gui()
        grouped.setdefault(path_key(write.target, journal.roots), []).append(write)
    for key, writes in grouped.items():
        journal.by_target[key] = sorted(
            [*journal.by_target.get(key, []), *writes], key=_write_order
        )
    journal.undone = len(index.undone) + len(index.undone_covers)
    journal.writes_read += len(rows) + len(cover_rows)
    return added


def chain_of(journal: WriteJournal, path: Path) -> list[JournalWrite]:
    """The writes that produced ``path``, newest first (each one's source is the next's target)."""

    chain: list[JournalWrite] = []
    key = path_key(path, journal.roots)
    bound: tuple[str, str, int] | None = None
    for _step in range(_MAX_CHAIN):
        earlier = [
            write
            for write in journal.by_target.get(key, [])
            if bound is None or (write.occurred_at, write.kind, write.sequence) < bound
        ]
        if not earlier:
            break
        write = earlier[-1]
        chain.append(write)
        bound = (write.occurred_at, write.kind, write.sequence)
        key = path_key(write.source, journal.roots)
    return chain


# -- evidence ------------------------------------------------------------------------------------


type Hasher = Callable[[str], str | None]


@read_slot()
def sha256_file(path: str) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def audio_window(path: str) -> bytes | None:
    """64 KB ending 256 KB before the end of a file (audio a tag write never changes)."""

    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            if size < 2 * _WINDOW_BEFORE_END:
                return None
            handle.seek(size - _WINDOW_BEFORE_END)
            return handle.read(_WINDOW_SIZE)
    except OSError:
        return None


@dataclass(frozen=True, slots=True)
class Evidence:
    """What the file's credits were before ``write`` (one of the three kinds)."""

    kind: Literal["journal_before_state", "retained_backup", "byte_identical_copy"]
    write: JournalWrite
    path: str | None
    snapshot: TagSnapshot

    @property
    def view(self) -> CreditView:
        return tag_preservation.credit_view(self.snapshot)

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "path": self.path,
            "operation_id": self.write.operation_id,
            "occurred_at": self.write.occurred_at,
            "credits": self.view.document(),
        }


def snapshot_from_before_state(state: dict[str, Any]) -> TagSnapshot | None:
    """The journaled tags of a write's source as a snapshot (credits are journaled first)."""

    try:
        tag_preservation.validate_before_state_document(state)
    except ValueError:
        return None
    items = tuple(
        TagItem(str(entry[0]), str(entry[1]), None if entry[2] is None else str(entry[2]))
        for entry in state["items"]
    )
    return TagSnapshot(str(state["tag_system"]), items)


def find_evidence(
    chain: Sequence[JournalWrite],
    suffix: str,
    *,
    copies: Callable[[JournalWrite], Iterable[str]],
    current_window: bytes | None,
    hasher: Hasher = sha256_file,
    window: Callable[[str], bytes | None] = audio_window,
) -> Evidence | None:
    """The oldest evidence of the lineage's credits (see the module docstring)."""

    for write in reversed(chain):
        state = write.before_state
        if state is not None:
            snapshot = snapshot_from_before_state(state)
            if snapshot is not None:
                return Evidence("journal_before_state", write, None, snapshot)
        if (
            write.backup
            and _size(write.backup) == write.before_size
            and hasher(write.backup) == write.before_sha256
        ):
            evidence_snapshot = _snapshot(write.backup, suffix)
            if evidence_snapshot is not None:
                return Evidence("retained_backup", write, write.backup, evidence_snapshot)
        for candidate in copies(write):
            if _size(candidate) != write.before_size:
                continue
            if current_window is not None:
                other = window(candidate)
                if other is not None and other != current_window:
                    continue
            if hasher(candidate) == write.before_sha256:
                evidence_snapshot = _snapshot(candidate, suffix)
                if evidence_snapshot is not None:
                    return Evidence("byte_identical_copy", write, candidate, evidence_snapshot)
    return None


def _size(path: str) -> int | None:
    try:
        return Path(path).stat().st_size
    except OSError:
        return None


def _snapshot(path: str, suffix: str) -> TagSnapshot | None:
    try:
        return tag_preservation.capture(path, suffix)
    except Exception:
        return None


# Frames a joined-value repair never writes: the managed fields' own (Review writes them), the
# credits (compared as credits) and the MusicBrainz identifiers (written "/"-joined in an
# ID3v2.3 tag on purpose, as MusicBrainz Picard writes them).
_NOT_REPAIRED_FRAMES = frozenset(
    {
        "TIT2",
        "TPE1",
        "TPE2",
        "TALB",
        "TRCK",
        "TPOS",
        "TDRC",
        "TYER",
        "TDAT",
        "TIME",
        "TCON",
        "TCOM",
        "TPUB",
    }
)


def _joined_candidates(
    evidence: TagSnapshot, current: TagSnapshot
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """ID3 text frames whose several values an ID3v2.3 save joined with "/" (until 0.7.54).

    A frame qualifies when the evidence stores it with two or more values and the file stores
    the same frame with exactly one value, those values joined with "/" (Mutagen's ID3v2.3
    separator). Returned as (Mutagen frame key, the evidence's values).
    """

    if evidence.tag_system != "id3" or current.tag_system != "id3":
        return ()
    before = evidence.values_by_key()
    now = current.values_by_key()
    fields = {item.key: item.field for item in evidence.items}
    found: list[tuple[str, tuple[str, ...]]] = []
    for key, values in before.items():
        if not key.startswith("ID3:") or len(values) != 1 or len(now.get(key, [])) != 1:
            continue
        frame_key = key.removeprefix("ID3:")
        frame_id = frame_key.split(":", 1)[0]
        field_name = fields.get(key)
        if (
            frame_id in _NOT_REPAIRED_FRAMES
            or not (frame_id.startswith("T") or frame_id == "COMM")
            or (field_name or "").startswith("musicbrainz:")
        ):
            continue
        try:
            original = tag_preservation.item_texts(values[0])
            written = tag_preservation.item_texts(now[key][0])
        except (TypeError, ValueError):
            continue
        if len(original) >= 2 and written == ["/".join(original)]:
            found.append((frame_key, tuple(original)))
    return tuple(found)


def _joined_genre(evidence: TagSnapshot, current: TagSnapshot) -> tuple[str, ...] | None:
    """The genres an ID3v2.3 save joined with "/" (until 0.7.54), as the evidence held them.

    The evidence's one genre frame (TCON) holds two or more values and the file's one genre
    frame exactly those values joined with "/". 0.7.56: restored exactly when the shared genre
    rule allows it (``id3_writer.genre_values_refusal``); before, always ``genre_values_joined``.
    """

    if evidence.tag_system != "id3" or current.tag_system != "id3":
        return None
    before = evidence.values_by_key().get(f"ID3:{EXACT_GENRE_KEY}", [])
    now = current.values_by_key().get(f"ID3:{EXACT_GENRE_KEY}", [])
    if len(before) != 1 or len(now) != 1:
        return None
    try:
        original = tag_preservation.item_texts(before[0])
        written = tag_preservation.item_texts(now[0])
    except (TypeError, ValueError):
        return None
    if len(original) >= 2 and written == ["/".join(original)]:
        return tuple(original)
    return None


def joined_frames(
    evidence: TagSnapshot,
    current: TagSnapshot,
    scope: RepairScope = DEFAULT_REPAIR_SCOPE,
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The joined frames (``_joined_candidates``) a repair writes back exactly.

    Only what the ID3 writer can write and read back exactly is planned (0.7.55): the rule the
    writer applies itself (``id3_writer.exact_frame_refusal``). A frame over the exact-write
    limits (more than 64 values, a value over 32,768 characters), one no encoding stores so it
    reads back exactly, and any frame past the 64th are left joined and named in
    ``not_repaired`` instead (``joined_frame_refusals``). 0.7.56: the genre frame (TCON) too,
    by its own rule (``id3_writer.genre_values_refusal``); its first value becomes the managed
    genre, as the reader read it before the joining write.
    """

    return tuple(
        (key, values)
        for key, values, refusal in _classified_joined_frames(evidence, current, scope)
        if refusal is None
    )


def lost_id3v1_comment(evidence: TagSnapshot, current: TagSnapshot) -> str | None:
    """The ID3v1 trailer comment the evidence held and the file no longer does (0.7.56)."""

    before = evidence.values_by_key().get(ID3V1_COMMENT_FIELD, [])
    if len(before) != 1 or current.values_by_key().get(ID3V1_COMMENT_FIELD):
        return None
    try:
        texts = tag_preservation.item_texts(before[0])
    except (TypeError, ValueError):
        return None
    return texts[0] if len(texts) == 1 and texts[0].strip() else None


def id3v1_comment_plan(
    evidence: TagSnapshot,
    current: TagSnapshot,
    scope: RepairScope = DEFAULT_REPAIR_SCOPE,
) -> tuple[str | None, str | None]:
    """``(comment to restore, None)``, ``(None, not_repaired code)`` or ``(None, None)``.

    0.7.56: a lost ID3v1 comment is restored exactly when the setting allows it, the shared
    rule does (``id3_writer.id3v1_comment_refusal``) and the file still has an ID3v1 trailer
    (the writer updates the regenerated trailer; it never adds one).
    """

    comment = lost_id3v1_comment(evidence, current)
    if comment is None:
        return None, None
    if not scope.restore_id3v1_comment:
        return None, "id3v1_comment"
    refusal = id3v1_comment_refusal(comment)
    if refusal is not None:
        return None, refusal
    if not current.values_by_key().get("ID3v1:present"):
        return None, "id3v1_trailer_missing"
    return comment, None


def joined_frame_refusals(
    evidence: TagSnapshot,
    current: TagSnapshot,
    scope: RepairScope = DEFAULT_REPAIR_SCOPE,
) -> list[str]:
    """Why each joined frame a repair leaves joined is not planned, one code per frame."""

    return [
        refusal
        for _key, _values, refusal in _classified_joined_frames(evidence, current, scope)
        if refusal is not None
    ]


def _classified_joined_frames(
    evidence: TagSnapshot,
    current: TagSnapshot,
    scope: RepairScope = DEFAULT_REPAIR_SCOPE,
) -> list[tuple[str, tuple[str, ...], str | None]]:
    classified: list[tuple[str, tuple[str, ...], str | None]] = []
    planned = 0
    candidates = list(_joined_candidates(evidence, current))
    genres = _joined_genre(evidence, current)
    if genres is not None:
        candidates.append((EXACT_GENRE_KEY, genres))
    for key, values in candidates:
        if key == EXACT_GENRE_KEY and not scope.restore_genres:
            classified.append((key, values, "genre_values_joined"))
            continue
        refusal = exact_frame_refusal(key, values)
        if refusal is None and planned >= MAX_EXACT_FRAMES:
            refusal = "joined_frame_not_writable"
        planned += refusal is None
        classified.append((key, values, refusal))
    return classified


# -- comparison and plan ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CreditPlan:
    """What a repair writes: an exact involved-people list (ID3) and exact credit values."""

    involved_people: InvolvedPeople | None
    exact: ExactCredits | None
    producer: str | None
    composer: str | None
    publisher: str | None
    changes: tuple[dict[str, Any], ...]

    def document(self) -> dict[str, Any]:
        return {
            "involved_people": (
                None if self.involved_people is None else self.involved_people.document()
            ),
            "exact_credits": None if self.exact is None else self.exact.document(),
            "changes": list(self.changes),
        }


@dataclass(frozen=True, slots=True)
class CreditComparison:
    lost_roles: tuple[tuple[str, str], ...]
    producer_collapsed: bool
    composer_lost: tuple[str, ...]
    publisher_lost: tuple[str, ...]
    producer_changed: bool
    plan: CreditPlan | None
    joined_frames: tuple[str, ...] = ()
    id3v1_comment_lost: bool = False

    @property
    def lost(self) -> bool:
        return self.plan is not None

    def document(self) -> dict[str, Any]:
        return {
            "lost_roles": [list(pair) for pair in self.lost_roles],
            "producer_collapsed": self.producer_collapsed,
            "composer_lost": list(self.composer_lost),
            "publisher_lost": list(self.publisher_lost),
            "producer_changed_by_an_approved_write": self.producer_changed,
            "joined_frames": list(self.joined_frames),
            "id3v1_comment_lost": self.id3v1_comment_lost,
        }


def _distinct(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value.strip() for value in values if value.strip()))


def _joined(values: Iterable[str]) -> str | None:
    return "; ".join(_distinct(values)) or None


def _first(values: Sequence[str]) -> str | None:
    distinct = _distinct(values)
    return distinct[0] if distinct else None


def _missing(expected: Sequence[Any], present: Sequence[Any]) -> tuple[Any, ...]:
    """The entries of ``expected`` that ``present`` lacks (as a multiset, in order)."""

    remaining = Counter(present)
    missing: list[Any] = []
    for entry in expected:
        if remaining[entry]:
            remaining[entry] -= 1
        else:
            missing.append(entry)
    return tuple(missing)


def compare_credits(
    evidence: CreditView,
    current: CreditView,
    *,
    id3_version: int | None = None,
    frames: tuple[tuple[str, tuple[str, ...]], ...] = (),
    id3v1_comment: str | None = None,
) -> CreditComparison:
    """What the file lost of the evidence's credits, and the exact plan to write them back.

    ``frames`` are the ID3 text frames whose values an ID3v2.3 save joined (``joined_frames``);
    they are written back with the evidence's values. ``id3v1_comment`` (0.7.56) is the ID3v1
    trailer comment an earlier save emptied (``id3v1_comment_plan``).
    """

    is_id3 = current.tag_system == "id3"
    lost_roles = _missing(evidence.other_roles, current.other_roles) if is_id3 else ()
    producer_unchanged = _joined(evidence.producer) == _joined(current.producer)
    producer_collapsed = (
        producer_unchanged
        and len(_distinct(evidence.producer)) > 1
        and tuple(current.producer) != tuple(evidence.producer)
    )

    def field_lost(name: str) -> tuple[str, ...]:
        before = tuple(getattr(evidence, name))
        after = tuple(getattr(current, name))
        if len(before) > 1 and after in {("/".join(before),), ("; ".join(before),)}:
            return before  # several values joined into one
        if not before or before == after or _first(before) != _first(after):
            # Unchanged, or changed on purpose (an approved value).
            return ()
        return _missing(before, after) or before

    composer_lost = field_lost("composer")
    publisher_lost = field_lost("publisher")
    changes: list[dict[str, Any]] = []
    involved: InvolvedPeople | None = None
    exact_producer: tuple[str, ...] | None = None
    if lost_roles or (is_id3 and producer_collapsed):
        producers = evidence.producer if producer_unchanged else tuple(current.producer)
        evidence_pairs = [(role, person) for _frame, role, person in evidence.people]
        pairs = [
            (str(pair[0]), str(pair[1]))
            for pair in replace_role_entries(evidence_pairs, PRODUCER_ROLE, producers)
        ]
        pairs.extend(_missing(current.other_roles, evidence.other_roles))
        frame = "IPLS" if id3_version == 3 and evidence.people_frame == "IPLS" else "TIPL"
        if pairs:
            involved = InvolvedPeople(frame, tuple(pairs))
            changes.append(
                {
                    "field": "involved_people",
                    "before": [list(pair) for _f, *pair in current.people],
                    "after": [list(pair) for pair in pairs],
                    "frame": frame,
                }
            )
    elif producer_collapsed:
        exact_producer = tuple(evidence.producer)
        changes.append(
            {"field": "producer", "before": list(current.producer), "after": list(exact_producer)}
        )
    exact_composer = tuple(evidence.composer) if composer_lost else None
    exact_publisher = tuple(evidence.publisher) if publisher_lost else None
    if exact_composer is not None:
        changes.append(
            {"field": "composer", "before": list(current.composer), "after": list(exact_composer)}
        )
    if exact_publisher is not None:
        changes.append(
            {
                "field": "publisher",
                "before": list(current.publisher),
                "after": list(exact_publisher),
            }
        )
    for key, values in frames:
        changes.append({"field": key, "before": ["/".join(values)], "after": list(values)})
    if id3v1_comment is not None:
        changes.append({"field": ID3V1_COMMENT_FIELD, "before": [], "after": [id3v1_comment]})
    exact = (
        None
        if exact_composer is None
        and exact_publisher is None
        and exact_producer is None
        and not frames
        and id3v1_comment is None
        else ExactCredits(
            composer=exact_composer,
            producer=exact_producer,
            publisher=exact_publisher,
            id3_frames=tuple(frames),
            id3v1_comment=id3v1_comment,
        )
    )
    plan = None
    if involved is not None or exact is not None:
        written_producers = (
            [person for role, person in involved.pairs if is_role(role, PRODUCER_ROLE)]
            if involved is not None
            else list(exact_producer or current.producer)
        )
        plan = CreditPlan(
            involved_people=involved,
            exact=exact,
            producer=_joined(written_producers),
            composer=_first(exact_composer or current.composer),
            publisher=_first(exact_publisher or current.publisher),
            changes=tuple(changes),
        )
    return CreditComparison(
        lost_roles=tuple(lost_roles),
        producer_collapsed=producer_collapsed,
        composer_lost=composer_lost,
        publisher_lost=publisher_lost,
        producer_changed=not producer_unchanged,
        plan=plan,
        joined_frames=tuple(key for key, _values in frames),
        id3v1_comment_lost=id3v1_comment is not None,
    )


# -- the audit -------------------------------------------------------------------------------------


@dataclass(slots=True)
class CreditsAuditItem:
    record_id: int
    path: Path
    status: CreditStatus
    reason: str
    chain: list[JournalWrite]
    evidence: Evidence | None = None
    current: CreditView | None = None
    comparison: CreditComparison | None = None
    probable_collapse: bool = False
    not_repaired: list[str] = field(default_factory=list)

    @property
    def plan(self) -> CreditPlan | None:
        return None if self.comparison is None else self.comparison.plan

    @property
    def repairable(self) -> bool:
        return self.status == "lost" and self.plan is not None

    def document(self) -> dict[str, Any]:
        media_format = media_format_for_path(self.path)
        return {
            "path": str(self.path),
            "record_id": self.record_id,
            "format": None if media_format is None else media_format.key,
            "status": self.status,
            "reason": self.reason,
            "writes": [write.document() for write in self.chain],
            "evidence": None if self.evidence is None else self.evidence.document(),
            "current": None if self.current is None else self.current.document(),
            "comparison": None if self.comparison is None else self.comparison.document(),
            "probable_collapse": self.probable_collapse,
            "not_repaired": list(self.not_repaired),
            # 0.7.56: what each code means and what to do about it.
            "not_repaired_reasons": not_repaired_reasons(self.not_repaired),
            "planned": None if self.plan is None else self.plan.document(),
            "repairable": self.repairable,
        }


@dataclass(frozen=True, slots=True)
class AuditedFile:
    record_id: int
    path: Path
    chain: list[JournalWrite]
    # 0.9.9: the file as the last scan saw it.
    size_bytes: int | None = None
    modified_time_ns: int | None = None

    def changed_status(self) -> Literal["changed_since_write", "changed_since_scan"]:
        """What a file is that is not what the last write produced (0.9.9). When the last scan saw
        it as it is, somebody changed it and the Library knows: nothing is left to check. Else
        nobody has looked at it since. A file that is not there raises ``OSError``."""

        info = self.path.stat()
        known = (info.st_size, info.st_mtime_ns) == (self.size_bytes, self.modified_time_ns)
        return "changed_since_write" if known else "changed_since_scan"


def credit_files(
    session_factory: sessionmaker[Session],
    journal: WriteJournal,
    *,
    paths: Sequence[Path] | None = None,
    folder: Path | None = None,
    left_out: LeftOut | None = None,
) -> list[AuditedFile]:
    """The current inventory files a committed write of the tool produced, sorted by path.

    ``folder`` (0.9.9) keeps the files in that folder and its subfolders, also when it is named
    by its share (``\\\\server\\music``) and the Library knows it by its drive letter.
    ``left_out`` (0.9.9) counts those of the scope that the last scan left out
    (``db/left_out_files``), from the same query."""

    wanted = None if paths is None else {normalize_path(path) for path in paths}
    below = None if folder is None else path_key(folder, journal.roots).rstrip("\\/") + os.sep
    keys = list(journal.by_target)
    sort_pausing(keys)
    if wanted is not None:
        keys = [key for key in keys if key in wanted]
    if below is not None:
        keys = [key for key in keys if key.startswith(below)]
    table = InventoryRecordModel.__table__
    found: list[AuditedFile] = []
    with session_factory() as session, reading_history(session):
        for start in range(0, len(keys), _BATCH):
            batch = keys[start : start + _BATCH]
            for row in session.execute(
                select(
                    table.c.id,
                    table.c.path,
                    table.c.normalized_path,
                    table.c.status,
                    table.c.error_message,
                    table.c.size_bytes,
                    table.c.modified_time_ns,
                ).where(table.c.normalized_path.in_(batch))
            ):
                pause_for_gui()
                history_row()
                if row.status in UNUSABLE_STATES:
                    if left_out is not None:
                        left_out.add(row.path, row.status, row.error_message)
                    continue
                path = Path(str(row.path))
                chain = chain_of(journal, path)
                if chain:
                    found.append(
                        AuditedFile(int(row.id), path, chain, row.size_bytes, row.modified_time_ns)
                    )
    sort_pausing(found, lambda item: (str(item.path).casefold(), item.record_id))
    return found


def inventory_paths_by_size(
    session_factory: sessionmaker[Session], sizes: Iterable[int]
) -> dict[int, list[str]]:
    """Current inventory files of the given sizes (byte-identical copy candidates).

    The size has no index, so every query reads the whole table: more sizes than fit in one
    query are looked for in one read (0.9.9)."""

    wanted = {size for size in sizes if size > 0}
    if not wanted:
        return {}
    table = InventoryRecordModel.__table__
    query = select(table.c.path, table.c.size_bytes).where(table.c.status.not_in(UNUSABLE_STATES))
    if len(wanted) <= _BATCH:
        query = query.where(table.c.size_bytes.in_(sorted(wanted)))
    found: dict[int, list[str]] = {}
    with session_factory() as session, reading_history(session):
        for path, size in session.execute(query):
            pause_for_gui()
            history_row()
            if size in wanted:
                found.setdefault(int(size), []).append(str(path))
    return found


def copy_candidates(
    session_factory: sessionmaker[Session], files: Iterable[AuditedFile]
) -> dict[int, list[str]]:
    """The current inventory files that may be a byte-identical copy of one of ``files`` from
    before a write, by size. An audit that reads its files in parts looks them up once (0.9.9)."""

    return inventory_paths_by_size(
        session_factory, {write.before_size for item in files for write in item.chain}
    )


def _id3_version(path: Path) -> int | None:
    try:
        with path.open("rb") as handle:
            header = handle.read(4)
    except OSError:
        return None
    return header[3] if header[:3] == b"ID3" and len(header) == 4 else None


def _matches_last_write(path: Path, write: JournalWrite, hasher: Hasher) -> bool:
    """Whether the file is what the write produced. A file that is not there, or that cannot be
    read, raises ``OSError``: it did not change (0.9.9)."""

    info = path.stat()
    if write.after_size is None or info.st_size != write.after_size:
        return False
    if write.after_modified_time_ns == info.st_mtime_ns:
        return True
    return write.after_sha256 is not None and hasher(str(path)) == write.after_sha256


def audit_file(
    item: AuditedFile,
    *,
    copies_by_size: Mapping[int, list[str]],
    hasher: Hasher = sha256_file,
    scope: RepairScope = DEFAULT_REPAIR_SCOPE,
) -> CreditsAuditItem:
    """Classify one file (read-only: stat, tags, and hashes of evidence candidates)."""

    path = item.path
    chain = item.chain
    if not chain or not _matches_last_write(path, chain[0], hasher):
        changed = item.changed_status()
        return CreditsAuditItem(item.record_id, path, changed, STATUS_MESSAGES[changed], chain)
    current_snapshot = _snapshot(str(path), path.suffix)
    current = None if current_snapshot is None else tag_preservation.credit_view(current_snapshot)
    if current is None or current_snapshot is None:
        return CreditsAuditItem(
            item.record_id, path, "unreadable", STATUS_MESSAGES["unreadable"], chain
        )
    own = {normalize_path(Path(write.source)) for write in chain} | {
        normalize_path(Path(write.target)) for write in chain
    }
    own |= {normalize_path(path)}

    def copies(write: JournalWrite) -> list[str]:
        return [
            candidate
            for candidate in copies_by_size.get(write.before_size, [])
            if normalize_path(Path(candidate)) not in own
        ]

    evidence = find_evidence(
        chain,
        path.suffix,
        copies=copies,
        current_window=audio_window(str(path)),
        hasher=hasher,
    )
    if evidence is None:
        joined = any(
            "; " in value for value in (*current.producer, *current.composer, *current.publisher)
        )
        return CreditsAuditItem(
            item.record_id,
            path,
            "unverifiable",
            STATUS_MESSAGES["unverifiable"],
            chain,
            current=current,
            probable_collapse=joined,
        )
    restored_comment, _ = id3v1_comment_plan(evidence.snapshot, current_snapshot, scope)
    comparison = compare_credits(
        evidence.view,
        current,
        id3_version=_id3_version(path),
        frames=joined_frames(evidence.snapshot, current_snapshot, scope),
        id3v1_comment=restored_comment,
    )
    status: CreditStatus = "lost" if comparison.lost else "ok"
    return CreditsAuditItem(
        item.record_id,
        path,
        status,
        STATUS_MESSAGES[status],
        chain,
        evidence=evidence,
        current=current,
        comparison=comparison,
        not_repaired=not_repaired_losses(evidence.snapshot, current_snapshot, scope),
    )


def not_repaired_losses(
    evidence: TagSnapshot,
    current: TagSnapshot,
    scope: RepairScope = DEFAULT_REPAIR_SCOPE,
) -> list[str]:
    """Losses the repair does not write back, named for the report (0.7.54).

    0.7.56: an emptied ID3v1 comment is restored (``id3v1_comment_plan``); one that is not is
    named by its reason (``id3v1_comment`` when the setting is off,
    ``id3v1_comment_not_writable``, ``id3v1_trailer_missing``).
    """

    notes: list[str] = []
    _comment, comment_refusal = id3v1_comment_plan(evidence, current, scope)
    if comment_refusal is not None:
        notes.append(comment_refusal)
    # 0.7.55: one note per reason (``joined_frame_not_writable``: over the exact-write limits;
    # ``joined_frame_not_representable``: no encoding reads the values back exactly). 0.7.56:
    # joined genres are restored; one the genre rule refuses is named by its reason
    # (``genre_values_not_writable``, ``genre_values_translated``,
    # ``genre_values_not_representable``) instead of ``genre_values_joined``.
    notes.extend(dict.fromkeys(joined_frame_refusals(evidence, current, scope)))
    return notes


def audit_files(
    session_factory: sessionmaker[Session],
    files: Sequence[AuditedFile],
    *,
    hasher: Hasher = sha256_file,
    workers: int = MAX_READ_WORKERS,
    scope: RepairScope = DEFAULT_REPAIR_SCOPE,
    copies_by_size: Mapping[int, list[str]] | None = None,
) -> list[CreditsAuditItem]:
    """Audit ``files`` in bounded parallel lanes (read-only). ``copies_by_size`` holds the
    ``copy_candidates`` of an audit in parts; without it they are looked up for ``files``."""

    if not files:
        return []
    copies = copy_candidates(session_factory, files) if copies_by_size is None else copies_by_size

    def audit_one(item: AuditedFile) -> CreditsAuditItem:
        # One file the audit cannot classify is reported, never ends the whole audit.
        try:
            return audit_file(item, copies_by_size=copies, hasher=hasher, scope=scope)
        except (OSError, ValueError) as error:
            return CreditsAuditItem(
                item.record_id,
                item.path,
                "unreadable",
                f"{STATUS_MESSAGES['unreadable']} ({type(error).__name__})",
                item.chain,
            )

    with ThreadPoolExecutor(
        max_workers=max(1, min(workers, len(files))), thread_name_prefix="credits-audit"
    ) as pool:
        return list(pool.map(audit_one, files))


def summarize(items: Sequence[CreditsAuditItem]) -> dict[str, Any]:
    by_status = Counter(item.status for item in items)
    by_evidence = Counter(item.evidence.kind for item in items if item.evidence is not None)
    lost = [item for item in items if item.status == "lost" and item.comparison is not None]
    roles = Counter(
        role.strip().casefold()
        for item in lost
        if item.comparison is not None
        for role, _person in item.comparison.lost_roles
    )
    return {
        "audit_version": CREDITS_AUDIT_VERSION,
        "files": len(items),
        "by_status": dict(sorted(by_status.items())),
        "by_evidence": dict(sorted(by_evidence.items())),
        "lost_role_credits": sum(roles.values()),
        "lost_roles_by_role": dict(roles.most_common()),
        "producer_collapsed": sum(
            1 for item in lost if item.comparison is not None and item.comparison.producer_collapsed
        ),
        "composer_values_lost": sum(
            1 for item in lost if item.comparison is not None and item.comparison.composer_lost
        ),
        "publisher_values_lost": sum(
            1 for item in lost if item.comparison is not None and item.comparison.publisher_lost
        ),
        "joined_frames": sum(
            len(item.comparison.joined_frames) for item in lost if item.comparison is not None
        ),
        "files_with_joined_frames": sum(
            1 for item in lost if item.comparison is not None and item.comparison.joined_frames
        ),
        "not_repaired": dict(
            Counter(note for item in items for note in item.not_repaired).most_common()
        ),
        # 0.7.56: the joined genres and emptied ID3v1 comments the repairs restore.
        "genres_restored": sum(
            1
            for item in lost
            if item.comparison is not None and EXACT_GENRE_KEY in item.comparison.joined_frames
        ),
        "id3v1_comments_restored": sum(
            1 for item in lost if item.comparison is not None and item.comparison.id3v1_comment_lost
        ),
        "probable_collapse_without_evidence": sum(1 for item in items if item.probable_collapse),
        "repairable": sum(1 for item in items if item.repairable),
    }
