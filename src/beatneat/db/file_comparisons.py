"""Bounded keyset reads and guarded, short saves of comparison evidence."""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from sqlalchemy import column, func, select, table, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.data_generations import next_generation
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path, scope_expressions
from beatneat.db.left_out_files import LeftOutFiles, left_out_files
from beatneat.db.models import InventoryRecordModel as Track
from beatneat.db.repositories import RootRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot

PAGE: Final = 128
AGREEMENT_PROGRESS: Final = "file-comparison-progress"
FINDINGS: Final = ("different", "sound", "conflict", "sound_saved", "sound_lost", "sound_uncertain")
_COLUMNS: Final = (
    "inventory_record_id",
    "path_key",
    "size_bytes",
    "modified_time_ns",
    "sha256",
    "source",
    "recorded_at_ns",
    "audio_sha256",
    "audio_version",
    "audio_at_ns",
    "outcome",
    "checked_at_ns",
    "observed_size",
    "observed_mtime_ns",
    "observed_sha256",
    "last_problem",
    "generation",
)
_SAVED = table("file_comparisons", *(column(name) for name in _COLUMNS))
_CHECKS = table(
    "file_check_memory",
    *(
        column(name)
        for name in (
            "normalized_path",
            "check_kind",
            "size_bytes",
            "modified_time_ns",
            "result",
            "check_version",
            "checked_at",
        )
    ),
)
_SAVE = text("""
INSERT INTO file_comparisons (
    inventory_record_id,path_key,size_bytes,modified_time_ns,sha256,source,recorded_at_ns,
    audio_sha256,audio_version,audio_at_ns,outcome,checked_at_ns,
    observed_size,observed_mtime_ns,observed_sha256,last_problem,generation
)
SELECT :inventory_record_id,:path_key,:size_bytes,:modified_time_ns,:sha256,:source,:recorded_at_ns,
    :audio_sha256,:audio_version,:audio_at_ns,:outcome,:checked_at_ns,
    :observed_size,:observed_mtime_ns,:observed_sha256,:last_problem,:generation
FROM inventory_records i
WHERE i.id=:inventory_record_id AND i.normalized_path=:key AND i.path=:path
    AND i.size_bytes=:scan_size AND i.modified_time_ns=:scan_time
    AND i.status!='unavailable'
    AND (:previous IS NULL OR EXISTS (
        SELECT 1 FROM file_comparisons WHERE inventory_record_id=i.id
    ))
ON CONFLICT(inventory_record_id) DO UPDATE SET
    path_key=excluded.path_key,size_bytes=excluded.size_bytes,
    modified_time_ns=excluded.modified_time_ns,sha256=excluded.sha256,
    source=excluded.source,recorded_at_ns=excluded.recorded_at_ns,
    audio_sha256=excluded.audio_sha256,audio_version=excluded.audio_version,
    audio_at_ns=excluded.audio_at_ns,outcome=excluded.outcome,checked_at_ns=excluded.checked_at_ns,
    observed_size=excluded.observed_size,observed_mtime_ns=excluded.observed_mtime_ns,
    observed_sha256=excluded.observed_sha256,last_problem=excluded.last_problem,
    generation=excluded.generation
WHERE file_comparisons.generation=:previous
""")


def current_generation(factory: SessionFactory) -> int:
    """Read the high-water mark before streaming a filter across multiple transactions."""
    with factory() as session:
        number = session.scalar(
            text("SELECT generation FROM data_generations WHERE name='comparison_saves'")
        )
    if not isinstance(number, int) or number < 0:
        raise RuntimeError("Cannot read the comparison generation.")
    return number


def carry_path(session: Session, track_id: int, old: str, new: str) -> None:
    """Follow a verified BeatNeat Rename or its Undo, never a general scan or re-link."""
    if (
        old != new
        and session.scalar(
            select(_SAVED.c.inventory_record_id).where(
                _SAVED.c.inventory_record_id == track_id, _SAVED.c.path_key == path_key(old)
            )
        )
        is not None
    ):
        session.execute(
            text(
                "UPDATE file_comparisons SET path_key=:new, generation=:generation "
                "WHERE inventory_record_id=:id AND path_key=:old"
            ),
            {
                "id": track_id,
                "old": path_key(old),
                "new": path_key(new),
                "generation": next_generation(session, "comparison_saves"),
            },
        )


def path_key(key: str) -> bytes:
    return hashlib.sha256(key.encode("utf-8")).digest()


def selected_paths(paths: object, folder: object = None) -> tuple[Path, ...]:
    if paths is None:
        return ()
    if (
        folder is not None
        or not isinstance(paths, list)
        or not paths
        or any(
            not isinstance(path, str)
            or not Path(path).is_absolute()
            or "\0" in path
            or ".." in Path(path).parts
            for path in paths
        )
    ):
        raise ValueError("Choose individual files by full path or choose one folder.")
    names = tuple(Path(path) for path in paths)
    if len({normalize_path(path) for path in names}) != len(names):
        raise ValueError("Choose each file only once.")
    return names


@dataclass(frozen=True, slots=True)
class Scope:
    roots: tuple[ScanRoot, ...]
    folders: list[str]
    paths: tuple[Path, ...] = ()

    @property
    def identity(self) -> tuple[object, ...]:
        # Preserve existing folder checkpoints and review agreements.
        return (self.roots, self.paths) if self.paths else self.roots

    def named(self) -> list[ColumnElement[bool]]:
        if not self.paths:
            return []
        return scope_expressions(InventoryFilter(scope_required=True, scope_files=self.paths))

    @classmethod
    def read(
        cls, factory: SessionFactory, folder: str | None, paths: list[str] | None = None
    ) -> Scope:
        names = selected_paths(paths, folder)
        with factory() as session:
            roots = tuple(
                ScanRoot(root.path, recursive=root.recursive)
                for root in RootRepository(session).list_roots()
            )
        folders = [str(root.path) for root in roots]
        if folder is not None:
            if not isinstance(folder, str) or not Path(folder).is_absolute():
                raise ValueError("Choose a saved Library folder.")
            roots = tuple(
                root for root in roots if normalize_path(root.path) == normalize_path(folder)
            )
            if not roots:
                raise ValueError("Choose a saved Library folder.")
        return cls(roots, folders, names)

    def filters(self, *, count: bool = False) -> list[ColumnElement[bool]]:
        filters = scope_expressions(
            InventoryFilter(
                scope_required=bool(self.roots), scope_roots=self.roots, include_unavailable=False
            )
        )
        if count and len(self.roots) == 1:
            # The Library's prefix test handles recursive settings. Add an indexed
            # range too, avoiding a whole Library scan for a small saved folder.
            key = normalize_path(self.roots[0].path).rstrip("\\/") + os.sep
            filters.extend(
                [
                    Track.normalized_path >= key,
                    Track.normalized_path < key[:-1] + chr(ord(os.sep) + 1),
                ]
            )
        return filters + self.named()

    def counts(self, factory: SessionFactory) -> tuple[int, int, int]:
        with factory() as session:
            count, size, last = session.execute(
                select(func.count(), func.sum(Track.size_bytes), func.max(Track.id)).where(
                    *self.filters(count=True)
                )
            ).one()
        return int(count), int(size or 0), int(last or 0)

    def left_out(self, factory: SessionFactory, total: int) -> LeftOutFiles:
        """The files of these folders that no check reads: the last scan did not find them."""

        roots = InventoryFilter(scope_required=bool(self.roots), scope_roots=self.roots)
        with factory() as session:
            left = left_out_files(session, where=scope_expressions(roots) + self.named())
        # A stale selection can name files no longer listed.
        missing = max(0, len(self.paths) - total - left.gone - left.unreachable)
        return left._replace(unreachable=left.unreachable + missing)


@dataclass(frozen=True, slots=True)
class File:
    id: int
    path: Path
    key: str
    size: int
    mtime: int
    previous: int | None
    saved: Mapping[str, Any]
    checks: Mapping[str, Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class Selection:
    """A bounded explicit choice or a whole filter frozen at its reviewed generation."""

    ids: tuple[int, ...] = ()
    kinds: tuple[str, ...] = ()
    cutoff: int = 0


def files(
    factory: SessionFactory,
    scope: Scope,
    *,
    after: int,
    last: int,
    outcome: str | None = None,
    limit: int = PAGE,
    legacy: bool = False,
    selection: Selection | None = None,
) -> list[File]:
    """No cursor or session stays open while a share answers."""
    query = (
        select(
            Track.id,
            Track.path,
            Track.normalized_path,
            Track.size_bytes.label("size"),
            Track.modified_time_ns.label("mtime"),
            _SAVED,
        )
        .select_from(Track)
        .join(_SAVED, _SAVED.c.inventory_record_id == Track.id, isouter=outcome is None)
        .where(*scope.filters())
    )
    if selection is not None:
        if selection.ids:
            query = query.where(Track.id.in_(selection.ids))
        else:
            query = query.where(
                _SAVED.c.outcome.in_(selection.kinds),
                _SAVED.c.generation <= selection.cutoff,
                _SAVED.c.last_problem.is_(None),
            )
    key: Any
    if outcome is None:
        key = Track.id
    else:
        query = query.where(_SAVED.c.outcome == outcome)
        key = _SAVED.c.inventory_record_id
    query = query.where(key > after, key <= last).order_by(key).limit(limit)
    with factory() as session:
        rows = session.execute(query).mappings().all()
        checks: dict[str, dict[str, Mapping[str, Any]]] = {}
        if legacy:
            needed = [row["normalized_path"] for row in rows if row["sha256"] is None]
            if needed:
                for entry in session.execute(
                    select(_CHECKS).where(
                        _CHECKS.c.normalized_path.in_(needed),
                        _CHECKS.c.check_kind.in_(("file_sha256", "audio_payload")),
                    )
                ).mappings():
                    checks.setdefault(entry["normalized_path"], {})[entry["check_kind"]] = dict(
                        entry
                    )
    result = []
    for row in rows:
        normalized = str(row["normalized_path"])
        current = row["path_key"] == path_key(normalized)
        # Never offer another path's comparison for agreement. An outstanding
        # warning follows the Library id until a fresh read resolves it.
        saved = dict(row) if current else {}
        if not current and row["outcome"] in FINDINGS:
            saved = {**row, "last_problem": "moved"}
        result.append(
            File(
                row["id"],
                Path(row["path"]),
                normalized,
                row["size"],
                row["mtime"],
                row["generation"],
                saved,
                checks.get(normalized, {}),
            )
        )
    return result


def pages(
    factory: SessionFactory,
    scope: Scope,
    *,
    after: int,
    last: int,
    legacy: bool = True,
    selection: Selection | None = None,
) -> Iterator[list[File]]:
    if len(scope.paths) > PAGE:
        # Resolve the long list once. Recheck the path and ID range on each page so a
        # concurrent move cannot turn a selected name into a wider scan.
        with factory() as session:
            positions = session.execute(
                select(Track.id, Track.normalized_path)
                .where(*scope.filters(), Track.id > after, Track.id <= last)
                .order_by(Track.id)
            ).all()
        for start in range(0, len(positions), PAGE):
            part = positions[start : start + PAGE]
            bounded = replace(scope, paths=tuple(Path(name) for _, name in part))
            rows = files(
                factory,
                bounded,
                after=part[0][0] - 1,
                last=part[-1][0],
                legacy=legacy,
                selection=selection,
            )
            if rows:
                yield rows
        return
    while after < last:
        rows = files(
            factory, scope, after=after, last=last, legacy=legacy, limit=PAGE, selection=selection
        )
        if not rows:
            break
        yield rows
        after = rows[-1].id


def save(session: Session, rows: Sequence[dict[str, Any]]) -> set[int]:
    """Return just the rejected identities. Keep all neighboring valid records."""
    if not rows:
        return set()
    generation = next_generation(session, "comparison_saves")
    result = session.connection().execute(_SAVE, [dict(row, generation=generation) for row in rows])
    if result.rowcount == len(rows):
        return set()
    expected = {row["inventory_record_id"] for row in rows}
    saved = session.scalars(
        select(_SAVED.c.inventory_record_id).where(
            _SAVED.c.inventory_record_id.in_(expected), _SAVED.c.generation == generation
        )
    )
    return expected.difference(saved)


def save_retries(session: Session, run: str, page: int, rows: dict[int, str]) -> None:
    """One bounded page in the comparison transaction. A crash can replay a page."""
    session.execute(
        text("DELETE FROM file_comparison_retries WHERE run_id=:run AND page=:page"),
        dict(run=run, page=page),
    )
    session.execute(
        text(
            "INSERT INTO file_comparison_retries(run_id,page,inventory_record_id,cause) "
            "VALUES (:run,:page,:id,:cause)"
        ),
        [dict(run=run, page=page, id=number, cause=cause) for number, cause in rows.items()],
    )


def discard_progress(connection: Connection, run: str) -> None:
    """Discard retries with the terminal status, including interrupted predecessors.

    Keep both copies until the successor finishes. Its saved position can still
    refer to the older pages if another interruption occurs during the handoff.
    """
    runs = (
        connection.execute(
            text("""
            WITH RECURSIVE finished(id) AS (
                SELECT run_id FROM operation_runs
                WHERE run_id=:run AND operation='library.changed_files.run'
                  AND status IN ('completed','cancelled','failed')
                UNION
                SELECT previous.run_id FROM finished
                JOIN operation_runs current ON current.run_id=finished.id
                JOIN operation_runs previous
                  ON previous.run_id=json_extract(current.progress_document,'$.resumed_from')
                WHERE previous.operation=current.operation AND previous.status='interrupted'
            )
            SELECT id FROM finished
        """),
            {"run": run},
        )
        .scalars()
        .all()
    )
    if runs:
        connection.execute(
            text("DELETE FROM file_comparison_retries WHERE run_id=:run"),
            [{"run": item} for item in runs],
        )
        connection.execute(
            text("DELETE FROM provider_cache_entries WHERE provider=:provider AND cache_key=:run"),
            [{"run": item, "provider": AGREEMENT_PROGRESS} for item in runs],
        )


def copy_retries(session: Session, previous: str, run: str, start: int, pages: int) -> None:
    """An interrupted run continues under a new ID, independent of old run retention."""
    session.execute(
        text(
            "INSERT OR IGNORE INTO file_comparison_retries(run_id,page,inventory_record_id,cause) "
            "SELECT :run,page,inventory_record_id,cause FROM file_comparison_retries "
            "WHERE run_id=:previous AND page>=:start AND page<:pages"
        ),
        dict(previous=previous, run=run, start=start, pages=pages),
    )


def retries(factory: SessionFactory, run: str, page: int) -> dict[int, str]:
    with factory() as session:
        rows = session.execute(
            text(
                "SELECT inventory_record_id,cause FROM file_comparison_retries "
                "WHERE run_id=:run AND page=:page ORDER BY inventory_record_id LIMIT :limit"
            ),
            dict(run=run, page=page, limit=PAGE + 1),
        )
        result = {number: cause for number, cause in rows}
    if not 1 <= len(result) <= PAGE:
        raise ValueError("The file check's retry list changed. Start a new check.")
    return result


@dataclass(frozen=True, slots=True)
class Stored:
    """The saved records of a scope: how many, their results, when the latest was made, and when
    the first and the last of the files were checked."""

    whole: int
    audio: int
    counts: Counter[str]
    recorded_at: int
    checked_at: int
    checked_since: int = 0
    # Files that an earlier version left at the result before the one that failed to read them.
    not_read_again: int = 0


def checks(
    factory: SessionFactory, operation: str, *, named: bool
) -> Iterator[tuple[str | None, str, list[str] | None]]:
    """The scope and state of each file check, latest first. A run that used
    the present files from now on is no check: it read its own files only."""

    with factory() as session:
        rows = session.execute(
            text(
                "SELECT json_extract(arguments_document,'$.folder'), status, "
                "json_extract(arguments_document,'$.paths') FROM operation_runs "
                "WHERE operation=:operation "
                "AND json_extract(arguments_document,'$.accept') IS NULL "
                "AND json_extract(arguments_document,'$.selected') IS NULL "
                "AND (:named OR json_extract(arguments_document,'$.paths') IS NULL) "
                "ORDER BY submitted_at DESC, rowid DESC"
            ),
            {"operation": operation, "named": named},
        )
        for folder, status, paths in rows:
            yield folder, status, json.loads(paths) if paths is not None else None


def stored(factory: SessionFactory, scope: Scope) -> Stored:
    """Count earlier records, matching the current normalized path even after a rename."""
    query = (
        select(
            Track.normalized_path,
            _SAVED.c.path_key,
            _SAVED.c.sha256.is_not(None),
            _SAVED.c.audio_sha256.is_not(None),
            _SAVED.c.outcome,
            func.max(
                func.coalesce(_SAVED.c.recorded_at_ns, 0), func.coalesce(_SAVED.c.audio_at_ns, 0)
            ),
            _SAVED.c.checked_at_ns,
            _SAVED.c.last_problem.is_not(None),
        )
        .select_from(_SAVED)
        .join(Track, Track.id == _SAVED.c.inventory_record_id)
        .where(*scope.filters(count=True))
    )
    whole = audio = recorded = checked = since = unread = 0
    counts: Counter[str] = Counter()
    with factory() as session:
        rows = session.connection().execute(query)
        for name, key, hashed, sound, outcome, made, seen, problem in rows:
            if key == path_key(name) or outcome in FINDINGS:
                counts[outcome] += 1
                whole += int(hashed)
                audio += int(sound and not hashed)
                # Plain comparisons: two calls of max() for each row cost more in a large Library.
                if made > recorded:
                    recorded = made
                if seen > checked:
                    checked = seen
                if seen < since or not since:
                    since = seen
                if problem and outcome not in FINDINGS:
                    unread += 1
    return Stored(whole, audio, counts, recorded, checked, since, unread)


def other_checks(factory: SessionFactory, scope: Scope) -> Iterator[File]:
    """Only candidate Duplicates records. Keep at most one file's checks at a time."""
    query = (
        select(
            Track.id,
            Track.normalized_path,
            Track.size_bytes,
            Track.modified_time_ns,
            _SAVED.c.path_key,
            _SAVED.c.sha256.is_not(None),
            _SAVED.c.audio_sha256.is_not(None),
            _SAVED.c.outcome,
            _CHECKS.c.check_kind,
            _CHECKS.c.result,
            _CHECKS.c.check_version,
            _CHECKS.c.checked_at,
        )
        .select_from(_CHECKS)
        .join(Track, Track.normalized_path == _CHECKS.c.normalized_path)
        .outerjoin(_SAVED, Track.id == _SAVED.c.inventory_record_id)
        .where(
            *scope.filters(count=True),
            _CHECKS.c.size_bytes == Track.size_bytes,
            _CHECKS.c.modified_time_ns == Track.modified_time_ns,
            _CHECKS.c.check_kind.in_(("file_sha256", "audio_payload")),
        )
        .order_by(_CHECKS.c.normalized_path)
    )
    current: File | None = None
    with factory() as session:
        for (
            i,
            name,
            size,
            mtime,
            key,
            whole,
            audio,
            outcome,
            kind,
            value,
            version,
            at,
        ) in session.connection().execute(query):
            if outcome in FINDINGS or ((whole or audio) and path_key(name) == key):
                continue
            if current is None or name != current.key:
                if current is not None:
                    yield current
                checks: dict[str, Mapping[str, Any]] = {}
                current = File(i, Path(name), name, size, mtime, None, {}, checks)
            checks[kind] = dict(
                size_bytes=size,
                modified_time_ns=mtime,
                result=value,
                check_version=version,
                checked_at=at,
            )
        if current is not None:
            yield current
