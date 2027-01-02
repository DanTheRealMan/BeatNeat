"""What the desktop's Home summarizes (0.8.4 part B): the library's size and its recent changes.

Recent changes come from the transaction journals the desktop can undo, one row per applied
batch, newest first:

* a Review batch (a bulk Apply) is one row of its own, and its member files are not repeated;
* single-file writes of one kind that follow each other closely (a run of Applies, of cover
  embeds, of renames or removals) fold into one row with their count and time span, so a Full
  Auto run or an automation batch reads as one change, not hundreds;
* an Undo is a row of its own ("Restored ..."), and the Apply it reversed is marked undone.

A row that is exactly one transaction names it (``operation_id``), so the desktop can offer that
transaction's existing Undo path when it is the one its Undo would reverse. Reading is bounded
(``HomeOverviewRepository``) and never writes.

The read-only operation ``history.recent_changes`` returns the same rows on every automation
interface (``read_recent_changes``), with each row's title (``change_title``) and the row the
latest Undo of its journal would reverse (``latest_undo_targets``: the newest committed Apply no
Undo has reversed, the same transaction the desktop restores as its Undo after a restart).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Final, Literal

from sqlalchemy.orm import Session, sessionmaker

if TYPE_CHECKING:
    from beatneat.application.activity_feed import ActivityEntry

from beatneat.db.home_overview_repository import (
    MAX_JOURNAL_HEADS,
    HomeOverviewRepository,
    JournalHead,
    JournalName,
    LibraryStatusCounts,
)
from beatneat.db.inbox_repository import InboxRepository
from beatneat.db.settings_repository import UserSettingsRepository

ChangeCategory = Literal[
    "tags", "batch", "artwork", "filename", "duplicate_removal", "library_removal", "folder_art"
]

# Single-file writes this close together read as one batch.
BATCH_GAP: Final = timedelta(minutes=10)
DEFAULT_CHANGE_LIMIT: Final = 6
DEFAULT_HEAD_LIMIT: Final = 200
# history.recent_changes: at most this many rows, from at most this many journal heads.
MAX_CHANGE_LIMIT: Final = 50
MAX_HEAD_LIMIT: Final = MAX_JOURNAL_HEADS

# The automation operation that reverses one transaction of each journal whose Undo reverses
# its latest Apply (a removal is restored by ``duplicates.restore`` with its operation id).
UNDO_OPERATIONS: Final[dict[str, str]] = {
    "file": "review.undo",
    "bulk": "review.bulk_undo",
    "artwork": "artwork.undo",
    "filename": "library.rename.undo",
}

# transaction kind -> (category, is_undo)
_KINDS: Final[dict[str, tuple[ChangeCategory, bool]]] = {
    "file_apply": ("tags", False),
    "file_undo": ("tags", True),
    "bulk_file_apply": ("batch", False),
    "bulk_file_undo": ("batch", True),
    "artwork_apply": ("artwork", False),
    "artwork_undo": ("artwork", True),
    "filename_apply": ("filename", False),
    "filename_undo": ("filename", True),
    "duplicate_remove": ("duplicate_removal", False),
    "duplicate_restore": ("duplicate_removal", True),
    "library_delete": ("library_removal", False),
    "folder_art_remove": ("folder_art", False),
    "folder_art_restore": ("folder_art", True),
}


@dataclass(frozen=True, slots=True)
class RecentChange:
    """One row of Home's recent changes."""

    category: ChangeCategory
    is_undo: bool
    # The journal its transactions are in, and the transactions, newest first.
    journal: JournalName
    operation_ids: tuple[str, ...]
    # Files the row changed, and of those the ones whose path changed (tags and folder).
    count: int
    moved: int
    # The newest and the oldest transaction's time (UTC).
    last_at: datetime
    first_at: datetime
    # The file's name and path when the row is one file.
    name: str | None = None
    path: str | None = None
    # A single Apply, or a group of Review writes or of covers, fully reversed by later Undos.
    undone: bool = False
    # 0.8.9 (Activity): where the writes came from ("review", "full_auto", a tool's key), when
    # the caller of ``recent_changes`` names it; Home does not.
    source: str = ""
    # 0.9.10: what its transactions belong to besides their time, and whether the next older one
    # belongs to it too although it was not read: then ``count`` is only what was read.
    batch: str | None = field(default=None, compare=False)
    more: bool = False

    @property
    def operation_id(self) -> str | None:
        """The transaction, when the row is exactly one."""

        return self.operation_ids[0] if len(self.operation_ids) == 1 else None

    @property
    def key(self) -> str:
        return f"{self.journal}:{self.operation_ids[0]}"


@dataclass(frozen=True, slots=True)
class HomeOverview:
    """One background read of Home's facts."""

    status: LibraryStatusCounts
    changes: tuple[RecentChange, ...]
    read_at: datetime
    intake_count: int = 0
    # 0.8.59: Recent activity's rows (``activity_feed.read_home_activity``: one per run, with
    # Plex syncs, leveling, conversions and what failed), when the read included them. Without
    # them Home lists ``changes``.
    activity: tuple[ActivityEntry, ...] | None = None


@dataclass(slots=True)
class _Entry:
    category: ChangeCategory
    is_undo: bool
    journal: JournalName
    sequence: int
    operation_id: str
    parent: str | None
    at: datetime
    count: int
    moved: int
    name: str | None
    path: str | None
    source: str = ""
    removal_batch: str | None = None
    # The stopped batch that kept this write (or whose write this Undo took back).
    batch: str | None = None


def read_home_overview(
    session_factory: sessionmaker[Session],
    *,
    change_limit: int = DEFAULT_CHANGE_LIMIT,
    head_limit: int = DEFAULT_HEAD_LIMIT,
    with_changes: bool = True,
) -> HomeOverview:
    """Read the library's size and its recent changes.

    0.8.10: no longer the fingerprint look-alike group count (1.7 s, 35 s cold, on a
    production-size library): the rail's Duplicates count is the groups Duplicates lists.
    0.8.59: ``with_changes`` false leaves the journals unread (the desktop reads Recent
    activity's rows with ``activity_feed.read_home_activity`` instead).
    """

    with session_factory() as session:
        repository = HomeOverviewRepository(session)
        status = repository.library_status()
        folders = UserSettingsRepository(session).read().intake_folders
        intake_count = InboxRepository(session).waiting_in(folders)
        heads, members = _heads_and_members(repository, head_limit) if with_changes else ((), {})
    return HomeOverview(
        status=status,
        changes=recent_changes(heads, members, limit=change_limit) if with_changes else (),
        read_at=datetime.now(UTC),
        intake_count=intake_count,
    )


def read_recent_changes(
    session_factory: sessionmaker[Session],
    *,
    limit: int = DEFAULT_CHANGE_LIMIT,
    head_limit: int | None = None,
) -> tuple[RecentChange, ...]:
    """Home's recent-change rows alone (``history.recent_changes``), newest first.

    ``limit`` rows (1 to ``MAX_CHANGE_LIMIT``) folded from at most ``head_limit`` journal heads
    (default: Home's 200, more for more rows, at most ``MAX_HEAD_LIMIT``). Read-only.
    """

    if not 1 <= limit <= MAX_CHANGE_LIMIT:
        raise ValueError(f"limit must be from 1 to {MAX_CHANGE_LIMIT}.")
    heads_wanted = (
        min(MAX_HEAD_LIMIT, max(DEFAULT_HEAD_LIMIT, limit * 20))
        if head_limit is None
        else head_limit
    )
    with session_factory() as session:
        heads, members = _heads_and_members(HomeOverviewRepository(session), heads_wanted)
    return recent_changes(heads, members, limit=limit)


def latest_undo_targets(session_factory: sessionmaker[Session]) -> dict[str, str]:
    """Per journal, the transaction its latest Undo would reverse: the newest committed Apply no
    Undo has reversed (what the desktop restores as its Undo after a restart). Read-only.

    0.8.9: the same rule as each store's ``latest_undoable_apply``, read from the newest
    events back and stopping at the answer (``HomeOverviewRepository.undo_targets``).
    """

    with session_factory() as session:
        return HomeOverviewRepository(session).undo_targets()


def undo_operation_for(change: RecentChange, targets: Mapping[str, str]) -> str | None:
    """The automation Undo that reverses exactly this row, when its journal's latest Undo
    would reverse it (one transaction, an Apply, not undone); else None."""

    operation = change.operation_id
    if operation is None or change.is_undo or change.undone:
        return None
    if targets.get(change.journal) != operation:
        return None
    return UNDO_OPERATIONS.get(change.journal)


def _heads_and_members(
    repository: HomeOverviewRepository, head_limit: int
) -> tuple[tuple[JournalHead, ...], dict[str, tuple[str, ...]]]:
    heads = repository.whole_selections(tuple(repository.journal_heads(limit=head_limit)))
    batch_ids = tuple(
        head.operation_id
        for head in heads
        if head.journal == "bulk" and head.transaction_kind == "bulk_file_apply"
    ) + tuple(
        head.parent_operation_id
        for head in heads
        if head.journal == "bulk"
        and head.transaction_kind == "bulk_file_undo"
        and head.parent_operation_id is not None
    )
    members = repository.bulk_member_operation_ids(tuple(dict.fromkeys(batch_ids)))
    return heads, {key: tuple(value) for key, value in members.items()}


def plural(count: int, singular: str, many: str | None = None) -> str:
    """``1 track``, ``3,000 tracks``: a count with its noun."""

    return f"{count:,} {singular if count == 1 else (many or singular + 's')}"


def change_title(change: RecentChange) -> str:
    """What the change did, in the past tense with its count (Home's row title)."""

    count = change.count
    if change.category in {"tags", "batch"}:
        verb = "Restored" if change.is_undo else "Wrote"
        return f"{verb} {plural(count, 'track')}"
    if change.category == "artwork":
        if change.is_undo:
            return f"Restored {plural(count, 'track')} from cover backups"
        return f"Embedded {plural(count, 'cover')}"
    if change.category == "filename":
        if change.is_undo:
            return f"Restored {plural(count, 'file name')}"
        return f"Renamed {plural(count, 'file')}"
    if change.category == "duplicate_removal":
        noun = plural(count, "duplicate copy", "duplicate copies")
        return f"Restored {noun}" if change.is_undo else f"Recycled {noun}"
    if change.category == "folder_art":
        if change.is_undo:
            return f"Restored {plural(count, 'image')}"
        return f"Moved {plural(count, 'folder image')} to recovery"
    return f"Recycled {plural(count, 'file')}"


def recent_changes(
    heads: Iterable[JournalHead],
    batch_members: Mapping[str, Iterable[str]],
    *,
    limit: int = DEFAULT_CHANGE_LIMIT,
    gap: timedelta = BATCH_GAP,
    source_of: Callable[[JournalHead], str] | None = None,
    stopped: Mapping[str, str] | None = None,
) -> tuple[RecentChange, ...]:
    """Fold journal heads into Home's rows, newest first (see the module).

    ``source_of`` (0.8.9, Activity) names where each head's write came from; heads of different
    sources never fold into one row, and each row carries its source. ``stopped`` (0.8.67) names
    the stopped batch of each write it kept: that batch has no row of its own here, so its writes
    (and their Undos) keep theirs, but never fold with writes from outside the batch.
    """

    member_ids = {member for members in batch_members.values() for member in members}
    entries = [entry for head in heads if (entry := _entry(head, member_ids)) is not None]
    if source_of is not None:
        by_operation = {head.operation_id: head for head in heads}
        for entry in entries:
            head = by_operation.get(entry.operation_id)
            if head is not None:
                entry.source = source_of(head)
    if stopped:
        for entry in entries:
            entry.batch = stopped.get(entry.operation_id) or stopped.get(entry.parent or "")
    entries.sort(key=lambda entry: (entry.at, entry.sequence), reverse=True)
    reversed_applies = {entry.parent for entry in entries if entry.is_undo and entry.parent}
    removal_batches: dict[tuple[str, bool, str], list[_Entry]] = {}
    for entry in entries:
        if entry.removal_batch is not None:
            removal_batches.setdefault(
                (entry.category, entry.is_undo, entry.removal_batch), []
            ).append(entry)
    rows: list[RecentChange] = []
    group: list[_Entry] = []

    def flush() -> None:
        if group:
            rows.append(_row(group, reversed_applies))
            group.clear()

    for entry in entries:
        if entry.removal_batch is not None:
            batch = removal_batches.pop((entry.category, entry.is_undo, entry.removal_batch), None)
            if batch is not None:
                flush()
                if len(rows) >= limit:
                    break
                rows.append(_row(batch, reversed_applies))
            continue
        if group and _joins(group[-1], entry, gap):
            group.append(entry)
            continue
        flush()
        if len(rows) >= limit:
            break
        group.append(entry)
    if len(rows) < limit:
        flush()
    return tuple(rows[:limit])


def _entry(head: JournalHead, batch_member_ids: set[str]) -> _Entry | None:
    kind = _KINDS.get(head.transaction_kind)
    if kind is None:
        return None
    category, is_undo = kind
    if head.journal == "file":
        # A batch's member writes (and their Undos) are the batch's row.
        if head.operation_id in batch_member_ids:
            return None
        if is_undo and head.parent_operation_id in batch_member_ids:
            return None
    path = head.target or head.source
    count = 1
    if category in {"batch", "filename", "folder_art"}:
        count = max(1, head.member_count or 1)
    moved = int(
        category == "tags"
        and head.source is not None
        and head.target is not None
        and _path_key(head.source) != _path_key(head.target)
    )
    return _Entry(
        category=category,
        is_undo=is_undo,
        journal=head.journal,
        sequence=head.sequence,
        operation_id=head.operation_id,
        parent=head.parent_operation_id,
        at=head.occurred_at,
        count=count,
        moved=moved,
        name=_file_name(path) if count == 1 and category != "filename" else None,
        path=path if count == 1 and category != "filename" else None,
        removal_batch=head.removal_batch or head.selection_id,
    )


def goes_on(change: RecentChange, older: RecentChange, gap: timedelta = BATCH_GAP) -> bool:
    """Whether ``older``, the next transaction of the journal, would be part of this row."""

    return (
        change.category == older.category != "batch"
        and change.is_undo == older.is_undo
        and change.source == older.source
        and change.batch == older.batch
        # The files of one removal belong together however long it took.
        and (
            (change.batch is not None and change.category in {"duplicate_removal", "folder_art"})
            or change.first_at - older.last_at <= gap
        )
    )


def _joins(newer: _Entry, older: _Entry, gap: timedelta) -> bool:
    return (
        newer.category == older.category
        and newer.is_undo == older.is_undo
        and newer.source == older.source
        and newer.batch == older.batch
        # A batch is already one change; each stays a row of its own.
        and newer.category != "batch"
        and newer.at - older.at <= gap
    )


def _row(group: list[_Entry], reversed_applies: set[str]) -> RecentChange:
    first = group[0]
    single = len(group) == 1
    count = sum(entry.count for entry in group)
    return RecentChange(
        category=first.category,
        is_undo=first.is_undo,
        journal=first.journal,
        operation_ids=tuple(entry.operation_id for entry in group),
        count=count,
        moved=sum(entry.moved for entry in group),
        last_at=first.at,
        first_at=group[-1].at,
        name=first.name if single else None,
        path=first.path if single else None,
        undone=(
            not first.is_undo
            and (
                single
                or first.category == "artwork"
                or (first.category == "filename" and first.removal_batch is not None)
                or (first.category == "tags" and first.source == "review")
            )
            and all(entry.operation_id in reversed_applies for entry in group)
        ),
        source=first.source,
        batch=first.removal_batch or first.batch,
    )


def _path_key(value: str) -> str:
    return value.replace("/", "\\").casefold()


def _file_name(value: str | None) -> str | None:
    if not value:
        return None
    name = PureWindowsPath(value).name
    return name or None


__all__ = [
    "BATCH_GAP",
    "MAX_CHANGE_LIMIT",
    "UNDO_OPERATIONS",
    "ChangeCategory",
    "HomeOverview",
    "RecentChange",
    "change_title",
    "goes_on",
    "latest_undo_targets",
    "plural",
    "read_home_overview",
    "read_recent_changes",
    "recent_changes",
    "undo_operation_for",
]
