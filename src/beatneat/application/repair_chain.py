"""The repairs that came right before a tag write, for Undo of both together (0.8.61).

When an approved file is damaged, Apply may repair it first (``automation/apply_repairs.py``):
the final-frame trim (a receipt in ``audio_repair_receipts``) and the duration header, FLAC and
(0.8.63) MP4 container repairs (entries of the lossless repair journal), and (0.8.63) the MPEG
Layer II conversion (entries of the MP2 container journal, ``library.mp2_in_mp3``). Each keeps its
own Undo, and Activity lists it as its own row. This module finds, read-only, the repairs a tag
write sits on: a repair whose result is exactly the bytes the write started from (its manifest's
source SHA-256, same path), then the repair whose result is that repair's start, and so on. Undo
of the change and its repair together undoes the write first, then these repairs newest first.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from sqlalchemy import bindparam, text

from beatneat.db.inventory_scope import normalize_path

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

type ChainKind = Literal[
    "final_frames", "duration_header", "flac_rebuild", "mp4_container", "mp2_conversion"
]
# The lossless repair journal's kinds an Apply may run first (0.8.63: the MP4 container repair).
_JOURNAL_KINDS: Final[Mapping[str, ChainKind]] = {
    "duration_header": "duration_header",
    "flac_rebuild": "flac_rebuild",
    "mp4_container": "mp4_container",
}
_JOURNAL_LIMIT: Final = 2_000
_PATH_BATCH: Final = 500


@dataclass(frozen=True, slots=True)
class ChainedRepair:
    """One repair that can still be undone: where, which, and the bytes before and after."""

    path: str
    kind: ChainKind
    operation_id: str
    before_sha256: str
    after_sha256: str
    removed_bytes: int | None = None


def repair_records(
    session_factory: sessionmaker[Session], paths: Iterable[str]
) -> dict[str, list[ChainedRepair]]:
    """Every repair of ``paths`` that is not undone, by normalized path (two bounded reads)."""

    wanted = {normalize_path(Path(path)): str(path) for path in paths}
    found: dict[str, list[ChainedRepair]] = {}
    if not wanted:
        return found
    exact = sorted(set(wanted.values()))
    statement = text(
        "SELECT operation_id, path, removed_bytes, before_sha256, after_sha256, backup_path, "
        "removed_data, removed_offset FROM audio_repair_receipts "
        # 0.8.64: finished repairs only (a pending receipt's Undo settles it first).
        "WHERE undone_at IS NULL AND state = 'done' AND path IN :paths"
    ).bindparams(bindparam("paths", expanding=True))
    with session_factory() as session:
        for start in range(0, len(exact), _PATH_BATCH):
            rows = session.execute(statement, {"paths": exact[start : start + _PATH_BATCH]})
            for row in rows.mappings():
                undoable = row["backup_path"] is not None or (
                    row["removed_data"] is not None and row["removed_offset"] is not None
                )
                if not undoable:
                    continue
                key = normalize_path(Path(str(row["path"])))
                found.setdefault(key, []).append(
                    ChainedRepair(
                        path=str(row["path"]),
                        kind="final_frames",
                        operation_id=str(row["operation_id"]),
                        before_sha256=str(row["before_sha256"]),
                        after_sha256=str(row["after_sha256"]),
                        removed_bytes=int(row["removed_bytes"] or 0),
                    )
                )
    from beatneat.db.media_repair_journal import AUDIO_REPAIR_SPEC
    from beatneat.db.plex_repair_journal import RepairJournal

    journal = RepairJournal(session_factory, AUDIO_REPAIR_SPEC)
    for entry in journal.list_recent(limit=_JOURNAL_LIMIT, states=("REPAIRED",)):
        key = normalize_path(Path(entry.scope))
        kind = str(entry.started.get("kind") or "")
        chain_kind = _JOURNAL_KINDS.get(kind)
        if key not in wanted or chain_kind is None:
            continue
        found.setdefault(key, []).append(
            ChainedRepair(
                path=entry.scope,
                kind=chain_kind,
                operation_id=entry.entry_id,
                before_sha256=str(entry.started.get("sha256") or ""),
                after_sha256=str(entry.outcome.get("sha256") or ""),
            )
        )
    # 0.8.63: Layer II conversions Apply ran first (Convert it first); a rename is no repair.
    from beatneat.db.media_repair_journal import MP2_CONTAINER_SPEC

    conversions = RepairJournal(session_factory, MP2_CONTAINER_SPEC)
    for entry in conversions.list_recent(limit=_JOURNAL_LIMIT, states=("CONVERTED",)):
        key = normalize_path(Path(entry.scope))
        if key not in wanted:
            continue
        found.setdefault(key, []).append(
            ChainedRepair(
                path=entry.scope,
                kind="mp2_conversion",
                operation_id=entry.entry_id,
                before_sha256=str(entry.started.get("sha256") or ""),
                after_sha256=str(entry.outcome.get("sha256") or ""),
            )
        )
    return found


def chain_to(records: Sequence[ChainedRepair], sha256: str) -> tuple[ChainedRepair, ...]:
    """The repairs that end in the bytes ``sha256``, oldest first."""

    chain: list[ChainedRepair] = []
    wanted = sha256
    seen: set[str] = set()
    while wanted and wanted not in seen:
        seen.add(wanted)
        found = next((item for item in records if item.after_sha256 == wanted), None)
        if found is None:
            break
        chain.insert(0, found)
        wanted = found.before_sha256
    return tuple(chain)


def repairs_before_writes(
    session_factory: sessionmaker[Session], sources: Mapping[str, tuple[str, str]]
) -> dict[str, tuple[ChainedRepair, ...]]:
    """For each write (operation id -> its source path and SHA-256), the repairs it sits on;
    writes without any are left out."""

    records = repair_records(session_factory, (path for path, _sha in sources.values()))
    if not records:
        return {}
    chained: dict[str, tuple[ChainedRepair, ...]] = {}
    for operation, (path, sha) in sources.items():
        chain = chain_to(records.get(normalize_path(Path(path)), []), sha)
        if chain:
            chained[operation] = chain
    return chained


__all__ = ["ChainedRepair", "chain_to", "repair_records", "repairs_before_writes"]
