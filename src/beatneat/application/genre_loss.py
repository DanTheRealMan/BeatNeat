"""Genres an older write lost: the genre-loss audit (0.8.37 part QX).

Before 0.8.36 a FLAC, Ogg, MP4/M4A, WMA or APE write kept only a file's first genre: the writers
replaced every value of the genre field with the one the inventory held (0.8.36 part LM fixed the
writers; an unchanged first genre now keeps every value). A file that had "Rock" and "Blues" and
was written for its title came out with "Rock" alone.

The audit finds every current file whose earliest journaled write was such a write (its tag
before-state names a non-ID3 tag system: ``vorbis``, ``mp4``, ``apev2``, ``asf``) and whose
before-image held more genres than the file holds now:

* the **before-image** is the genres the journal's before-state recorded (``tag_before_state``
  on the write's ``PREPARED`` event, every value in order); when the write recorded none, the
  backup file the journal names is read (never written) when ``read_backups`` allows it;
* the file's genres **now** are the inventory's (``inventory_records.genres``; a row read before
  0.8.36 gives its first genre: ``library.genres.read`` reads the rest);
* both sides go through the genre rules (``GenrePolicy.parts``: junk dropped, merged, the
  canonical spelling), so a junk genre or a merged spelling is never counted as lost;
* a file's history follows renames and moves (the journal's targets and
  ``inventory_path_history``), so a write whose file was renamed later still counts.

Each finding is ``collapsed`` (the file still holds the before-image's first genre: the old
writers' signature, the genres were lost by accident) or ``replaced`` (its first genre changed
since: a later write or the genre repair may have changed it on purpose). The genre repair turns
the findings into proposals under ``genre_loss_restore`` (reason ``lost``): collapsed ones
(``collapsed``, the default), every one (``all``) or none (``off``). Nothing is ever written here.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.genre_policy import genre_policy
from beatneat.application.genre_repair import (
    EarliestWrite,
    JournalIndex,
    former_paths,
)
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.genre_policy import GenrePolicy, genre_key
from beatneat.domain.genre_values import genres_from_document

# The tag systems whose writers kept only the first genre before 0.8.36.
NON_ID3_SYSTEMS: Final = frozenset({"vorbis", "mp4", "apev2", "asf"})
# A write without a before-state is judged by its file's extension.
_ID3_SUFFIXES: Final = frozenset({".mp3", ".mp2"})
COLLAPSED: Final = "collapsed"
REPLACED: Final = "replaced"
KIND_LABELS: Final[dict[str, str]] = {
    COLLAPSED: "A write kept only the first genre",
    REPLACED: "The first genre changed since",
}
ORIGIN_LABELS: Final[dict[str, str]] = {
    "journal": "The write journal's before-state",
    "backup_file": "The backup file the journal names",
}

type BackupReader = Callable[[Path], tuple[str, ...]]


def default_backup_reader(path: Path) -> tuple[str, ...]:
    """Every genre a backup file's tag holds (read-only; the audio is not read)."""

    from beatneat.application.genre_reading import read_file_genres

    return read_file_genres(path)


@dataclass(frozen=True, slots=True)
class GenreLoss:
    """One current file whose earliest write lost genres."""

    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    # The genres the inventory holds now, as stored (the execute compares them with the file).
    current: tuple[str, ...]
    before: tuple[str, ...]
    lost: tuple[str, ...]
    kind: str
    origin: str
    write: EarliestWrite
    # ``current`` under the genre rules.
    now: tuple[str, ...] = ()

    @property
    def restored(self) -> tuple[str, ...]:
        """The genres a restore writes: the before-image's, in its order, then any genre the
        file holds now that the before-image did not have."""

        found = list(self.before)
        keys = {genre_key(value) for value in found}
        for value in self.now or self.current:
            if genre_key(value) not in keys:
                keys.add(genre_key(value))
                found.append(value)
        return tuple(found)

    def document(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "path": self.path,
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "current_genres": list(self.current),
            "before_genres": list(self.before),
            "lost_genres": list(self.lost),
            "restored_genres": list(self.restored),
            "kind": self.kind,
            "origin": self.origin,
            "write": {
                "operation_id": self.write.operation_id,
                "occurred_at": self.write.occurred_at,
                "source": self.write.source,
                "tag_system": self.write.tag_system,
                "backup": self.write.backup,
            },
        }


@dataclass(slots=True)
class GenreLossReport:
    """What the audit found and what it could not judge."""

    losses: list[GenreLoss] = field(default_factory=list)
    stats: Counter[str] = field(default_factory=Counter)
    stopped: bool = False

    def counts(self) -> dict[str, Any]:
        by_kind = Counter(loss.kind for loss in self.losses)
        by_origin = Counter(loss.origin for loss in self.losses)
        by_system = Counter(str(loss.write.tag_system or "unknown") for loss in self.losses)
        lost = Counter(value for loss in self.losses for value in loss.lost)
        return {
            "files": len(self.losses),
            "by_kind": dict(sorted(by_kind.items())),
            "by_origin": dict(sorted(by_origin.items())),
            "by_tag_system": dict(sorted(by_system.items())),
            "lost_genres": sum(len(loss.lost) for loss in self.losses),
            "most_lost": dict(lost.most_common(25)),
            **{key: int(value) for key, value in sorted(self.stats.items())},
        }


def normalised_genres(values: Iterable[str], policy: GenrePolicy) -> tuple[str, ...]:
    """``values`` as the genre rules write them, in order, each genre once."""

    found: list[str] = []
    keys: set[str] = set()
    for value in values:
        for part in policy.parts(value):
            key = genre_key(part)
            if key not in keys:
                keys.add(key)
                found.append(part)
    return tuple(found)


def _non_id3(write: EarliestWrite) -> bool:
    if write.tag_system is not None:
        return write.tag_system in NON_ID3_SYSTEMS
    return Path(write.source).suffix.casefold() not in _ID3_SUFFIXES


def judge(
    write: EarliestWrite,
    current: Sequence[str],
    policy: GenrePolicy,
    *,
    backup_genres: Sequence[str] | None = None,
) -> tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
    """(kind, before, now, lost) for one file, or None when it lost nothing.

    ``backup_genres`` stands in for a write that recorded no before-state (the backup file's
    genres)."""

    raw = write.before_genres if write.has_before_state else tuple(backup_genres or ())
    before = normalised_genres(raw, policy)
    if len(before) < 2:
        return None  # one genre or none: nothing a first-genre write could drop
    now = normalised_genres(current, policy)
    have = {genre_key(value) for value in now}
    lost = tuple(value for value in before if genre_key(value) not in have)
    if not lost:
        return None
    kind = COLLAPSED if now and genre_key(now[0]) == genre_key(before[0]) else REPLACED
    return kind, before, now, lost


def find_genre_losses(
    session_factory: sessionmaker[Session],
    settings: Any,
    *,
    journal: JournalIndex | None = None,
    paths: Sequence[str] | None = None,
    read_backups: bool = True,
    reader: BackupReader = default_backup_reader,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> GenreLossReport:
    """Every current file an older non-ID3 write took genres from (read-only; see the module).

    ``journal`` reuses an index the caller already read (the genre repair's plan reads one);
    ``paths`` narrows the audit to those files; ``read_backups`` False never opens a file (a
    write without a before-state is then counted as ``backup_not_read``)."""

    report = GenreLossReport()
    # One scale for the whole audit: the journal's events (when it is read here), then the files.
    read_journal = journal is None
    journal_total = 0
    with session_factory() as session:
        policy = genre_policy(session, settings)
        records = _current_records(session, paths)
        if journal is None:
            if progress is not None:
                journal_total = _journal_events(session)
            reporter = progress

            def journal_progress(done: int, _total: int, message: str) -> None:
                if reporter is not None:
                    reporter(done, journal_total + len(records), message)

            journal = JournalIndex.load(
                session,
                is_cancelled=is_cancelled,
                progress=journal_progress if progress is not None else None,
            )
        if journal.stopped:
            report.stopped = True
            return report
        history = former_paths(session, [record[0] for record in records])
    report.stats["journal_events"] = journal.events
    offset = journal_total if read_journal else 0
    total = len(records)
    for index, (record_id, path, size, mtime, genre, document) in enumerate(records, start=1):
        if index % 2000 == 0:
            if is_cancelled is not None and is_cancelled():
                report.stopped = True
                break
            if progress is not None:
                progress(
                    offset + index, offset + total, "Comparing genres with the earliest writes"
                )
        write = journal.earliest_of([path, *history.get(record_id, [])])
        if write is None:
            continue
        report.stats["files_written"] += 1
        if not _non_id3(write):
            continue
        report.stats["files_written_non_id3"] += 1
        current = genres_from_document(document, genre)
        backup: tuple[str, ...] | None = None
        origin = "journal"
        if not write.has_before_state:
            if not write.backup:
                report.stats["no_before_image"] += 1
                continue
            if not read_backups:
                report.stats["backup_not_read"] += 1
                continue
            try:
                backup = reader(Path(write.backup))
            except Exception:
                report.stats["backup_unreadable"] += 1
                continue
            origin = "backup_file"
            report.stats["backup_read"] += 1
        found = judge(write, current, policy, backup_genres=backup)
        if found is None:
            continue
        kind, before, now, lost = found
        report.losses.append(
            GenreLoss(
                record_id=int(record_id),
                path=str(path),
                size_bytes=int(size),
                modified_time_ns=int(mtime),
                current=tuple(current),
                before=before,
                lost=lost,
                kind=kind,
                origin=origin,
                write=write,
                now=now,
            )
        )
    if progress is not None and not report.stopped:
        progress(offset + total, offset + total, "Comparing genres with the earliest writes")
    report.stats["files_checked"] = index - 1 if report.stopped else total
    return report


def _journal_events(session: Session) -> int:
    return int(
        session.execute(
            text(
                "SELECT count(*) FROM file_transaction_events WHERE transaction_kind = "
                "'file_apply' AND event_type IN ('INTENT_RECORDED', 'PREPARED')"
            )
        ).scalar_one()
    )


def _current_records(session: Session, paths: Sequence[str] | None) -> list[tuple[Any, ...]]:
    record = InventoryRecordModel
    query = (
        select(
            record.id,
            record.path,
            record.size_bytes,
            record.modified_time_ns,
            record.genre,
            record.genres,
        )
        .where(record.status == "ok")
        .order_by(record.id)
    )
    if paths is None:
        # 0.9.10: your library (``db/inventory_scope``). A named file is read wherever it is.
        query = query.where(*library_files(session))
    wanted = None if paths is None else {os.path.normcase(os.path.abspath(path)) for path in paths}
    return [
        tuple(row)
        for row in session.execute(query.execution_options(yield_per=500))
        if wanted is None or os.path.normcase(os.path.abspath(str(row[1]))) in wanted
    ]


def losses_by_record(report: GenreLossReport) -> Mapping[int, GenreLoss]:
    return {loss.record_id: loss for loss in report.losses}


__all__ = [
    "COLLAPSED",
    "KIND_LABELS",
    "NON_ID3_SYSTEMS",
    "ORIGIN_LABELS",
    "REPLACED",
    "GenreLoss",
    "GenreLossReport",
    "default_backup_reader",
    "find_genre_losses",
    "judge",
    "losses_by_record",
    "normalised_genres",
]
