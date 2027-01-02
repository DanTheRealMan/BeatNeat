"""The research lane beside the write lane of one server (0.7.78).

Until 0.7.78 a server ran whatever its clients sent at once, and the batch driver kept research
(``library.process``, ``library.deep_research``: provider requests plus database writes of evidence)
and media writes (Full Auto) apart by hand: group N+1 was researched only after group N had been
written (research 50 h and writes 38 h of one library-wide run, one after the other). Inside one
Full Auto batch the tool already overlaps the next wave's research with the ordered writes, through
the same process-wide provider rate limiters and the same SQLite transaction design (short write
transactions, a 60 s busy timeout).

Every operation the automation transports run is registered in the activity registry
(``activity.py``); a **lane** is a class of them:

* ``research``: :data:`RESEARCH_OPERATIONS` (they read files and write evidence, never media);
* ``write``: every catalog operation whose effect writes media;
* other operations (reads, reviews, settings) are in no lane and are never held back.

A research operation and a write may run at the same time when the setting
``research_lane_concurrent`` is on (the default) and their **scopes** are disjoint (0.7.90 part B:
or the research only reads files into its own cache, :data:`CACHE_ONLY_OPERATIONS`): the exact
paths each names (``paths``, ``path``, a selection's paths, a removal's successors) or the folders
it covers (``folders``, ``roots``). An operation whose files cannot be told from its arguments
(an Undo by operation id, an album-cohort cover, ``duplicates.auto_deduplicate``) overlaps
everything. With the setting off the two lanes take turns. Two operations of one lane are never
held back (as before 0.7.78: several research calls run at once, two writes are kept apart by
exact source identity). The admission runs under the registry's lock, with the write gate, so a
research call and a write cannot both be admitted on one path.

A synchronous call that cannot start is refused at once (:class:`LaneUnavailableError`, HTTP 409
``lane_conflict`` / ``lane_busy`` with ``Retry-After``); a run (``operations.runs.submit``)
waits ``queued`` until it can start.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Final, Literal

type Lane = Literal["research", "write"]

RESEARCH_OPERATIONS: Final = frozenset(
    {
        "library.process",
        "library.deep_research",
        "library.identify",
        "library.fingerprint",
        "library.provider_retries.run_due",
        # 0.7.88 part B: reads audio files and writes their cached quality profiles.
        "library.audio_quality.analyze",
        # 0.8.37 (part RP): the full-decode verification of named files.
        "library.decode_verify.check",
        "library.lossy_origin.audit",
        # 0.9.1: reads audio files and keeps what was found at their starts and ends.
        "audio.trim.find",
        "library.tempo_key.preview",
        "library.mood.preview",
        "library.tempo_key.batch.preview",
        "library.mood.batch.preview",
        "library.tempo_key.batch.measure",
        "library.mood.batch.measure",
        "library.lyrics.batch.lookup",
        "review.lyrics.preview",
        # 0.8.61: reads MusicBrainz and stores Review proposals; it never writes a file.
        "library.musicbrainz_recheck.start",
        # 0.8.62: a plugin run stores findings, evidence and Review proposals; it never writes a
        # library file.
        "library.plugins.run",
    }
)
# 0.7.90 (part B): research operations that only read files and write their own cache, keyed
# by each file's size and modification time and never stored for a file that changed while it
# was read. With ``research_lane_concurrent`` on they run beside every media write, whatever
# files the write names (without it, during a tranche the audio-quality analysis
# chunks reported "Waiting for the write lane (lane_conflict: library.tranche.execute)" for
# about 1.5 hours, because a tranche job names no paths and so overlaps everything). A write is
# not held back by them either. With the setting off they take turns like any research.
CACHE_ONLY_OPERATIONS: Final = frozenset(
    {
        "library.audio_quality.analyze",
        "library.decode_verify.check",
        "library.lossy_origin.audit",
        "audio.trim.find",
        "library.tempo_key.batch.measure",
        "library.mood.batch.measure",
        "library.lyrics.batch.lookup",
    }
)
MEDIA_WRITE_EFFECTS: Final = frozenset({"writes media", "writes media and database"})
# 0.9.13: they change where the Library's songs are, so no file is written at the same time.
PATH_CHANGES: Final = frozenset(
    {"library.moved_folder.takeover.execute", "library.moved_folder.undo.execute"}
)
# The calls that start a run are in no lane: the run's own operation is admitted to its lane.
UNLANED_OPERATIONS: Final = frozenset({"operations.runs.submit", "operations.runs.resume"})
# Arguments naming the exact files an operation reads or writes.
_PATH_KEYS: Final = frozenset({"path", "paths", "playlist_successor", "selected_files"})
# Arguments naming folders an operation covers (every file below them).
_ROOT_KEYS: Final = frozenset({"folders", "roots", "scan_roots"})
# Lists of objects whose ``path`` fields count (review.apply.bulk_execute, discover_many;
# 0.7.82: the ``batches`` of a planned execute, each with its ``paths``; 0.9.1: a trim's
# ``requests``).
_NESTED_KEYS: Final = frozenset({"selections", "items", "batches", "requests"})
# Mappings whose keys and values are paths (library.delete.execute's successors).
_PATH_MAPPING_KEYS: Final = frozenset({"successor_paths"})
REFRESH_SECONDS: Final = 30.0
RETRY_AFTER_SECONDS: Final = 30


def lane_of(operation: str, effect: str | None) -> Lane | None:
    """The lane of one catalog operation (``None``: it is never held back)."""

    if operation in RESEARCH_OPERATIONS:
        return "research"
    if operation in UNLANED_OPERATIONS:
        return None
    if effect in MEDIA_WRITE_EFFECTS or operation in PATH_CHANGES:
        return "write"
    return None


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def lane_key(path: str) -> str:
    """How a lane scope names a file (0.7.96 part C: a research call's narrowing)."""

    return _key(path)


@dataclass(frozen=True, slots=True)
class LaneScope:
    """The files one operation names: exact ``paths`` and whole ``roots`` (``None``: all)."""

    paths: frozenset[str] | None
    roots: frozenset[str] = frozenset()

    @property
    def unbounded(self) -> bool:
        return self.paths is None

    @property
    def size(self) -> int | None:
        return None if self.paths is None else len(self.paths) + len(self.roots)

    def overlap(self, other: LaneScope) -> int:
        """How many of this scope's entries the other one names (any, when one is unbounded)."""

        if self.paths is None or other.paths is None:
            return max(1, self.size or 0, other.size or 0)
        shared = len(self.paths & other.paths)
        for path in self.paths:
            if any(_below(path, root) for root in other.roots):
                shared += 1
        for path in other.paths:
            if any(_below(path, root) for root in self.roots):
                shared += 1
        for root in self.roots:
            if any(
                _below(root, other_root) or _below(other_root, root) for other_root in other.roots
            ):
                shared += 1
        return shared


def _below(path: str, root: str) -> bool:
    if path == root:
        return True
    prefix = root if root.endswith(os.sep) else root + os.sep
    return path.startswith(prefix)


UNBOUNDED: Final = LaneScope(paths=None)


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list | tuple):
        return [item for item in value if isinstance(item, str) and item.strip()]
    return []


def scope_of(operation: str, arguments: Mapping[str, Any] | None) -> LaneScope:
    """The files ``arguments`` name (see the module); unbounded when none can be found."""

    if not isinstance(arguments, Mapping):
        return UNBOUNDED
    if operation == "artwork.embed.execute" and arguments.get("scope") != "exact":
        # The default album-cohort scope writes every same-album file, named nowhere.
        return UNBOUNDED
    paths: set[str] = set()
    roots: set[str] = set()

    def collect(document: Mapping[str, Any], depth: int) -> None:
        for name, value in document.items():
            if name in _PATH_KEYS:
                paths.update(_key(item) for item in _strings(value))
            elif name in _ROOT_KEYS:
                roots.update(_key(item) for item in _strings(value))
            elif name in _PATH_MAPPING_KEYS and isinstance(value, Mapping):
                for source, target in value.items():
                    paths.update(_key(item) for item in _strings(source) + _strings(target))
            elif name in _NESTED_KEYS and isinstance(value, list) and depth < 2:
                for entry in value:
                    if isinstance(entry, Mapping):
                        collect(entry, depth + 1)

    collect(arguments, 0)
    if not paths and not roots:
        return UNBOUNDED
    return LaneScope(paths=frozenset(paths), roots=frozenset(roots))


class LaneUnavailableError(RuntimeError):
    """An operation's lane cannot take it now (see the module); nothing was started.

    ``code`` is ``lane_conflict`` (a running operation of the other lane names some of the same
    files) or ``lane_busy`` (``research_lane_concurrent`` is off and the other lane is busy).
    """

    retry_after_seconds = RETRY_AFTER_SECONDS

    def __init__(self, message: str, *, code: str, conflicts: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.code = code
        self.conflicts = conflicts

    def document(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": str(self),
            "retry_after_seconds": self.retry_after_seconds,
            "conflicts": self.conflicts,
        }


@dataclass(frozen=True, slots=True)
class LaneEntry:
    """What the lane check needs of one registered operation."""

    activity_id: str
    operation: str
    lane: Lane | None
    scope: LaneScope | None
    run_id: str | None = None
    exclusive_paths: bool = False


class LanePolicy:
    """Whether the lanes overlap (``research_lane_concurrent``) and the admission check.

    The setting is read outside the registry's lock (``refresh``) and cached, so the admission
    under the lock never touches the database; ``set_concurrent`` applies a change at once.
    """

    def __init__(
        self,
        *,
        concurrent: bool = True,
        load: Any | None = None,
        clock: Any = time.monotonic,
        refresh_seconds: float = REFRESH_SECONDS,
        skip_conflicting: bool = False,
        load_skip: Any | None = None,
    ) -> None:
        self._concurrent = bool(concurrent)
        self._load = load
        # 0.7.96 part C (F7, research_lane_conflict skip_conflicting): a research
        # call that names files a write holds runs on the others (``held_paths``).
        self._skip_conflicting = bool(skip_conflicting)
        self._load_skip = load_skip
        self._clock = clock
        self._refresh_seconds = float(refresh_seconds)
        self._loaded_at: float | None = None

    @property
    def concurrent(self) -> bool:
        return self._concurrent

    @property
    def skip_conflicting(self) -> bool:
        return self._skip_conflicting

    def set_skip_conflicting(self, value: bool) -> None:
        self._skip_conflicting = bool(value)

    def set_concurrent(self, value: bool) -> None:
        self._concurrent = bool(value)
        self._loaded_at = self._clock()

    def refresh(self, *, force: bool = False) -> bool:
        """Read the setting again when it is older than the refresh interval (never raises)."""

        if self._load is None:
            return self._concurrent
        now = self._clock()
        if (
            not force
            and self._loaded_at is not None
            and now - self._loaded_at < self._refresh_seconds
        ):
            return self._concurrent
        with suppress(Exception):  # an unreadable setting keeps the last value
            self._concurrent = bool(self._load())
        if self._load_skip is not None:
            with suppress(Exception):
                self._skip_conflicting = bool(self._load_skip())
        self._loaded_at = now
        return self._concurrent

    def held_paths(self, entry: LaneEntry, active: Iterable[LaneEntry]) -> frozenset[str] | None:
        """0.7.96 part C (F7): the exact files of a research ``entry`` that a running
        write of ``active`` holds (all of them beside an unbounded write); None when the entry
        cannot run on a part of its files (another lane, folders named as roots, an unbounded
        scope, or research and writes taking turns)."""

        scope = entry.scope
        if (
            not self._concurrent
            or entry.lane != "research"
            or scope is None
            or scope.paths is None
            or scope.roots
        ):
            return None
        held: set[str] = set()
        for other in active:
            if other.lane != "write" or other.operation in CACHE_ONLY_OPERATIONS:
                continue
            other_scope = other.scope or UNBOUNDED
            if other_scope.paths is None:
                return frozenset(scope.paths)
            held.update(
                path
                for path in scope.paths
                if path in other_scope.paths
                or any(_below(path, root) for root in other_scope.roots)
            )
        return frozenset(held)

    def admit(self, entry: LaneEntry, active: Iterable[LaneEntry]) -> None:
        """Raise :class:`LaneUnavailableError` when ``entry`` may not start beside ``active``."""

        if entry.lane is None:
            return
        scope = entry.scope or UNBOUNDED
        conflicts: list[dict[str, Any]] = []
        for other in active:
            if other.lane is None:
                continue
            if other.lane == entry.lane:
                if entry.lane == "write" and (entry.exclusive_paths or other.exclusive_paths):
                    shared = scope.overlap(other.scope or UNBOUNDED)
                    if shared:
                        raise LaneUnavailableError(
                            "Another change is working on the same files. "
                            "Wait for it to finish before trying again.",
                            code="lane_conflict",
                            conflicts=[_conflict(other, shared)],
                        )
                continue
            if not self._concurrent:
                conflicts.append(_conflict(other, None))
                continue
            if entry.operation in CACHE_ONLY_OPERATIONS or other.operation in CACHE_ONLY_OPERATIONS:
                # 0.7.90 (part B): a cache-only read never conflicts with a write.
                continue
            shared = scope.overlap(other.scope or UNBOUNDED)
            if shared:
                conflicts.append(_conflict(other, shared))
        if not conflicts:
            return
        if not self._concurrent:
            raise LaneUnavailableError(
                (
                    f"This {entry.lane} operation waits while the {conflicts[0]['lane']} lane "
                    "finishes. Research beside writes is off, so research and media writes "
                    "take turns. Retry after the other work finishes, queue this operation, "
                    "or turn the setting on."
                ),
                code="lane_busy",
                conflicts=conflicts,
            )
        raise LaneUnavailableError(
            (
                f"The {conflicts[0]['lane']} lane is working on some of these files. Research "
                "and writing can only run together on different files. Retry after the other "
                "work finishes, choose other files, or queue this operation."
            ),
            code="lane_conflict",
            conflicts=conflicts,
        )

    def document(self, active: Iterable[LaneEntry]) -> dict[str, Any]:
        """The ``lanes`` part of ``system.activity``: what each lane runs now."""

        lanes: dict[str, dict[str, Any]] = {
            name: {"busy": False, "operations": [], "runs": [], "unbounded": False}
            for name in ("write", "research")
        }
        for entry in active:
            if entry.lane is None:
                continue
            lane = lanes[entry.lane]
            lane["busy"] = True
            lane["operations"].append(entry.activity_id)
            if entry.run_id is not None:
                lane["runs"].append(entry.run_id)
            if entry.scope is None or entry.scope.unbounded:
                lane["unbounded"] = True
        return {
            "research_lane_concurrent": self._concurrent,
            "concurrent_now": lanes["write"]["busy"] and lanes["research"]["busy"],
            # 0.7.90 (part B): research that runs beside any write (see CACHE_ONLY_OPERATIONS).
            "cache_only_operations": sorted(CACHE_ONLY_OPERATIONS),
            **lanes,
        }


def _conflict(other: LaneEntry, shared: int | None) -> dict[str, Any]:
    return {
        "operation": other.operation,
        "activity_id": other.activity_id,
        "run_id": other.run_id,
        "lane": other.lane,
        "shared_paths": shared,
    }
