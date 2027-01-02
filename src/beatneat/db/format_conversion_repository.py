"""Append-only format conversion journal matching migrations 0110 and 0201."""

from __future__ import annotations

import json
import socket
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakKeyDictionary

from sqlalchemy import DateTime, bindparam, delete, select, text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import AppSettingModel
from beatneat.db.plex_repair_journal import (
    JournalEntry,
    JournalSpec,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.process_alive import program_still_runs

if TYPE_CHECKING:
    from beatneat.application.playlist_file_transactions import PlaylistSwaps, WithJournal
    from beatneat.application.playlist_file_updates import PlaylistEdit


FORMAT_CONVERSION_SPEC: Final = JournalSpec(
    table="format_conversion_events",
    entry_column="conversion_id",
    scope_column="source_path",
    scope_chars=4096,
    event_types=frozenset(
        {
            "STARTED",
            "STAGED",
            "COMMITTED",
            "FAILED",
            "RECOVERY_REQUIRED",
            "UNDO_STARTED",
            "UNDONE",
            "UNDO_FAILED",
        }
    ),
    transitions=frozenset(
        {
            ("STARTED", "STAGED"),
            ("STARTED", "FAILED"),
            ("STARTED", "RECOVERY_REQUIRED"),
            ("STAGED", "COMMITTED"),
            ("STAGED", "FAILED"),
            ("STAGED", "RECOVERY_REQUIRED"),
            ("COMMITTED", "UNDO_STARTED"),
            ("UNDO_STARTED", "UNDONE"),
            ("UNDO_STARTED", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDO_STARTED"),
            # 0.9.9 (migration 0201): a later start looks at what an earlier one could not settle.
            # It goes on, says that the original is back, or says once more why it can't.
            ("RECOVERY_REQUIRED", "STAGED"),
            ("RECOVERY_REQUIRED", "FAILED"),
            ("RECOVERY_REQUIRED", "RECOVERY_REQUIRED"),
            ("UNDO_FAILED", "UNDO_FAILED"),
        }
    ),
    terminal=frozenset({"FAILED", "UNDONE"}),
    label="format conversion",
)


# The states in which a file is not settled: what its newest event says decides how it stands.
_NOT_SETTLED: Final = (
    "STARTED",
    "STAGED",
    "RECOVERY_REQUIRED",
    "UNDO_STARTED",
    "UNDO_FAILED",
)
_RUN_EVENTS: Final = text(
    "SELECT run_id, event_type, count(*) FROM format_conversion_events "
    "WHERE run_id IN :runs GROUP BY run_id, event_type"
).bindparams(bindparam("runs", expanding=True))
_RUN_SOURCES: Final = text(
    "SELECT source_path, occurred_at FROM format_conversion_events "
    "WHERE run_id = :run AND event_index = 1 ORDER BY occurred_at, sequence"
).columns(occurred_at=DateTime())
_RUN_NOT_SETTLED: Final = (
    text(
        "SELECT event_type, occurred_at, payload_document FROM format_conversion_events AS event "
        "WHERE run_id = :run AND event_type IN :states AND NOT EXISTS ("
        "SELECT 1 FROM format_conversion_events AS later "
        "WHERE later.conversion_id = event.conversion_id AND later.sequence > event.sequence)"
    )
    .bindparams(bindparam("states", expanding=True))
    .columns(occurred_at=DateTime())
)
# A file whose original is gone, or whose copy of it could not be read, ends with its new version,
# and its event says so.
_RUN_UNSURE_ORIGINAL: Final = text(
    "SELECT 1 FROM format_conversion_events WHERE run_id = :run AND event_type = 'COMMITTED' "
    "AND (instr(payload_document, '\"original_gone\"') > 0 "
    "OR instr(payload_document, '\"unread\"') > 0) LIMIT 1"
)
# The newest file of each run but the ones that are known, by the index of the runs.
_OTHER_RUNS: Final = text(
    "WITH RECURSIVE runs(run_id) AS (SELECT min(run_id) FROM format_conversion_events "
    "UNION ALL SELECT (SELECT min(run_id) FROM format_conversion_events "
    "WHERE run_id > runs.run_id) FROM runs WHERE runs.run_id IS NOT NULL) "
    "SELECT conversion_id FROM format_conversion_events WHERE sequence IN ("
    "SELECT (SELECT max(sequence) FROM format_conversion_events AS event "
    "WHERE event.run_id = runs.run_id) FROM runs "
    "WHERE runs.run_id IS NOT NULL AND runs.run_id NOT IN :known "
    "ORDER BY 1 DESC LIMIT :limit) ORDER BY sequence DESC"
).bindparams(bindparam("known", expanding=True))
# The songs that a run began more than once, with every event of them in its order.
# 0.9.13: a big file that was split was begun once for each of its songs, and that is not again.
_RUN_SONGS_AGAIN: Final = text(
    "SELECT conversion_id, source_path, event_type FROM format_conversion_events AS event "
    "WHERE run_id = :run AND source_path IN (SELECT value FROM json_each(:again)) "
    "AND NOT EXISTS (SELECT 1 FROM format_conversion_events AS first "
    "WHERE first.conversion_id = event.conversion_id AND first.event_index = 1 "
    "AND json_type(first.payload_document, '$.details.split') = 'object') "
    "ORDER BY sequence"
)
# How a song's entry ends that left its original at its place.
_TAKEN_BACK: Final = frozenset({"FAILED", "UNDONE"})
# Only a write of these two can go on after a stop. The arguments of other runs can be long.
_RUNS_AT_WORK: Final = text(
    "SELECT run_id, owner, owner_process_id, CASE WHEN operation IN "
    "('library.convert_formats.execute', 'library.sound.execute') "
    "THEN json_extract(arguments_document, '$.confirmation_id') END "
    "FROM operation_runs WHERE status IN ('queued', 'running')"
)
_CLAIMED_BY: Final = text(
    "SELECT claimed_run FROM format_conversion_plans WHERE confirmation_id = :id"
)
_PLANNED_PLAYLISTS: Final = text(
    "SELECT DISTINCT json_extract(edit.value, '$.original.identity.path') "
    "FROM format_conversion_plans AS plan, json_each(plan.plan_document, '$.playlist_edits') "
    "AS edit WHERE plan.claimed_run = :run"
)
# 0.9.13: the big files that were split into songs, with their runs, oldest first.
_SPLITS: Final = text(
    "SELECT DISTINCT source_path, run_id FROM format_conversion_events "
    "WHERE event_index = 1 "
    # Reading every document doubles the time after many conversions: the length sorts most out.
    "AND (:length IS NULL OR length(source_path) = :length) "
    "AND instr(payload_document, '\"split\"') > 0 "
    "AND json_type(payload_document, '$.details.split') = 'object' ORDER BY sequence"
)
_NEWEST_ENTRIES: Final = text(
    "SELECT conversion_id FROM format_conversion_events ORDER BY sequence DESC LIMIT :limit"
)
_RUNS_SINCE: Final = text(
    "SELECT DISTINCT run_id FROM format_conversion_events WHERE sequence > :tip"
)


@dataclass(frozen=True, slots=True)
class FileInRun:
    """A file of a run that is not settled, with what a journal entry says of how it stands."""

    run_id: str
    state: str
    updated_at: datetime
    outcome: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ConversionRun:
    """All files of one run of Audio leveling or Format conversion: how many ended ``written``,
    ``undone`` or ``failed``, the ones that are not settled, one file of each folder in the order
    they began, and the start. ``unsure_original``: a new version stands whose original is gone, or
    could not be read when the row was written."""

    files: int
    ended: Mapping[str, int]
    not_settled: tuple[FileInRun, ...]
    folder_files: tuple[str, ...]
    started_at: datetime
    unsure_original: bool


# A run of 10,000 files is counted again only after its journal has grown.
_COUNTED_LOCK: Final = Lock()
_COUNTED: Final[WeakKeyDictionary[Any, tuple[int, dict[str, ConversionRun]]]] = WeakKeyDictionary()


def newest_file_of_other_runs(
    sessions: SessionFactory, known: Iterable[str], *, limit: int
) -> list[str]:
    """The conversion that changed last in each of the newest runs besides the ``known`` ones."""

    with sessions() as session:
        return list(session.scalars(_OTHER_RUNS, {"known": sorted(known), "limit": limit}))


def larger_runs(sessions: SessionFactory, read: Mapping[str, int]) -> dict[str, ConversionRun]:
    """The runs that hold more files than ``read`` says of them, counted whole."""

    with sessions() as session:
        tip = int(session.scalar(text("SELECT max(sequence) FROM format_conversion_events")) or 0)
        engine = session.get_bind()
        with _COUNTED_LOCK:
            counted_at, counted = _COUNTED.get(engine, (0, {}))
        found = dict(counted) if counted_at <= tip else {}
        if found and counted_at < tip:
            for run in session.scalars(_RUNS_SINCE, {"tip": counted_at}):
                found.pop(run, None)
        events: dict[str, Counter[str]] = {run: Counter() for run in read if run not in found}
        if events:
            for run, event, count in session.execute(_RUN_EVENTS, {"runs": list(events)}):
                events[run][event] = count
        for run, seen in events.items():
            # Also of a run that was read whole: a newer one may push it out of what is read.
            found[run] = _counted_run(session, run, seen)
    with _COUNTED_LOCK:
        _COUNTED[engine] = (tip, found)
    return {run: found[run] for run, files in read.items() if found[run].files > files}


def _counted_run(session: Session, run: str, seen: Counter[str]) -> ConversionRun:
    """Written, failed and undone come once at most in the events of a file. The other states can
    come again (0.9.9: a later start settles what an earlier one could not), so those files are
    read by their newest event, and only where the run has any."""

    sources = session.execute(_RUN_SOURCES, {"run": run}).all()
    seen = _count_without_replaced(session, run, seen, (path for path, _began in sources))
    folders: dict[str, str] = {}
    for path, _began in sources:
        folders.setdefault(path[: max(path.rfind("\\"), path.rfind("/")) + 1], path)
    unfinished = seen["STARTED"] > seen["COMMITTED"] + seen["FAILED"]
    rows = (
        session.execute(_RUN_NOT_SETTLED, {"run": run, "states": list(_NOT_SETTLED)}).all()
        if unfinished or seen["UNDO_STARTED"] > seen["UNDONE"]
        else ()
    )
    not_settled = tuple(
        FileInRun(run, state, at, json.loads(document).get("details") or {})
        for state, at, document in rows
    )
    undoing = sum(file.state in {"UNDO_STARTED", "UNDO_FAILED"} for file in not_settled)
    return ConversionRun(
        files=seen["STARTED"],
        ended={
            "written": seen["COMMITTED"] - seen["UNDONE"] - undoing,
            "undone": seen["UNDONE"],
            "failed": seen["FAILED"],
        },
        not_settled=not_settled,
        folder_files=tuple(folders.values()),
        started_at=sources[0][1],
        unsure_original=session.scalar(_RUN_UNSURE_ORIGINAL, {"run": run}) is not None,
    )


def active_runs(factory: SessionFactory, run_ids: Iterable[str]) -> frozenset[str]:
    """The conversion runs of these that a program still works on, or is about to. One whose program
    ended, and that nobody has marked as interrupted yet, is not one of them. 0.9.10: one that
    another run goes on with is: the files are still written under the run that began."""

    wanted = frozenset(run_ids)
    return wanted & journals_at_work(factory) if wanted else wanted


def journals_at_work(
    factory: SessionFactory, claims: dict[str, str] | None = None
) -> frozenset[str]:
    """0.9.11: the runs that a program works on now, or is about to, and the runs that these go on
    with: their journal entries stand under the run that took the confirmation first. ``claims``
    keeps those from one call to the next."""

    claims = {} if claims is None else claims
    host = socket.gethostname().casefold()
    found: set[str] = set()
    with factory() as session:
        for run_id, owner, process_id, confirmation in session.execute(_RUNS_AT_WORK).all():
            # A program on another computer can't be asked.
            if (
                process_id
                and owner
                and owner.partition(":")[0].casefold() == host
                and not program_still_runs(owner, int(process_id))
            ):
                continue
            found.add(str(run_id))
            if confirmation is not None and confirmation not in claims:
                claimed = session.scalar(_CLAIMED_BY, {"id": confirmation})
                if claimed is not None:
                    claims[confirmation] = str(claimed)
            if confirmation in claims:
                found.add(claims[confirmation])
    return frozenset(found)


def without_replaced(entries: Iterable[JournalEntry]) -> list[JournalEntry]:
    """0.9.10: the entries without those of a song that was taken back, and that the same run wrote
    again: a run that goes on after a stop gives the song an entry of its own.

    0.9.13: the songs that are cut out of one big file are each a song of their own."""

    def song(entry: JournalEntry) -> tuple[str, str, str]:
        part = entry.started["target"] if entry.started.get("split") is not None else ""
        return entry.run_id, entry.scope, str(part)

    found = list(entries)
    newest: dict[tuple[str, str, str], int] = {}
    for entry in found:
        newest[song(entry)] = max(entry.sequence, newest.get(song(entry), 0))
    return [
        entry
        for entry in found
        if entry.state not in _TAKEN_BACK or entry.sequence == newest[song(entry)]
    ]


def _count_without_replaced(
    session: Session, run: str, seen: Counter[str], sources: Iterable[str]
) -> Counter[str]:
    """The events of a run without those of the entries that :func:`without_replaced` leaves out."""

    again = [path for path, times in Counter(sources).items() if times > 1]
    if not again:
        return seen
    songs: dict[str, dict[str, list[str]]] = {}
    for entry, path, event in session.execute(
        _RUN_SONGS_AGAIN, {"run": run, "again": json.dumps(again)}
    ):
        songs.setdefault(path, {}).setdefault(entry, []).append(event)
    left = Counter(seen)
    for entries in songs.values():
        for events in [*entries.values()][:-1]:
            if events[-1] in _TAKEN_BACK:
                left.subtract(events)
    return left


def planned_playlists(factory: SessionFactory, run_id: str) -> tuple[Path, ...]:
    """0.9.11: the playlists that the confirmed plan of this run changes."""

    with factory() as session:
        return tuple(Path(path) for path in session.scalars(_PLANNED_PLAYLISTS, {"run": run_id}))


def split_runs(factory: SessionFactory, source: Path | None = None) -> list[tuple[str, str]]:
    """0.9.13: the albums in one file that a run split, only of ``source`` if given."""

    with factory() as session:
        # SQLite's NOCASE only covers ASCII. Use the same key as the Windows inventory.
        wanted = normalize_path(source) if source is not None else None
        length = None if wanted is None else len(wanted)
        return [
            (str(path), str(run_id))
            for path, run_id in session.execute(_SPLITS, {"length": length})
            if wanted is None or normalize_path(path) == wanted
        ]


def newest_entries(factory: SessionFactory, events: int) -> list[str]:
    """0.9.11: the files that the newest ``events`` events are about, the newest first."""

    with factory() as session:
        return list(dict.fromkeys(session.scalars(_NEWEST_ENTRIES, {"limit": events})))


def has_twin(session: Session, conversion_id: str, sha256: str) -> bool:
    """0.9.9: whether another conversion wrote exactly these bytes. Two copies of a song give the
    same new file twice."""

    rows = session.execute(
        text(
            "SELECT 1 FROM format_conversion_events "
            "WHERE event_type = 'STAGED' AND conversion_id != :id "
            "AND json_extract(payload_document, '$.details.sha256') = :sha256 LIMIT 1"
        ),
        {"id": conversion_id, "sha256": sha256},
    )
    return rows.first() is not None


# The playlists of the conversions that have not ended.
_PENDING: Final = text(
    "SELECT checkpoint.conversion_id, json_extract(edit.value, '$.original.identity.path') "
    "FROM format_conversion_playlist_checkpoints AS checkpoint, "
    "json_each(checkpoint.evidence_document, '$.edits') AS edit "
    "WHERE checkpoint.phase = 'STAGED' AND checkpoint.conversion_id != :exclude "
    "AND (SELECT event_type FROM format_conversion_events AS head "
    "WHERE head.conversion_id = checkpoint.conversion_id "
    "ORDER BY head.event_index DESC LIMIT 1) "
    "IN ('STAGED', 'RECOVERY_REQUIRED', 'UNDO_STARTED') "
    "UNION ALL "
    "SELECT checkpoint.operation_id, json_extract(edit.value, '$.original.identity.path') "
    "FROM lossless_conversion_playlist_checkpoints AS checkpoint, "
    "json_each(checkpoint.evidence_document, '$.edits') AS edit "
    "WHERE checkpoint.phase = 'ORIGINAL_RECOVERY_INTENT' AND checkpoint.operation_id != :exclude "
    "AND (SELECT event_type FROM lossless_conversion_events AS head "
    "WHERE head.operation_id = checkpoint.operation_id "
    "ORDER BY head.event_index DESC LIMIT 1) "
    "IN ('ORIGINAL_RECOVERY_INTENT', 'ORIGINAL_RECOVERED', 'UNDO_STARTED', "
    "'ORIGINAL_RESTORED', 'FLAC_RECOVERED')"
)
# What each Undo that failed had prepared for its playlists at its last try.
_FAILED_UNDOS: Final = text(
    "SELECT undo.conversion_id, file.value FROM format_conversion_playlist_checkpoints AS undo, "
    "json_each(undo.evidence_document, '$.swaps.files') AS file "
    "WHERE undo.phase = 'UNDO_STARTED' AND undo.conversion_id != :exclude "
    "AND undo.conversion_event_sequence = (SELECT max(newest.conversion_event_sequence) "
    "FROM format_conversion_playlist_checkpoints AS newest "
    "WHERE newest.conversion_id = undo.conversion_id AND newest.phase = 'UNDO_STARTED') "
    "AND (SELECT event_type FROM format_conversion_events AS head "
    "WHERE head.conversion_id = undo.conversion_id "
    "ORDER BY head.event_index DESC LIMIT 1) = 'UNDO_FAILED' "
    "UNION ALL "
    "SELECT undo.operation_id, file.value FROM lossless_conversion_playlist_checkpoints AS undo, "
    "json_each(undo.evidence_document, '$.swaps.files') AS file "
    "WHERE undo.phase = 'UNDO_STARTED' AND undo.operation_id != :exclude "
    "AND undo.lossless_event_sequence = (SELECT max(newest.lossless_event_sequence) "
    "FROM lossless_conversion_playlist_checkpoints AS newest "
    "WHERE newest.operation_id = undo.operation_id AND newest.phase = 'UNDO_STARTED') "
    "AND (SELECT event_type FROM lossless_conversion_events AS head "
    "WHERE head.operation_id = undo.operation_id "
    "ORDER BY head.event_index DESC LIMIT 1) = 'UNDO_FAILED'"
)


_HELD_NOW: Final = text(
    "SELECT held.conversion_id FROM format_conversion_events AS held "
    "WHERE held.event_type IN ('RECOVERY_REQUIRED', 'UNDO_FAILED') "
    "AND NOT EXISTS (SELECT 1 FROM format_conversion_events AS later "
    "WHERE later.conversion_id = held.conversion_id AND later.sequence > held.sequence) "
    "ORDER BY held.sequence DESC LIMIT :limit"
)

# 0.9.10: an Undo of a conversion writes its playlist copies before its journal can name them. This
# note says so until then, and the next start finds them by it.
_UNDO_COPIES: Final = "conversion-undo-copies:"


def note_undo_copies(sessions: SessionFactory, operation_id: str) -> None:
    with sessions.begin() as session:
        session.merge(
            AppSettingModel(
                key=_UNDO_COPIES + operation_id, value="{}", updated_at=datetime.now(UTC)
            )
        )


def noted_undo_copies(sessions: SessionFactory) -> tuple[str, ...]:
    with sessions() as session:
        keys = session.scalars(
            select(AppSettingModel.key).where(
                AppSettingModel.key.startswith(_UNDO_COPIES, autoescape=True)
            )
        )
        return tuple(key.removeprefix(_UNDO_COPIES) for key in keys)


def forget_undo_copies(session: Session, operation_id: str) -> None:
    session.execute(
        delete(AppSettingModel).where(AppSettingModel.key == _UNDO_COPIES + operation_id)
    )


def held_entries(
    sessions: SessionFactory, journal: RepairJournal, limit: int
) -> tuple[JournalEntry, ...]:
    """0.9.10: the entries that a start could not settle, the newest first. There are few of them,
    so they are found by their type and not by reading every conversion."""

    with sessions() as session:
        found = list(session.scalars(_HELD_NOW, {"limit": limit}))
    return tuple(entry for entry in map(journal.entry, found) if entry is not None)


def discard_failed_undo_copies(sessions: SessionFactory, still_open: Collection[str]) -> None:
    """0.9.10: remove the prepared copies that Undos left which ended without their song, also by
    0.9.8 and 0.9.9: exactly the files their journals name. The copies of a playlist that is in the
    middle stay for the next try, and those of the conversions that are ``still_open``."""

    from beatneat.application.playlist_file_transactions import discard_settled_swap

    with sessions() as session:
        failed = session.execute(_FAILED_UNDOS, {"exclude": ""}).all()
    for operation_id, value in failed:
        if operation_id in still_open:
            continue
        discard_settled_swap(json.loads(value), str(operation_id))


class FormatConversionPlaylistStore:
    """Bind a complete playlist stage to the audio event in one SQLite commit."""

    def __init__(self, factory: SessionFactory, journal: RepairJournal) -> None:
        self._factory = factory
        self._journal = journal

    def append(
        self,
        event: NewJournalEvent,
        swaps: PlaylistSwaps,
        *,
        target: Path,
        recovery_root: Path,
    ) -> None:
        document = conversion_playlist_document(swaps, event.entry_id)
        validate_conversion_playlist_evidence(
            event.entry_id,
            event.event_type,
            event.scope,
            str(target),
            str(recovery_root),
            document,
        )
        with self._factory.begin() as session:
            written = self._journal._append(session, event, datetime.now(UTC))
            session.execute(
                text(
                    "INSERT INTO format_conversion_playlist_checkpoints "
                    "(conversion_event_sequence, conversion_id, phase, evidence_document) "
                    "VALUES (:sequence, :id, :phase, :evidence)"
                ),
                {
                    "sequence": written.sequence,
                    "id": written.entry_id,
                    "phase": written.event_type,
                    "evidence": document,
                },
            )
            if written.event_type == "UNDO_STARTED":
                forget_undo_copies(session, written.entry_id)

    def swaps(
        self, entry: JournalEntry, *, undo: bool = False, required: bool = True
    ) -> PlaylistSwaps:
        from beatneat.application.playlist_file_transactions import PlaylistSwaps

        if entry.started.get("playlist_bound") is not True:
            return PlaylistSwaps()
        phase = "UNDO_STARTED" if undo else "STAGED"
        with self._factory() as session:
            value = session.execute(
                text(
                    "SELECT evidence_document FROM format_conversion_playlist_checkpoints "
                    "WHERE conversion_id = :id AND phase = :phase "
                    "ORDER BY conversion_event_sequence DESC LIMIT 1"
                ),
                {"id": entry.entry_id, "phase": phase},
            ).scalar_one_or_none()
        if value is None and not required:
            return PlaylistSwaps()
        return validate_conversion_playlist_evidence(
            entry.entry_id,
            phase,
            entry.scope,
            entry.started["target"],
            entry.started["recovery_root"],
            value,
        )

    def require_newest(
        self,
        operation_id: str,
        edit: PlaylistEdit,
        *,
        newest: bool = True,
        copy: Path | None = None,
        keep: WithJournal | None = None,
    ) -> tuple[()]:
        """0.9.10: for an Undo that finds a playlist changed: refuse while a newer change of
        BeatNeat stands in it, or in this ``copy`` of it. No other conversion shares its lines."""

        from beatneat.db.newer_playlist_changes import require_newest_playlist_change

        staged = next(
            event for event in self._journal.events(operation_id) if event.event_type == "STAGED"
        )
        if keep is not None:
            keep(self._factory, staged.occurred_at)
            return ()
        require_newest_playlist_change(self._factory, edit, staged.occurred_at, copy=copy)
        return ()

    def require_no_pending(self, paths: set[Path], *, exclude: str = "") -> None:
        """A partially published conversion retains authority over its playlist files."""
        if self.pending_change(paths, exclude=exclude) is not None:
            raise ValueError("A selected playlist needs recovery from an earlier conversion.")

    def pending_change(self, paths: set[Path], *, exclude: str = "") -> str | None:
        """0.9.11: the ID of the unfinished conversion that changes one of these playlists."""

        if not paths:
            return None
        from beatneat.application.playlist_file_transactions import swap_holds_playlist

        wanted = {normalize_path(path) for path in paths}
        with self._factory() as session:
            pending = session.execute(_PENDING, {"exclude": exclude}).all()
            failed = session.execute(_FAILED_UNDOS, {"exclude": exclude}).all()
        for change, path in pending:
            if normalize_path(Path(path)) in wanted:
                return str(change)
        for identifier, value in failed:
            if swap_holds_playlist(json.loads(value), wanted):
                return str(identifier)
        return None


def conversion_playlist_document(swaps: PlaylistSwaps, operation_id: str) -> str:
    from beatneat.application.playlist_file_transactions import playlist_swaps_document

    return json.dumps(
        {
            # 0.9.10: also the playlists that an Undo leaves as they are.
            "edits": [edit.document() for edit in swaps.edits],
            "swaps": playlist_swaps_document(swaps, operation_id),
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def validate_conversion_playlist_evidence(
    operation_id: object,
    phase: object,
    source: object,
    target: object,
    recovery_root: object,
    document: object,
) -> PlaylistSwaps:
    from beatneat.application.mutation_plan import _playlists_from_document, _require_exact_dict
    from beatneat.application.playlist_file_transactions import playlist_swaps_from_evidence

    if (
        not isinstance(operation_id, str)
        or phase not in ("STAGED", "ORIGINAL_RECOVERY_INTENT", "UNDO_STARTED")
        or not isinstance(source, str)
        or not isinstance(target, str)
        or not isinstance(recovery_root, str)
        or not isinstance(document, str)
        or not 2 <= len(document.encode("utf-8")) <= 262_144
    ):
        raise ValueError("Conversion playlist evidence is missing or exceeds its review limit.")
    validate_hex_id(operation_id, "Conversion id")
    before, after, recovery = Path(source), Path(target), Path(recovery_root)
    if (
        any(not path.is_absolute() or ".." in path.parts for path in (before, after, recovery))
        or before == after
        or before.is_relative_to(recovery)
        or after.is_relative_to(recovery)
    ):
        raise ValueError("Conversion playlist evidence requires exact source and target paths.")
    payload = _require_exact_dict(json.loads(document), {"edits", "swaps"})
    edits = _playlists_from_document(payload["edits"])
    if not edits or any(
        recovery.is_relative_to(edit.library_root)
        or edit.library_root.is_relative_to(recovery)
        or not all(edit.matches_change(entry, before, after) for entry in edit.entries)
        for edit in edits
    ):
        raise ValueError("Playlist edits do not match the exact conversion plan.")
    return playlist_swaps_from_evidence(
        edits,
        payload["swaps"],
        undo=phase == "UNDO_STARTED",
        operation_id=operation_id,
        own_lines=True,
    )
