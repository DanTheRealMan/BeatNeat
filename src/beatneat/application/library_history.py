"""What BeatNeat's records say happened to a Library path (0.8.37 part QX).

The comparison with backup copies (``application/backup_comparison``) and the scheduled Library
manifest check (``application/manifest_check``) both ask, for a path that is missing or changed,
whether the app did it. :class:`LibraryHistory` answers from the database alone, in one read:

* **seen**: every path an inventory record holds or held (``inventory_records`` and
  ``inventory_path_history``): a path the app never saw was gone (or changed) before its first
  scan of that folder;
* **moves**: the renames and moves of committed metadata writes (the write journal's source and
  target, undone writes left out: ``credits_audit.journal_index``), the former paths of each
  record (``inventory_path_history``) and lossless conversions (the source's FLAC);
* **written**: every path a committed write, cover write, MPEG Layer II conversion, RIFF or
  audio repair or truncated-frame repair changed in place (its bytes changed on purpose);
* **known**: each path's size at its last scan or write, and whether a scan saw it changed outside
  the app since; **writes** gives the journaled writes of one path (their sizes and hashes), read
  only when asked for: a written path alone never proves that its file is still whole;
* **removals**: every completed managed removal (``duplicate_recovery_events``: duplicate
  copies, Library Delete, unreadable files) by its path, with its recovery copy, its kept copy
  and whether a restore brought it back.

Nothing is read but the database; nothing is written.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat import platform_paths
from beatneat.filesystem.path_identity import library_key

if TYPE_CHECKING:
    from beatneat.application.credits_audit import JournalIndex, JournalWrite

# A removal of these kinds was a duplicate copy's (the duplicates pass, or the early August
# removal kind).
_DUPLICATE_KEYS: Final = ("duplicate_run_id", "duplicate_group_id", "duplicate_kept_path")
MAX_HOPS: Final = 64


def path_key(path: str) -> str:
    """A path as the inventory spells its ``normalized_path`` (case folded, a mapped drive's
    UNC spelling as the drive, a long-path prefix dropped)."""

    text = str(path)
    if text[:8].casefold() == "\\\\?\\unc\\":
        text = "\\\\" + text[8:]
    elif text.startswith("\\\\?\\"):
        text = text[4:]
    return library_key(text)


@dataclass(frozen=True, slots=True)
class Removal:
    """One completed managed removal of a Library file."""

    operation_id: str
    sequence: int
    kind: str
    path: str
    reason: str
    detail: str | None
    destination: str | None
    recovery_path: str | None
    size_bytes: int | None
    kept_path: str | None
    run_id: str | None
    occurred_at: str
    restored: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "kind": self.kind,
            "path": self.path,
            "reason": self.reason,
            "detail": self.detail,
            "destination": self.destination,
            "recovery_path": self.recovery_path,
            "size_bytes": self.size_bytes,
            "kept_path": self.kept_path,
            "run_id": self.run_id,
            "occurred_at": self.occurred_at,
            "restored": self.restored,
        }


@dataclass(frozen=True, slots=True)
class KnownFile:
    """What the Library last recorded of a file: its size, and a change made outside since."""

    size: int
    outside: bool = False
    modified_time_ns: int | None = None


def _no_writes(_key: str) -> list[JournalWrite]:
    return []


@dataclass(slots=True)
class LibraryHistory:
    """The records' answers (see the module); build it with :func:`load_history`."""

    seen: set[str] = field(default_factory=set)
    current: dict[str, int] = field(default_factory=dict)
    record_path: dict[int, str] = field(default_factory=dict)
    discovered: dict[int, datetime] = field(default_factory=dict)
    former: dict[str, int] = field(default_factory=dict)
    moves: dict[str, str] = field(default_factory=dict)
    written: set[str] = field(default_factory=set)
    # The paths a conversion or an audio repair changed, with the sizes it left (as far as it
    # recorded them): these are not in the write journal.
    reshaped: dict[str, set[int]] = field(default_factory=dict)
    known: dict[str, KnownFile] = field(default_factory=dict)
    # The committed writes that led to a path, newest first.
    writes: Callable[[str], list[JournalWrite]] = _no_writes
    removals: dict[str, list[Removal]] = field(default_factory=dict)
    stats: Counter[str] = field(default_factory=Counter)

    def record_of(self, key: str) -> int | None:
        """The inventory record that holds (or held) ``key``."""

        found = self.current.get(key)
        return found if found is not None else self.former.get(key)

    def first_seen(self, key: str) -> datetime | None:
        record = self.record_of(key)
        return None if record is None else self.discovered.get(record)

    def chain(self, key: str, present: Callable[[str], bool]) -> list[str]:
        """``key`` and every path the records moved it to, until a present one (or the end)."""

        found = [key]
        current = key
        for _hop in range(MAX_HOPS):
            if present(current):
                break
            following = self.moves.get(current)
            if following is None:
                record = self.former.get(current)
                path = None if record is None else self.record_path.get(record)
                following = None if path is None else path_key(path)
            if following is None or following in found:
                break
            found.append(following)
            current = following
        return found

    def removal_of(self, keys: Iterable[str]) -> Removal | None:
        """The latest removal of any of ``keys`` that no restore brought back."""

        found = [
            removal
            for key in keys
            for removal in self.removals.get(key, ())
            if not removal.restored
        ]
        return max(found, key=lambda item: item.sequence) if found else None

    def written_any(self, keys: Iterable[str]) -> bool:
        return any(key in self.written for key in keys)

    def was_seen(self, keys: Iterable[str]) -> bool:
        return any(key in self.seen for key in keys)


def _iso(value: object) -> str:
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=UTC)
        return moment.isoformat()
    return "" if value is None else str(value)


def _moment(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return None


def _details(payload: object) -> dict[str, Any]:
    try:
        document = json.loads(str(payload))
    except (TypeError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    details = document.get("details")
    found = dict(details) if isinstance(details, dict) else {}
    found.setdefault("_message", document.get("message"))
    found.setdefault("_source_path", document.get("source_path"))
    return found


def _removal_reason(kind: str, details: Mapping[str, Any]) -> tuple[str, str | None]:
    if kind == "duplicate_remove" or any(details.get(key) for key in _DUPLICATE_KEYS):
        proof = details.get("duplicate_proof_kind") or details.get("duplicate_quality_reason")
        return "duplicate", None if proof is None else str(proof)
    if details.get("unreadable_kind"):
        return "unreadable", str(details["unreadable_kind"])
    message = details.get("_message")
    return "deleted", None if message is None else str(message)[:300]


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _load_inventory(session: Session, history: LibraryHistory) -> None:
    for record_id, normalized, path, status, discovered, size, modified, outside in session.execute(
        text(
            "SELECT id, normalized_path, path, status, discovered_at, size_bytes, "
            "modified_time_ns, outside_change_observed_at_ns FROM inventory_records ORDER BY id"
        )
    ):
        key = str(normalized)
        history.seen.add(key)
        history.known[key] = KnownFile(int(size or 0), outside is not None, modified)
        history.record_path[int(record_id)] = str(path)
        moment = _moment(discovered)
        if moment is not None:
            history.discovered[int(record_id)] = moment
        if status == "ok":
            history.current[key] = int(record_id)
    for record_id, normalized in session.execute(
        text("SELECT inventory_record_id, normalized_path FROM inventory_path_history")
    ):
        key = str(normalized)
        history.seen.add(key)
        history.former.setdefault(key, int(record_id))


def _load_journal(session_factory: sessionmaker[Session], history: LibraryHistory) -> None:
    from beatneat.application.credits_audit import journal_index

    index = journal_index(session_factory)
    for operation, pairs in index.events.items():
        if operation in index.undone or operation in index.undone_covers:
            continue
        for target, source in pairs:
            if not source or source == "None":
                continue
            source_key = path_key(source)
            history.written.add(source_key)
            history.seen.add(source_key)
            if target and target != "None":
                target_key = path_key(target)
                history.written.add(target_key)
                history.seen.add(target_key)
                if target_key != source_key:
                    history.moves[source_key] = target_key
    history.stats["journal_operations"] = len(index.events)
    history.writes = _Writes(session_factory, index)


class _Writes:
    """The journaled writes of the few paths a caller asks about (sizes and hashes, no tags)."""

    def __init__(self, session_factory: sessionmaker[Session], index: JournalIndex) -> None:
        from beatneat.application.credits_audit import WriteJournal

        self._session_factory = session_factory
        self._index = index
        self._journal = WriteJournal()
        self._keys: set[str] = set()
        self._operations: set[str] = set()

    def __call__(self, key: str) -> list[JournalWrite]:
        from beatneat.application.credits_audit import chain_of, extend_write_journal

        if key not in self._keys:
            extend_write_journal(
                self._session_factory,
                self._journal,
                self._index,
                [key],
                loaded_keys=self._keys,
                loaded_operations=self._operations,
                before_states=False,
            )
        return chain_of(self._journal, Path(key))


def _load_conversions(session: Session, history: LibraryHistory) -> None:
    undone: set[str] = set()
    completed: list[tuple[str, str, dict[str, Any]]] = []
    for operation_id, event_type, source, payload in session.execute(
        text(
            "SELECT operation_id, event_type, source_path, payload_document FROM "
            "lossless_conversion_events WHERE event_type IN ('COMPLETED', 'UNDONE') "
            "ORDER BY sequence"
        )
    ):
        if event_type == "UNDONE":
            undone.add(str(operation_id))
        else:
            completed.append((str(operation_id), str(source), _details(payload)))
    for operation_id, source, details in completed:
        target = details.get("target_path")
        if operation_id in undone or not isinstance(target, str) or not target:
            continue
        source_key, target_key = path_key(source), path_key(target)
        history.written.update((source_key, target_key))
        for key in (source_key, target_key):
            history.reshaped.setdefault(key, set())
        history.seen.add(source_key)
        if source_key != target_key:
            history.moves[source_key] = target_key
    history.stats["lossless_conversions"] = len(completed)
    for table, done in (
        ("mp2_container_events", ("CONVERTED", "RENAMED")),
        ("riff_mp3_repair_events", ("REPAIRED",)),
        ("audio_repair_events", ("REPAIRED",)),
    ):
        for source, payload in session.execute(
            text(
                f"SELECT source_path, payload_document FROM {table} WHERE event_type IN "  # nosec B608 # fixed table names
                f"({', '.join(repr(value) for value in done)})"
            )
        ):
            history.written.add(path_key(str(source)))
            _reshape(history, str(source), _details(payload).get("size_bytes"))
            history.stats[f"{table}_entries"] += 1
    # 0.8.64: a rolled-back trim changed nothing; a pending one may have (until it is settled).
    for path, size in session.execute(
        text("SELECT path, after_size FROM audio_repair_receipts WHERE state != 'rolled_back'")
    ):
        history.written.add(path_key(str(path)))
        _reshape(history, str(path), size)
        history.stats["truncated_frame_repairs"] += 1


def _reshape(history: LibraryHistory, path: str, size: object) -> None:
    sizes = history.reshaped.setdefault(path_key(path), set())
    if isinstance(size, int) and not isinstance(size, bool):
        sizes.add(size)


def _load_removals(session: Session, history: LibraryHistory) -> None:
    restored: set[str] = set()
    found: list[Removal] = []
    for operation_id, sequence, kind, payload, occurred_at in session.execute(
        text(
            "SELECT operation_id, sequence, transaction_kind, payload_document, occurred_at "
            "FROM duplicate_recovery_events WHERE event_type = 'COMPLETED' ORDER BY sequence"
        )
    ):
        details = _details(payload)
        if kind == "duplicate_restore":
            parent = details.get("parent_operation_id")
            if parent:
                restored.add(str(parent))
            continue
        if details.get("artifact") == "folder_art":
            continue
        path = details.get("path") or details.get("_source_path")
        if not isinstance(path, str) or not path:
            continue
        reason, detail = _removal_reason(str(kind), details)
        kept = details.get("duplicate_kept_path")
        found.append(
            Removal(
                operation_id=str(operation_id),
                sequence=int(sequence),
                kind=str(kind),
                path=path,
                reason=reason,
                detail=detail,
                destination=None
                if details.get("destination") is None
                else str(details["destination"]),
                recovery_path=None
                if details.get("recovery_path") is None
                else str(details["recovery_path"]),
                size_bytes=_optional_int(details.get("size_bytes")),
                kept_path=kept if isinstance(kept, str) and kept else None,
                run_id=str(
                    details.get("duplicate_run_id")
                    or details.get("library_delete_run_id")
                    or details.get("duplicate_batch_run_id")
                    or ""
                )
                or None,
                occurred_at=_iso(occurred_at),
            )
        )
    for removal in found:
        key = path_key(removal.path)
        history.seen.add(key)
        history.removals.setdefault(key, []).append(
            replace(removal, restored=removal.operation_id in restored)
        )
    history.stats["removals"] = len(found)
    history.stats["restored_removals"] = sum(1 for item in found if item.operation_id in restored)


def load_history(
    session_factory: sessionmaker[Session],
    *,
    progress: Callable[[int, int, str], None] | None = None,
) -> LibraryHistory:
    """Read the records once (see the module)."""

    history = LibraryHistory()
    steps: tuple[tuple[str, Callable[[], None]], ...] = (
        ("inventory", lambda: _with_session(session_factory, _load_inventory, history)),
        ("journal", lambda: _load_journal(session_factory, history)),
        ("conversions", lambda: _with_session(session_factory, _load_conversions, history)),
        ("removals", lambda: _with_session(session_factory, _load_removals, history)),
    )
    for position, (name, step) in enumerate(steps):
        if progress is not None:
            progress(position, len(steps), f"Reading the app's records: {name}")
        try:
            step()
        except Exception as error:  # a table an older database lacks: say so, go on
            history.stats[f"unreadable_{name}"] += 1
            history.stats[f"error_{name}_{type(error).__name__}"] += 1
    if progress is not None:
        progress(len(steps), len(steps), "Reading the app's records")
    return history


def _with_session(
    session_factory: sessionmaker[Session],
    step: Callable[[Session, LibraryHistory], None],
    history: LibraryHistory,
) -> None:
    with session_factory() as session:
        step(session, history)


def recovery_state(removal: Removal) -> str:
    """Where a removed file's copy is now: ``present``, ``changed`` (another size),
    ``missing``, ``recycle_bin`` (not managed recovery) or ``none`` (nothing recorded)."""

    if removal.destination is not None and removal.destination != "managed_recovery":
        return "recycle_bin"
    if not removal.recovery_path:
        return "none"
    try:
        size = platform_paths.managed_path(Path(removal.recovery_path)).stat().st_size
    except OSError:
        return "missing"
    if removal.size_bytes is not None and size != removal.size_bytes:
        return "changed"
    return "present"


__all__ = [
    "MAX_HOPS",
    "KnownFile",
    "LibraryHistory",
    "Removal",
    "load_history",
    "path_key",
    "recovery_state",
]
