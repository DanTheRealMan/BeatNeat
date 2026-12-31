"""Audit the MusicBrainz release identity of the files BeatNeat wrote (0.7.50), read-only.

Before 0.7.50 no metadata write managed the MusicBrainz identifiers, so a track the Various
Artists cleanup moved from a compilation to the artist's original album kept the compilation's
release, release group, release track and album-artist ids (and its type, status, country,
barcode, catalog number and ASIN). This audit finds those files from the tool's own journal and
says, per file, what a repair writes.

**Scope.** A file is audited when its current inventory path is the target of a committed
metadata write of the tool (``file_transaction_events`` ``file_apply`` ``COMMITTED`` or
``RECOVERED_COMMITTED``, not undone). The write that set its album identity is that write, or,
when it was transaction-only (an artist-name unification, a release-identity repair), the
write before it in the file's lineage (the committed write whose target is its source).

**The album is the file's own** (0.9.9): it is read with the identifiers, never taken from the
last scan. A file whose album or album artist differs from the last scan was changed by another
program and not scanned since (``changed_since_scan``). One whose album is no longer the album
that write wrote, as the last scan knows too, is another album by now (``changed_since_write``).
Both are left alone.

**Classification** (``status``):

* ``set_release`` (case a): the album write's approved candidate carries a MusicBrainz release
  context (a researched MusicBrainz candidate, reviewer values with a ``release_candidate_id``,
  a written twin of such a write) and the written album is that release, but the file's
  identifiers are not that release's (``ids_missing``: none at all; ``release_group_conflict``:
  the file names another release group than the write chose);
* ``remove_stale`` (case b): the album write had no MusicBrainz release context (or kept the
  current album) and the file carries a release whose title, by the MusicBrainz evidence
  research stored (the recording's release list) or by another write of that release, is not
  the written album;
* ``unverified``: as ``remove_stale``, but nothing tells which album the file's release is;
  listed, repaired only on request;
* ``ok``: the identifiers describe what was written, the approval kept the file's album (the
  candidate's release is not the written album, so the write left the release alone), or
  there are none to correct;
* ``changed_since_scan``, ``changed_since_write``, ``unreadable``, ``not_album_write`` (only
  transaction-only writes).

**Conflict groups** (case c): files that share one release id (``MusicBrainz Album Id``) but
carry different written albums; complete only when every written file is read (``report``).

The planned values come from ``domain/release_identity.plan_release_identity``; the repair
(``automation/release_id_operations``) writes them through the metadata transaction.
"""

from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path
from typing import Any, Final, Literal, cast

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import gui_yield, worker_reads
from beatneat.application.parallel_work import ordered_map
from beatneat.application.release_identity import (
    candidate_release_context,
    musicbrainz_id,
    recording_payload,
    release_entry,
)
from beatneat.application.write_history_progress import history_poll, history_row, reading_history
from beatneat.audio.formats import media_format_for_path
from beatneat.audio.release_identity import AlbumTags, read_album_tags
from beatneat.db.compressed_text import journal_document_sql
from beatneat.db.left_out_files import UNUSABLE_STATES, LeftOut
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ProviderResultModel,
    ReviewDecisionModel,
)
from beatneat.domain.album_title import album_title_key, album_titles_match
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.identification import TAG_EDITOR_WRITE_PROVIDER, TRANSACTION_ONLY_PROVIDERS
from beatneat.domain.release_identity import (
    MusicBrainzIdentifiers,
    ReleaseContext,
    ReleaseIdentityPlan,
    plan_release_identity,
)
from beatneat.filesystem.path_identity import library_key, selection_keys

type AuditStatus = Literal[
    "ok",
    "set_release",
    "remove_stale",
    "unverified",
    "changed_since_scan",
    "changed_since_write",
    "unreadable",
    "not_album_write",
]
type AlbumReader = Callable[[str | PathLike[str]], AlbumTags | None]

AUDIT_STATUSES: Final[tuple[str, ...]] = (
    "ok",
    "set_release",
    "remove_stale",
    "unverified",
    "changed_since_scan",
    "changed_since_write",
    "unreadable",
    "not_album_write",
)
REPAIRABLE_STATUSES: Final[frozenset[str]] = frozenset({"set_release", "remove_stale"})
DEFAULT_ITEM_STATUSES: Final[tuple[str, ...]] = ("set_release", "remove_stale", "unverified")
STATUS_MESSAGES: Final[dict[str, str]] = {
    "ok": "The MusicBrainz identifiers describe what was written (or there are none).",
    "set_release": (
        "The write chose a MusicBrainz release; the file still names another release (or "
        "none). A repair writes the chosen release's identifiers."
    ),
    "remove_stale": (
        "The write moved the file to another album without a MusicBrainz release; the file "
        "still names its former release. A repair removes the release-scoped identifiers."
    ),
    "unverified": (
        "The write had no MusicBrainz release and nothing tells which album the file's release "
        "is; include unverified releases when requesting a repair."
    ),
    "changed_since_scan": (
        "The file's album or album artist is not what the last scan read: another program changed "
        "it. Scan its folder, then check again."
    ),
    "changed_since_write": (
        "The file's album is no longer the album the tool wrote; it changed since and is left "
        "alone."
    ),
    "album_kept": (
        "The write kept the file's album (the approval did not take the researched release's "
        "album): its release identifiers were left as they were."
    ),
    "unreadable": "The file could not be read.",
    "not_album_write": "The tool wrote only the artist spelling of this file.",
}
_INVENTORY_BATCH: Final = 500
MAX_READ_WORKERS: Final = 8


@dataclass(frozen=True, slots=True)
class FileWrite:
    """One committed metadata write of the tool (from its journal)."""

    operation_id: str
    sequence: int
    occurred_at: str
    decision_id: str | None
    candidate_id: str | None
    source: str
    target: str
    album: str | None
    album_artist: str | None
    artist: str | None
    managed_musicbrainz: Mapping[str, Any] | None = None
    provider: str | None = None
    origin: str | None = None


@dataclass(frozen=True, slots=True)
class WrittenFile:
    """A current inventory file, the tool's latest write of it and the write of its album.

    ``album``, ``album_artist`` and ``artist`` are the last scan's."""

    record_id: int
    path: Path
    album: str | None
    album_artist: str | None
    artist: str | None
    latest: FileWrite
    album_write: FileWrite | None
    candidate_album: str | None = None
    candidate_provider: str | None = None
    # The album artists the tool wrote for this album: the album's write, and spellings after it.
    written_album_artists: tuple[str, ...] = ()


@dataclass(slots=True)
class AuditItem:
    """The audit of one written file."""

    written: WrittenFile
    status: AuditStatus
    reason: str
    current: MusicBrainzIdentifiers | None
    plan: ReleaseIdentityPlan | None = None
    context: ReleaseContext | None = None
    evidence: dict[str, Any] | None = None
    release_group_conflict: bool = False
    ids_missing: bool = False
    conflict_group: str | None = None
    # What the file says now; None when it could not be read.
    now: AlbumTags | None = None

    @property
    def album(self) -> str | None:
        """The album in the file; of a file that can't be read, the last scan's."""

        return self.written.album if self.now is None else self.now.album

    @property
    def album_artist(self) -> str | None:
        return self.written.album_artist if self.now is None else self.now.album_artist

    @property
    def repairable(self) -> bool:
        return self.status in REPAIRABLE_STATUSES and self.plan is not None

    def document(self) -> dict[str, Any]:
        written = self.written
        album_write = written.album_write
        media_format = media_format_for_path(written.path)
        return {
            "path": str(written.path),
            "record_id": written.record_id,
            "format": None if media_format is None else media_format.key,
            "status": self.status,
            "reason": self.reason,
            "album": self.album,
            "album_artist": self.album_artist,
            "artist": written.artist,
            "write": (
                None
                if album_write is None
                else {
                    "operation_id": album_write.operation_id,
                    "occurred_at": album_write.occurred_at,
                    "decision_id": album_write.decision_id,
                    "decision_provider": album_write.provider,
                    "origin": album_write.origin,
                    "candidate_id": album_write.candidate_id,
                    "candidate_provider": written.candidate_provider,
                    "candidate_album": written.candidate_album,
                    "written_album": album_write.album,
                    "written_album_artist": album_write.album_artist,
                    "managed_musicbrainz": (
                        None
                        if album_write.managed_musicbrainz is None
                        else dict(album_write.managed_musicbrainz)
                    ),
                }
            ),
            "latest_write": {
                "operation_id": written.latest.operation_id,
                "decision_provider": written.latest.provider,
                "occurred_at": written.latest.occurred_at,
            },
            "current": None if self.current is None else self.current.document(),
            "release_context": None if self.context is None else self.context.document(),
            "evidence": self.evidence,
            "release_group_conflict": self.release_group_conflict,
            "ids_missing": self.ids_missing,
            "conflict_group": self.conflict_group,
            "planned": None if self.plan is None else self.plan.document(),
            "repairable": self.repairable,
        }


@dataclass(slots=True)
class WriteIndex:
    """The tool's committed writes, by target path, and the release titles its writes chose."""

    by_target: dict[str, list[FileWrite]] = field(default_factory=dict)
    candidates: dict[str, tuple[str | None, str | None, str | None]] = field(default_factory=dict)
    # MusicBrainz release id -> the album a write of that release wrote (peer evidence).
    release_titles: dict[str, str] = field(default_factory=dict)
    writes_read: int = 0
    undone: int = 0


def _json(value: object) -> dict[str, Any] | None:
    if not isinstance(value, str):
        return None
    try:
        document = json.loads(value)
    except (TypeError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


@gui_yield.pausing_sql_reads
def load_write_index(
    session_factory: sessionmaker[Session], *, processes: int | None = None
) -> WriteIndex:
    """Every committed, not undone metadata write, with its decision and candidate (read-only).

    0.8.35 (part QB): every row pauses for a busy GUI thread (``gui_yield``): the read decodes
    and parses each committed Apply's payload (175,000 on production), and held the interpreter
    lock so long that a 20 ms paint of the window took up to 1.4 s beside it.

    0.8.36 (part RC): a journal of ``worker_reads.MINIMUM_ROWS`` events or more is decoded in
    ``processes`` worker processes (default: the ``worker_processes`` setting) by slices of its
    sequence, each write's decision and candidate looked up there too (``_write_index_slice``);
    this process keeps exactly the writes, order and titles the one read below gives."""

    database = worker_reads.worker_database(session_factory)
    if database is not None:
        parallel = _load_write_index_in_workers(session_factory, database, processes)
        if parallel is not None:
            return parallel
    index = WriteIndex()
    writes: list[FileWrite] = []
    with session_factory() as session, reading_history(session):
        undone = {
            str(row[0])
            for row in session.execute(
                text(
                    "SELECT parent_operation_id FROM file_transaction_events "
                    "WHERE transaction_kind = 'file_undo' AND parent_operation_id IS NOT NULL "
                    "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')"
                )
            )
        }
        index.undone = len(undone)
        seen: set[str] = set()
        for operation_id, sequence, occurred_at, payload_document in session.execute(
            text(
                f"SELECT operation_id, sequence, occurred_at, {journal_document_sql()} "  # nosec B608 # fixed column expression
                "FROM file_transaction_events WHERE transaction_kind = 'file_apply' "
                "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED') ORDER BY sequence"
            )
        ):
            gui_yield.pause_for_gui()
            history_row()
            operation = str(operation_id)
            index.writes_read += 1
            if operation in undone or operation in seen:
                continue
            payload = _json(payload_document)
            manifest = None if payload is None else _json(payload.get("manifest_document"))
            if payload is None or manifest is None:
                continue
            managed = manifest.get("managed_values")
            source = _text(payload.get("source")) or _text(
                (manifest.get("source") or {}).get("path")
            )
            target = _text(payload.get("target")) or _text(manifest.get("target_path"))
            if not isinstance(managed, dict) or source is None or target is None:
                continue
            seen.add(operation)
            musicbrainz = managed.get("musicbrainz")
            writes.append(
                FileWrite(
                    operation_id=operation,
                    sequence=int(sequence),
                    occurred_at=str(occurred_at),
                    decision_id=_text(manifest.get("decision_id")),
                    candidate_id=_text(payload.get("review_candidate_id")),
                    source=source,
                    target=target,
                    album=_text(managed.get("album")),
                    album_artist=_text(managed.get("album_artist")),
                    artist=_text(managed.get("artist")),
                    managed_musicbrainz=musicbrainz if isinstance(musicbrainz, dict) else None,
                )
            )
        # 0.8.35 (part QB): sorted with pauses (a sort of 175,000 ids held the interpreter lock
        # for 0.1 s); in order, the batches read neighbouring index pages (unsorted: 5x as long).
        decision_ids = list({write.decision_id for write in writes if write.decision_id})
        gui_yield.sort_pausing(decision_ids)
        decisions: dict[str, tuple[str, str, str]] = {}
        for start in range(0, len(decision_ids), _INVENTORY_BATCH):
            batch = decision_ids[start : start + _INVENTORY_BATCH]
            for row in session.execute(
                select(
                    ReviewDecisionModel.id,
                    ReviewDecisionModel.provider,
                    ReviewDecisionModel.candidate_id,
                    ReviewDecisionModel.origin,
                ).where(ReviewDecisionModel.id.in_(batch))
            ):
                gui_yield.pause_for_gui()
                history_row()
                decisions[str(row.id)] = (str(row.provider), str(row.candidate_id), str(row.origin))
        candidate_ids: set[str] = set()
        resolved: list[FileWrite] = []
        for write in writes:
            gui_yield.pause_for_gui()
            history_row()
            decision = decisions.get(write.decision_id or "")
            provider = None if decision is None else decision[0]
            candidate_id = write.candidate_id or (None if decision is None else decision[1])
            if candidate_id and provider not in TRANSACTION_ONLY_PROVIDERS:
                candidate_ids.add(candidate_id)
            resolved.append(
                FileWrite(
                    operation_id=write.operation_id,
                    sequence=write.sequence,
                    occurred_at=write.occurred_at,
                    decision_id=write.decision_id,
                    candidate_id=candidate_id,
                    source=write.source,
                    target=write.target,
                    album=write.album,
                    album_artist=write.album_artist,
                    artist=write.artist,
                    managed_musicbrainz=write.managed_musicbrainz,
                    provider=provider,
                    origin=None if decision is None else decision[2],
                )
            )
        ordered = list(candidate_ids)
        gui_yield.sort_pausing(ordered)
        for start in range(0, len(ordered), _INVENTORY_BATCH):
            batch = ordered[start : start + _INVENTORY_BATCH]
            for candidate_row in session.execute(
                select(
                    IdentificationCandidateModel.id,
                    IdentificationCandidateModel.provider,
                    IdentificationCandidateModel.album,
                    IdentificationCandidateModel.provider_release_id,
                ).where(IdentificationCandidateModel.id.in_(batch))
            ):
                gui_yield.pause_for_gui()
                history_row()
                index.candidates[str(candidate_row.id)] = (
                    _text(candidate_row.provider),
                    _text(candidate_row.album),
                    musicbrainz_id(candidate_row.provider_release_id),
                )
    for write in resolved:
        gui_yield.pause_for_gui()
        history_row()
        # 0.7.98 part B: keyed as the inventory spells the path (a UNC target
        # under a mapped drive becomes the drive's spelling).
        index.by_target.setdefault(library_key(write.target), []).append(write)
        candidate = index.candidates.get(write.candidate_id or "")
        if (
            candidate is not None
            and candidate[2] is not None
            and write.album
            and album_title_key(write.album) == album_title_key(candidate[1])
        ):
            index.release_titles.setdefault(candidate[2], write.album)
    return index


def _file_write(
    operation: str, sequence: object, occurred_at: object, payload_document: object
) -> FileWrite | None:
    """One committed metadata write as ``load_write_index`` reads it (None: not usable)."""

    payload = _json(payload_document)
    manifest = None if payload is None else _json(payload.get("manifest_document"))
    if payload is None or manifest is None:
        return None
    managed = manifest.get("managed_values")
    source = _text(payload.get("source")) or _text((manifest.get("source") or {}).get("path"))
    target = _text(payload.get("target")) or _text(manifest.get("target_path"))
    if not isinstance(managed, dict) or source is None or target is None:
        return None
    musicbrainz = managed.get("musicbrainz")
    return FileWrite(
        operation_id=operation,
        sequence=int(cast(int, sequence)),
        occurred_at=str(occurred_at),
        decision_id=_text(manifest.get("decision_id")),
        candidate_id=_text(payload.get("review_candidate_id")),
        source=source,
        target=target,
        album=_text(managed.get("album")),
        album_artist=_text(managed.get("album_artist")),
        artist=_text(managed.get("artist")),
        managed_musicbrainz=musicbrainz if isinstance(musicbrainz, dict) else None,
    )


# 0.8.36 (part RC): a slice is (database, first sequence, last sequence); its worker returns each
# committed Apply event of the slice, in sequence order, as (operation, the write resolved with its
# decision or None, the write's ``library_key``, its candidate's facts or None).
type _IndexRow = tuple[
    str, FileWrite | None, str | None, tuple[str | None, str | None, str | None] | None
]


def _write_index_slice(task: tuple[str, int, int]) -> list[_IndexRow]:
    """In a worker: one slice of the write index, decoded and resolved (see above)."""

    database, low, high = task
    with worker_reads.read_connection(database) as connection:
        rows = connection.execute(
            f"SELECT operation_id, sequence, occurred_at, {journal_document_sql()} "  # nosec B608 # fixed column expression
            "FROM file_transaction_events WHERE transaction_kind = 'file_apply' "
            "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED') "
            "AND sequence BETWEEN ? AND ? ORDER BY sequence",
            (low, high),
        ).fetchall()
        writes = [
            (str(operation_id), _file_write(str(operation_id), sequence, occurred_at, document))
            for operation_id, sequence, occurred_at, document in rows
        ]
        decision_ids = sorted({w.decision_id for _o, w in writes if w and w.decision_id})
        decisions: dict[str, tuple[str, str, str]] = {}
        for start in range(0, len(decision_ids), _INVENTORY_BATCH):
            batch = decision_ids[start : start + _INVENTORY_BATCH]
            marks = ", ".join("?" for _ in batch)
            for decision_id, provider, candidate_id, origin in connection.execute(
                "SELECT id, provider, candidate_id, origin FROM review_decisions "  # nosec B608 # placeholders only
                f"WHERE id IN ({marks})",
                batch,
            ):
                decisions[str(decision_id)] = (str(provider), str(candidate_id), str(origin))
        resolved: list[FileWrite | None] = []
        for _operation, write in writes:
            if write is None:
                resolved.append(None)
                continue
            decision = decisions.get(write.decision_id or "")
            resolved.append(
                FileWrite(
                    operation_id=write.operation_id,
                    sequence=write.sequence,
                    occurred_at=write.occurred_at,
                    decision_id=write.decision_id,
                    candidate_id=write.candidate_id or (None if decision is None else decision[1]),
                    source=write.source,
                    target=write.target,
                    album=write.album,
                    album_artist=write.album_artist,
                    artist=write.artist,
                    managed_musicbrainz=write.managed_musicbrainz,
                    provider=None if decision is None else decision[0],
                    origin=None if decision is None else decision[2],
                )
            )
        candidate_ids = sorted(
            {
                write.candidate_id
                for write in resolved
                if write is not None
                and write.candidate_id
                and write.provider not in TRANSACTION_ONLY_PROVIDERS
            }
        )
        candidates: dict[str, tuple[str | None, str | None, str | None]] = {}
        for start in range(0, len(candidate_ids), _INVENTORY_BATCH):
            batch = candidate_ids[start : start + _INVENTORY_BATCH]
            marks = ", ".join("?" for _ in batch)
            for candidate_id, provider, album, release_id in connection.execute(
                "SELECT id, provider, album, provider_release_id FROM identification_candidates "  # nosec B608 # placeholders only
                f"WHERE id IN ({marks})",
                batch,
            ):
                candidates[str(candidate_id)] = (
                    _text(provider),
                    _text(album),
                    musicbrainz_id(release_id),
                )
    return [
        (
            operation,
            write,
            None if write is None else library_key(write.target),
            None
            if write is None or write.candidate_id is None
            else candidates.get(write.candidate_id),
        )
        for (operation, _raw), write in zip(writes, resolved, strict=True)
    ]


def _load_write_index_in_workers(
    session_factory: sessionmaker[Session], database: str, processes: int | None
) -> WriteIndex | None:
    """``load_write_index`` with the decoding and lookups in worker processes; None: here."""

    with session_factory() as session, reading_history(session):
        undone = {
            str(row[0])
            for row in session.execute(
                text(
                    "SELECT parent_operation_id FROM file_transaction_events "
                    "WHERE transaction_kind = 'file_undo' AND parent_operation_id IS NOT NULL "
                    "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')"
                )
            )
        }
        low, high, rows = session.execute(
            text(
                "SELECT coalesce(min(sequence), 0), coalesce(max(sequence), -1), count(*) "
                "FROM file_transaction_events"
            )
        ).one()
    count = worker_reads.slice_processes(int(rows), processes)
    if count <= 1:
        return None
    tasks = [
        (database, first, last)
        for first, last in worker_reads.key_slices(
            int(low), int(high), worker_reads.slice_count(int(rows), count)
        )
    ]
    index = WriteIndex(undone=len(undone))
    seen: set[str] = set()
    kept: list[tuple[FileWrite, str]] = []
    found: dict[str, tuple[str | None, str | None, str | None]] = {}
    for slice_rows in ordered_map(
        _write_index_slice,
        tasks,
        processes=count,
        chunk_size=1,
        minimum_items=2,
        pause=gui_yield.pause_for_gui,
        should_stop=history_poll,
    ):
        for operation, write, key, candidate in slice_rows:
            gui_yield.pause_for_gui()
            history_row()
            index.writes_read += 1
            if operation in undone or operation in seen:
                continue
            if write is None or key is None:
                continue
            seen.add(operation)
            kept.append((write, key))
            if (
                candidate is not None
                and write.candidate_id
                and write.provider not in TRANSACTION_ONLY_PROVIDERS
            ):
                found[write.candidate_id] = candidate
    # In the order the one read fills it (its lookups go by sorted candidate id).
    ordered = list(found)
    gui_yield.sort_pausing(ordered)
    for candidate_id in ordered:
        index.candidates[candidate_id] = found[candidate_id]
    for write, key in kept:
        gui_yield.pause_for_gui()
        history_row()
        index.by_target.setdefault(key, []).append(write)
        candidate = index.candidates.get(write.candidate_id or "")
        if (
            candidate is not None
            and candidate[2] is not None
            and write.album
            and album_title_key(write.album) == album_title_key(candidate[1])
        ):
            index.release_titles.setdefault(candidate[2], write.album)
    return index


def album_write_of(
    index: WriteIndex, latest: FileWrite, *, later: list[FileWrite] | None = None
) -> FileWrite | None:
    """The write that set the album identity: ``latest``, or before a transaction-only write.
    ``later`` takes the transaction-only writes after it, newest first."""

    write: FileWrite | None = latest
    for _step in range(64):
        if write is None or write.provider not in TRANSACTION_ONLY_PROVIDERS:
            return write
        if later is not None:
            later.append(write)
        earlier = [
            item
            for item in index.by_target.get(library_key(write.source), [])
            if item.sequence < write.sequence
        ]
        write = earlier[-1] if earlier else None
    return None


def written_files(
    session_factory: sessionmaker[Session],
    index: WriteIndex,
    *,
    paths: Sequence[Path] | None = None,
    folder: Path | None = None,
    left_out: LeftOut | None = None,
) -> list[WrittenFile]:
    """The current inventory files the tool wrote, sorted by path (read-only).

    ``left_out`` (0.9.9) counts those of the scope that the last scan left out
    (``db/left_out_files``), from the same query."""

    # 0.7.98 part B: the selection's inventory keys (never resolved paths: a
    # resolved mapped drive is a UNC path no Library path matches).
    wanted = None if paths is None else selection_keys(paths)
    folder_key = None if folder is None else library_key(folder).rstrip("\\/")
    separator = os.sep
    table = InventoryRecordModel.__table__
    keys = list(index.by_target)
    gui_yield.sort_pausing(keys)
    if wanted is not None:
        keys = [key for key in keys if key in wanted]
    if folder_key is not None:
        keys = [key for key in keys if key.startswith(folder_key + separator) or key == folder_key]
    found: list[WrittenFile] = []
    with session_factory() as session, reading_history(session):
        for start in range(0, len(keys), _INVENTORY_BATCH):
            batch = keys[start : start + _INVENTORY_BATCH]
            for row in session.execute(
                select(
                    table.c.id,
                    table.c.path,
                    table.c.normalized_path,
                    table.c.album,
                    table.c.album_artist,
                    table.c.artist,
                    table.c.status,
                    table.c.error_message,
                ).where(table.c.normalized_path.in_(batch))
            ):
                gui_yield.pause_for_gui()
                history_row()
                if row.status in UNUSABLE_STATES:
                    if left_out is not None:
                        left_out.add(row.path, row.status, row.error_message)
                    continue
                latest = index.by_target[str(row.normalized_path)][-1]
                later: list[FileWrite] = []
                album_write = album_write_of(index, latest, later=later)
                candidate = (
                    None
                    if album_write is None
                    else index.candidates.get(album_write.candidate_id or "")
                )
                found.append(
                    WrittenFile(
                        record_id=int(row.id),
                        path=Path(str(row.path)),
                        album=row.album,
                        album_artist=row.album_artist,
                        artist=row.artist,
                        latest=latest,
                        album_write=album_write,
                        candidate_album=None if candidate is None else candidate[1],
                        candidate_provider=None if candidate is None else candidate[0],
                        written_album_artists=(
                            () if album_write is None else _album_artists(album_write, later)
                        ),
                    )
                )
    gui_yield.sort_pausing(found, lambda item: (str(item.path).casefold(), item.record_id))
    return found


def _album_artists(album_write: FileWrite, later: Sequence[FileWrite]) -> tuple[str, ...]:
    """The album artists the tool wrote for one album. What a person typed in the tag editor is
    not one: another artist can have an album of the same title."""

    names = [album_write.album_artist]
    names += [write.album_artist for write in later if write.provider != TAG_EDITOR_WRITE_PROVIDER]
    return tuple(dict.fromkeys(name for name in names if name))


def read_albums(
    files: Sequence[WrittenFile],
    reader: AlbumReader = read_album_tags,
    *,
    workers: int = MAX_READ_WORKERS,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[AlbumTags | None]:
    """Read every file's album and MusicBrainz identifiers in bounded parallel lanes
    (read-only)."""

    def read(item: WrittenFile) -> AlbumTags | None:
        if is_cancelled is not None and is_cancelled():
            return None
        gui_yield.pause_for_gui()  # each lane, before each file's tags are parsed
        return reader(item.path)

    if not files:
        return []
    with ThreadPoolExecutor(
        max_workers=max(1, min(workers, len(files))), thread_name_prefix="release-ids"
    ) as pool:
        return list(pool.map(read, files))


def _run_release(session: Session, run_id: str, release_id: str) -> dict[str, Any] | None:
    for payload in session.scalars(
        select(ProviderResultModel.payload).where(
            ProviderResultModel.identification_run_id == run_id,
            ProviderResultModel.provider == "musicbrainz",
            ProviderResultModel.result_kind == "recording",
        )
    ):
        entry = release_entry(_json(payload), release_id)
        if entry is not None:
            return entry
    return None


def release_title_evidence(
    session: Session,
    index: WriteIndex,
    *,
    album_id: str,
    recording_ids: Iterable[str],
    run_id: str | None,
) -> dict[str, Any] | None:
    """What local evidence names the release ``album_id`` (its title), or ``None``.

    The research payloads of the file's recordings (each lists every release of the recording
    with its title and release group), another write that chose this release, then every
    recording payload of the album write's identification run.
    """

    for recording in dict.fromkeys(recording_ids):
        entry = release_entry(
            recording_payload(session, run_id=None, recording_id=recording), album_id
        )
        if entry is not None:
            return _evidence(entry, "musicbrainz_recording")
    peer = index.release_titles.get(album_id)
    if peer is not None:
        return {
            "release_title": peer,
            "release_group_title": None,
            "release_group_id": None,
            "source": "write_of_this_release",
        }
    if run_id:
        entry = _run_release(session, run_id, album_id)
        if entry is not None:
            return _evidence(entry, "musicbrainz_research_run")
    return None


def _evidence(entry: Mapping[str, Any], source: str) -> dict[str, Any]:
    return {
        "release_title": _text(entry.get("title")),
        "release_group_title": _text(entry.get("release_group_title")),
        "release_group_id": musicbrainz_id(_text(entry.get("release_group_id"))),
        "source": source,
    }


def _describes(evidence: Mapping[str, Any], album: str | None) -> bool:
    for key in ("release_title", "release_group_title"):
        title = evidence.get(key)
        if isinstance(title, str) and (
            album_title_key(title) == album_title_key(album) or album_titles_match(title, album)
        ):
            return True
    return False


def _candidate_run(session: Session, candidate_id: str | None) -> str | None:
    if not candidate_id:
        return None
    candidate = session.get(IdentificationCandidateModel, candidate_id)
    return None if candidate is None else candidate.identification_run_id


def _same_title(one: str | None, other: str | None) -> bool:
    """Whether two album tags name one album; a title of signs only counts as it is written."""

    key = album_title_key(one)
    if key != album_title_key(other):
        return False
    return bool(key) or (one or "").strip() == (other or "").strip()


def _as_scanned(now: AlbumTags, written: WrittenFile) -> bool:
    """Whether the file still names the album and the album artist the last scan read."""

    return _same_title(now.album, written.album) and (
        artist_spelling_key(now.album_artist) == artist_spelling_key(written.album_artist)
    )


def _as_written(now: AlbumTags, written: WrittenFile, album_write: FileWrite) -> bool:
    """Whether the file still is of the album the tool wrote: its title, and an album artist the
    tool gave it (another artist can have an album of the same title)."""

    if not _same_title(now.album, album_write.album):
        return False
    names = {artist_spelling_key(name) for name in written.written_album_artists}
    return not (now.album_artist and names) or artist_spelling_key(now.album_artist) in names


def classify(
    session: Session,
    index: WriteIndex,
    written: WrittenFile,
    now: AlbumTags | None,
) -> AuditItem:
    """Classify one written file by what it says now (see the module docstring)."""

    item = _classify(session, index, written, now)
    item.now = now
    return item


def _classify(
    session: Session,
    index: WriteIndex,
    written: WrittenFile,
    now: AlbumTags | None,
) -> AuditItem:
    album_write = written.album_write
    if now is None:
        return AuditItem(written, "unreadable", STATUS_MESSAGES["unreadable"], None)
    current = now.identifiers
    if album_write is None:
        return AuditItem(written, "not_album_write", STATUS_MESSAGES["not_album_write"], current)
    left_alone: AuditStatus | None = None
    if not _as_scanned(now, written):
        left_alone = "changed_since_scan"
    elif not _as_written(now, written, album_write):
        left_alone = "changed_since_write"
    if left_alone is not None:
        return AuditItem(written, left_alone, STATUS_MESSAGES[left_alone], current)
    context, matches_credit = (
        candidate_release_context(
            session,
            album_write.candidate_id,
            written_artist=album_write.artist,
            written_album_artist=album_write.album_artist,
        )
        if album_write.candidate_id
        else (None, False)
    )
    album_from_context = bool(
        context is not None
        and context.has_release
        and album_write.album
        and album_title_key(album_write.album) == album_title_key(written.candidate_album)
    )
    if album_from_context:
        plan = plan_release_identity(
            current,
            context=context,
            album_from_context=True,
            album_changed=True,
            artist_changed=None,
            album_artist_changed=None,
            written_artist_matches_context=matches_credit,
            written_album_artist=album_write.album_artist,
        )
        if context is None:
            raise AssertionError("an album taken from the context needs that context")
        conflict = bool(
            context.release_group_id
            and current.release_group_id
            and current.release_group_id != (context.release_group_id,)
        )
        same_release = (
            current.album_id == (context.release_id,)
            if context.release_id is not None
            else current.release_group_id == (context.release_group_id,)
        )
        if plan.tags is None or (same_release and not conflict):
            # The file names the release the write chose; identifiers it lacks (a release
            # type, an artist id) are incomplete, not stale: nothing to repair.
            return AuditItem(written, "ok", STATUS_MESSAGES["ok"], current, context=context)
        return AuditItem(
            written,
            "set_release",
            STATUS_MESSAGES["set_release"],
            current,
            plan,
            context,
            release_group_conflict=conflict,
            ids_missing=not current.album_id,
        )
    if context is not None and context.has_release:
        # The approval kept the file's album (a lock, or a confident-field approval that recorded
        # the current album): the write did not change the album, so its release ids stay.
        return AuditItem(written, "ok", STATUS_MESSAGES["album_kept"], current, context=context)
    if not current.has_release_scoped():
        return AuditItem(written, "ok", STATUS_MESSAGES["ok"], current, context=context)
    album_id = current.first_album_id
    evidence = (
        None
        if album_id is None
        else release_title_evidence(
            session,
            index,
            album_id=album_id,
            recording_ids=[
                *current.recording_id,
                *(
                    []
                    if context is None or context.recording_id is None
                    else [context.recording_id]
                ),
            ],
            run_id=_candidate_run(session, album_write.candidate_id),
        )
    )
    if evidence is not None and _describes(evidence, album_write.album):
        return AuditItem(
            written,
            "ok",
            "The file's release is the written album (the write did not change the album).",
            current,
            context=context,
            evidence=evidence,
        )
    plan = plan_release_identity(
        current,
        context=None,
        album_from_context=False,
        album_changed=True,
        artist_changed=None,
        album_artist_changed=None,
        written_album_artist=album_write.album_artist,
    )
    status: AuditStatus = "remove_stale" if evidence is not None else "unverified"
    return AuditItem(
        written,
        status,
        STATUS_MESSAGES[status],
        current,
        plan,
        context,
        evidence=evidence,
    )


def mark_conflict_groups(items: Sequence[AuditItem]) -> list[dict[str, Any]]:
    """Case c: one release id on files with different written albums (sets ``conflict_group``)."""

    by_release: dict[str, list[AuditItem]] = defaultdict(list)
    for item in items:
        if item.current is not None and item.current.first_album_id:
            by_release[item.current.first_album_id].append(item)
    groups: list[dict[str, Any]] = []
    for album_id, members in sorted(by_release.items()):
        albums = {album_title_key(item.album) for item in members}
        if len(albums) < 2:
            continue
        evidence = next((item.evidence for item in members if item.evidence), None)
        for item in members:
            item.conflict_group = album_id
        groups.append(
            {
                "album_id": album_id,
                "release_title": None if evidence is None else evidence.get("release_title"),
                "album_count": len(albums),
                "file_count": len(members),
                "files": [
                    {
                        "path": str(item.written.path),
                        "album": item.album,
                        "status": item.status,
                    }
                    for item in members
                ],
            }
        )
    return groups


def summarize(items: Sequence[AuditItem], groups: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Counts by status, case, format and conflict group."""

    statuses: Counter[str] = Counter(str(item.status) for item in items)
    by_format: dict[str, Counter[str]] = defaultdict(Counter)
    for item in items:
        media_format = media_format_for_path(item.written.path)
        by_format[media_format.key if media_format is not None else "other"][item.status] += 1
    set_release = [item for item in items if item.status == "set_release"]
    return {
        "files": len(items),
        "by_status": {status: statuses.get(status, 0) for status in AUDIT_STATUSES},
        "case_a_set_release": len(set_release),
        "case_a_ids_missing": sum(item.ids_missing for item in set_release),
        "case_a_release_differs": sum(not item.ids_missing for item in set_release),
        "case_a_release_group_conflict": sum(item.release_group_conflict for item in set_release),
        "case_b_remove_stale": statuses.get("remove_stale", 0),
        "case_b_unverified": statuses.get("unverified", 0),
        "case_c_conflict_groups": len(groups),
        "case_c_conflict_files": sum(int(group["file_count"]) for group in groups),
        "repairable": sum(item.repairable for item in items),
        "with_identifiers": sum(
            1 for item in items if item.current is not None and not item.current.is_empty()
        ),
        "by_format": {key: dict(sorted(value.items())) for key, value in sorted(by_format.items())},
    }


def audit_files(
    session_factory: sessionmaker[Session],
    index: WriteIndex,
    files: Sequence[WrittenFile],
    *,
    reader: AlbumReader = read_album_tags,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[AuditItem]:
    """Read and classify a batch of written files (read-only)."""

    albums = read_albums(files, reader, is_cancelled=is_cancelled)
    items: list[AuditItem] = []
    with session_factory() as session:
        for written, now in zip(files, albums, strict=True):
            gui_yield.pause_for_gui()
            items.append(classify(session, index, written, now))
    return items


__all__ = [
    "AUDIT_STATUSES",
    "DEFAULT_ITEM_STATUSES",
    "REPAIRABLE_STATUSES",
    "STATUS_MESSAGES",
    "AuditItem",
    "AuditStatus",
    "FileWrite",
    "WriteIndex",
    "WrittenFile",
    "album_write_of",
    "audit_files",
    "classify",
    "load_write_index",
    "mark_conflict_groups",
    "read_albums",
    "release_title_evidence",
    "summarize",
    "written_files",
]
