"""Playlists to catch up (0.8.64): playlists that still name a moved song's old place.

With Check for new playlists other than Before each Apply (``playlist_index_check_mode``), an
Apply checks only the moving songs' own folders and uses the playlist index for the rest
(``application/playlist_index.py``). A playlist added or changed since the last whole check
outside those folders can therefore still name a song's old place after the Apply. The next
whole check finds it:

* **The record of moves.** Every rename or move a write makes is already in the library's
  History of moved files (``inventory_path_history``: the path a track left, its record and the
  time). That is the record: no new table in the library database. The index keeps how far it
  has looked (``catch_up_sequence``, in its own cache file) and the moves it looked up, until two
  checks that saw every folder have finished since (``application/playlist_index.py``).
* **The finding.** Every entry a save of the index adds to a playlist is compared with those
  moves; a playlist that names an old place is kept in the index's ``catch_up`` list
  (:func:`moved_files_since` supplies the moves). A playlist a later Apply carried names the new
  place and leaves the list.
* **Preview and Apply.** :func:`preview_catch_up` reads each listed playlist's current bytes and
  plans exactly the edit the Apply's carry would have made, to each song's current place (a song
  moved twice goes to where it is now); :func:`apply_catch_up` refuses a changed preview, keeps a
  verified backup of each playlist in the recovery folder, replaces it without overwriting
  (``application/playlist_file_transactions.py``) and records one History line. These edits
  come later than the Apply, so they always need the preview and a click (the automatic carry
  is the owner's standing choice only at the move itself).
* :func:`leave_catch_up` takes playlists off the list without changing them; the old places
  they name never list them again for those moves (the index keeps them as left on purpose; a
  later move of the same song lists the playlist again).
* **Each playlist is planned for its own old places** (review fix): Preview All plans every
  listed playlist with only the old places the index listed it for, so a line another playlist
  is listed for, but this one was left naming, is never changed. The whole preview shares one
  read limit and one limit on playlists changed, as an Apply's carry does.
* **One at a time** (review fix): a catch-up and its Undo hold the library's writer lease for
  their whole run (this process's own lease, a window's or a server's, or one taken for the run
  by a one-off command), so another process never changes the same playlists or receipt
  meanwhile and a catch-up still running never looks stopped to an Undo. The receipt is read
  again from disk before each change of it.
* **Stopped by a takeover** (T1014d): the run keeps the exact acquisition it was admitted under
  (the lease's holder and ``acquired_at``, as ``WriterPermit`` does) and reads the lease row
  again just before each retirement and publication (``playlist_file_transactions.fenced``) and
  each receipt or stage record write. After a takeover it touches nothing more (nothing is put
  back either) and leaves the receipt in a state the next holder settles. A rename can't join
  that check: the moment between the check and the rename is a known limitation.
* **The receipt.** Apply writes a receipt beside the verified copies (``receipt.json`` in
  ``<recovery folder>/playlist-catch-up/<operation>``: each playlist's exact edit, its copy, the
  old places it named and the exact objects of its replacement: the original, the staged new
  bytes and the staged earlier bytes, each by file, size, time and contents). History has the
  catch-up's start before any playlist changes. The receipt names each playlist ("replacing",
  an open state) before it is replaced, then again once it is: confirmed (no state),
  "unconfirmed" (its new file can't be proven to be the staged one after the rename, on a share
  that gives a renamed file another ID: caught up without its Undo, and History says so and
  where its earlier copy is) or "rolled_back" (a failure, or a second write that failed, put it
  back as it was from its stage: closed, so it is never made again).
* **Stages** (T1014d): before any stage is made, its name (one of its own for each try) and the
  bytes it will hold are recorded beside the receipt (``stages.json``), and its exact file as
  soon as it is made. Leftovers at those random names may go only after the playlist holds
  the same recorded bytes. Other content stays and is named in the result. Each catch-up
  settles earlier tries' stages, except those an empty playlist still depends on.
* **Where the receipt is** is kept in the library database (the ``playlist-catch-up-receipts-v1``
  setting; past 1,000 the oldest finished ones go, never one that can still be undone or whose
  receipt can't be read just then; one whose receipt is gone, while the folder holding its
  folder can be listed, is finished; at most 2,000, past which go first those the recovery
  folder lookup still finds, then the oldest). Activity and Undo find a receipt the same way
  (:func:`locate_receipt`): where it was kept, then the recovery folder setting.
* **Undo** (:func:`undo_catch_up`: History's Undo, and ``library.playlists.catch_up.undo``)
  decides from the receipt and the exact objects, never from bytes alone (review fix). Each
  playlist is one of: still the catch-up's own published object with its replacement confirmed
  (put back: the very object approved is carried into the replacement and checked again just
  before it), still its original or the original put back from its stage (nothing to do), empty
  while an open step proves a retirement was in flight (the catch-up's, or an Undo's, with
  both stages of its swap still intact, T1014e: the earlier bytes are published there, never
  over a file), already put back by an Undo that stopped, unconfirmed or never confirmed by the
  receipt (left as it is: its Undo isn't available), put back after a failure (nothing to do),
  or anything else: a file someone saved meanwhile, even with the very bytes the catch-up
  planned, or a playlist removed after it was put back (refused, naming it, before any change;
  nothing is made again). Every copy must be intact. Each playlist's Undo is recorded
  ("restoring", with its try and exact staged objects) before its change and again once done
  ("restored"), so an Undo that stops continues from there on the next try. A failure handled
  part-way puts the playlists that try put back, and the one that failed, to their caught-up
  bytes again ("rolled_back"). The receipt is marked undone before the stages go. One History
  line records it, the catch-up's row shows it was undone, and the playlists put back are not
  listed again for the old places they name.
* **Activity** (:func:`catch_up_states`) offers Undo only for a confirmed change the receipt says
  would be put back (a catch-up stopped after recording one included, and an Undo that only
  needs its final step), shows a catch-up whose receipt is marked undone as undone, and offers
  no Undo when the receipt is gone; its title is made from the receipt, never read from
  History's wording, and a playlist the receipt still names "replacing" counts as changed only
  when its file is the staged one (otherwise: "couldn't be confirmed"). T1014e: one it left
  empty with both stages intact (a crash, a power loss or a takeover between retirement and
  publication) is named as missing, and Undo is offered for it (the accepted put-back); the
  title follows the receipt even while History has only the start, and the next catch-up's
  message names it too.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NoReturn
from uuid import uuid4

from sqlalchemy import func, select, text

from beatneat import platform_paths
from beatneat.application import kodi_playlist_recovery
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.playlist_file_updates import (
    PlaylistEdit,
    PlaylistProblem,
    plan_listed_playlists,
    playlist_documents_need_choice,
    playlist_library_root,
    problems_needing_choice,
    require_playlist_recovery_root,
    require_playlist_roots,
)
from beatneat.db.inventory_path_history import inventory_path_history, resolve_inventory_path
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot

if TYPE_CHECKING:
    from uuid import UUID

    from beatneat.application.playlist_file_transactions import PlaylistSwap
    from beatneat.application.playlist_index import CatchUpRecord, PlaylistIndex
    from beatneat.application.plex_nfo_planning import NfoFileSnapshot
    from beatneat.db.engine import SessionFactory
    from beatneat.db.writer_lease import WriterLease

_LOGGER = logging.getLogger(__name__)

# What a History row of a moved file is (``db/inventory_path_history.PathHistoryReason``): an
# Apply's move, a filename rename, a record that took over a moved file's row.
_MOVE_REASONS: Final = ("apply", "filename_rename", "superseded_row", "folder_moved")
CATCH_UP_TITLE: Final = "Playlists to catch up"
# 0.8.64: History's scope of a catch-up's Undo, and the receipt beside the verified copies.
CATCH_UP_UNDO_TITLE: Final = "Playlists to catch up · Undo"
RECEIPT_NAME: Final = "receipt.json"
_RECEIPT_FORMAT: Final = 1
# 0.8.64 (review fix): where each catch-up's receipt is (app setting, the newest kept), and how
# far back a new index (or one whose cache file was lost) looks up History's moves again: two
# weekly full listings, as long as a move waits for its playlists (``playlist_index``).
RECEIPTS_SETTING: Final = "playlist-catch-up-receipts-v1"
_MAX_RECEIPTS: Final = 1000
# 0.8.64 (review fix, T1014e): never more than this many, even of those not known finished.
_HARD_MAX_RECEIPTS: Final = 2000
# 0.8.64 (review fix): beside the receipt, the stages each try is about to make.
_STAGES_NAME: Final = "stages.json"
RECOVER_DAYS: Final = 14
# One catch-up or Undo at a time in this process.
_TRANSACTION_LOCK: Final = threading.Lock()
# 0.8.64 (review fix, T1014e): the catch-up running in this process (under the lock above):
# a playlist it is replacing right now is not one it left missing.
_RUNNING: Final[set[str]] = set()
_FILE_ERRORS: Final = (CompanionFileError, MetadataMutationError, OSError, ValueError)


def moved_files_since(
    session_factory: SessionFactory, sequence: int | None, *, limit: int = 50_000
) -> tuple[int | None, dict[str, str]]:
    """History's moves after row ``sequence``: (the row looked up to, {old place: current place}).

    With no ``sequence`` (a new index, or one whose cache file was lost) the moves of the last
    :data:`RECOVER_DAYS` days are looked up again (review fix: a lost cache never drops the moves
    that still wait for their playlists; row 0 while History holds none). A place another library
    file holds now, and a song whose record is gone, are left out. Past ``limit`` moves the rest
    are read from the row looked up to."""

    with session_factory() as session:
        found = session.execute(text("SELECT MAX(sequence) FROM inventory_path_history")).scalar()
        latest = 0 if found is None else int(found)
        if sequence is None:
            cutoff = datetime.now(UTC) - timedelta(days=RECOVER_DAYS)
            first = session.execute(
                select(func.min(inventory_path_history.c.sequence)).where(
                    inventory_path_history.c.recorded_at >= cutoff
                )
            ).scalar()
            if first is None:
                return latest, {}
            sequence = int(first) - 1
        if latest <= sequence:
            return sequence, {}
        rows = session.execute(
            text(
                "SELECT h.sequence, h.path, r.path FROM inventory_path_history AS h "
                "JOIN inventory_records AS r ON r.id = h.inventory_record_id "
                "WHERE h.sequence > :since AND h.sequence <= :latest "
                "AND h.reason IN ('apply', 'filename_rename', 'superseded_row', 'folder_moved') "
                "AND r.status != 'unavailable' AND r.normalized_path != h.normalized_path "
                "AND NOT EXISTS (SELECT 1 FROM inventory_records AS o "
                "WHERE o.normalized_path = h.normalized_path AND o.status != 'unavailable') "
                "ORDER BY h.sequence LIMIT :limit"
            ),
            {"since": int(sequence), "latest": latest, "limit": int(limit)},
        ).all()
    reached = int(rows[-1][0]) if len(rows) >= limit else latest
    return reached, {str(old): str(current) for _row, old, current in rows}


@dataclass(frozen=True, slots=True)
class CatchUpPlan:
    """The exact edits of the listed playlists, to each song's current place."""

    keys: tuple[str, ...]
    edits: tuple[PlaylistEdit, ...]
    changes: Mapping[Path, Path]
    problems: tuple[PlaylistProblem, ...]
    # Listed playlists with nothing left to change (already carried, the song gone or back).
    settled: tuple[str, ...] = ()
    confirmation_id: str | None = None
    # 0.8.64 (review fix): each edit's own changes ((old place, current place), by edit): only
    # the old places its playlist is listed for.
    edit_changes: tuple[tuple[tuple[str, str], ...], ...] = ()
    # 0.9.9 (Kodi playlists): the playlists of the folder that were not checked to the end, and
    # how many problems the list has no room for.
    unread: tuple[str, ...] = ()
    unlisted_problems: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "playlists": [
                {
                    "path": str(edit.path),
                    "entries": [
                        {"line": entry.line, "before": entry.before, "after": entry.after}
                        for entry in edit.entries
                    ],
                }
                for edit in self.edits
            ],
            "playlist_problems": [problem.display_document() for problem in self.problems],
            "nothing_to_change": len(self.settled),
            "confirmation_id": self.confirmation_id,
            # A playlist that could not be read stays on the list; the others are carried
            # (one playlist's problem never holds the rest).
            "executable": bool(self.edits),
            "problems_stay_listed": playlist_documents_need_choice(
                problem.display_document() for problem in self.problems
            ),
        }


@dataclass(frozen=True, slots=True)
class CatchUpResult:
    """What Apply did: the playlists changed, their backups and the History line."""

    operation_id: str
    changed: tuple[Path, ...]
    backups: tuple[Path, ...]
    left: tuple[str, ...] = field(default_factory=tuple)
    message: str = ""

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "changed": [str(path) for path in self.changed],
            "backups": [str(path) for path in self.backups],
            "message": self.message,
        }


def _index(session_factory: SessionFactory) -> PlaylistIndex:
    from beatneat.application.playlist_index import playlist_index_for

    return playlist_index_for(session_factory)


def list_catch_up(session_factory: SessionFactory) -> list[dict[str, Any]]:
    """The playlists to catch up: each one's path, the old places it names and when it was
    found."""

    return [
        {
            "path": record.path,
            "old_places": list(record.old_paths),
            "found_at": datetime.fromtimestamp(record.found_ns / 1e9, UTC).isoformat(),
        }
        for _key, record in _index(session_factory).catch_up()
    ]


def _selected(
    items: Sequence[tuple[str, CatchUpRecord]], paths: Iterable[str] | None
) -> list[tuple[str, CatchUpRecord]]:
    if paths is None:
        return list(items)
    wanted = {os.path.normcase(os.path.normpath(path)) for path in paths}
    return [
        (key, record)
        for key, record in items
        if os.path.normcase(os.path.normpath(record.path)) in wanted
    ]


def preview_catch_up(
    session_factory: SessionFactory, paths: Iterable[str] | None = None
) -> CatchUpPlan:
    """Plan the edits of the listed playlists (``paths``: some of them) from their current bytes."""

    items = _selected(_index(session_factory).catch_up(), paths)
    if not items:
        return CatchUpPlan((), (), {}, ())
    with session_factory() as session:
        roots = [
            ScanRoot(root.path.absolute(), root.recursive)
            for root in RootRepository(session).list_roots()
            if root.available
        ]
        current: dict[str, Path] = {}
        for _key, record in items:
            for old in record.old_paths:
                if old in current:
                    continue
                resolved = resolve_inventory_path(session, Path(old))
                if (
                    resolved is not None
                    and resolved.followed
                    and resolved.path != Path(old)
                    and resolved.path.exists()
                ):
                    current[old] = resolved.path
    # 0.8.64 (review fix): each playlist is planned for the old places it is listed for only
    # (playlists with the same ones together), so a place another playlist is listed for never
    # changes a line this one was left naming on purpose. The whole preview shares one read
    # limit and one limit on playlists changed, as one Apply's carry does.
    from beatneat.application import playlist_file_updates as limits

    groups: dict[tuple[tuple[str, str], ...], list[tuple[Path, Path]]] = {}
    problems: list[PlaylistProblem] = []
    reading = 0
    order: dict[str, int] = {}
    for _key, record in items:
        playlist = Path(record.path)
        root = playlist_library_root(playlist, roots)
        if root is None:
            problems.append(
                PlaylistProblem(
                    playlist, "The playlist is no longer in a saved library folder.", "playlist"
                )
            )
            continue
        own = tuple(sorted((old, str(current[old])) for old in record.old_paths if old in current))
        if own:
            try:
                size = min(os.stat(playlist).st_size, limits.MAX_PLAYLIST_BYTES)
            except OSError:
                size = 0  # the plan says why it can't be read
            if reading + size > limits._MAX_TOTAL_BYTES:
                problems.append(
                    PlaylistProblem(playlist, "The total playlist read limit was reached.")
                )
                continue
            reading += size
        order[os.path.normcase(os.path.normpath(playlist))] = len(order)
        groups.setdefault(own, []).append((root, playlist))
    planned: list[tuple[PlaylistEdit, tuple[tuple[str, str], ...]]] = []
    # 0.8.64 (review fix): the bytes each group's plan actually reads, a failed read's too, are
    # charged to the same limit (a playlist that grew since its size was read included).
    with limits.shared_read_limit(limits._MAX_TOTAL_BYTES):
        for own, listed in groups.items():
            if not own:
                continue  # nothing left to change: settled
            review = plan_listed_playlists(listed, {Path(old): Path(new) for old, new in own})
            problems.extend(review.problems)
            planned.extend((edit, own) for edit in review.edits)
    planned.sort(key=lambda pair: order.get(os.path.normcase(os.path.normpath(pair[0].path)), 0))
    for edit, _own in planned[limits.MAX_PLAYLIST_EDITS :]:
        problems.append(
            PlaylistProblem(edit.path, "The limit on playlist file changes was reached.")
        )
    planned = planned[: limits.MAX_PLAYLIST_EDITS]
    planned.sort(key=lambda pair: os.path.normcase(os.path.normpath(pair[0].path)))
    edited = {os.path.normcase(str(edit.path)) for edit, _own in planned}
    asked = {os.path.normcase(str(problem.path)) for problem in problems if problem.path}
    settled = tuple(
        key for key, record in items if os.path.normcase(record.path) not in edited | asked
    )
    plan = CatchUpPlan(
        keys=tuple(key for key, _record in items),
        edits=tuple(edit for edit, _own in planned),
        changes={Path(old): Path(new) for own in groups for old, new in own},
        problems=tuple(problems),
        settled=settled,
        edit_changes=tuple(own for _edit, own in planned),
    )
    return _bound(plan)


def _bound(plan: CatchUpPlan) -> CatchUpPlan:
    if not plan.edits:
        return plan
    payload = {
        "operation": "playlists.catch_up",
        "edits": [edit.document() for edit in plan.edits],
        "changes": sorted((str(old), str(new)) for old, new in plan.changes.items()),
        "edit_changes": [list(own) for own in plan.edit_changes],
        "leave": [problem.document() for problem in problems_needing_choice(plan.problems)],
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return replace(plan, confirmation_id=digest)


def apply_catch_up(
    session_factory: SessionFactory,
    settings: Any,
    confirmation_id: str,
    paths: Iterable[str] | None = None,
) -> CatchUpResult:
    """Carry the previewed edits: refused when anything changed since the preview.

    Each playlist gets a verified backup in the recovery folder, then its new bytes replace it
    without overwriting; a playlist that changed meanwhile stops the run there (the ones before
    it stay changed, with their backups). One History line names them. The playlists carried,
    and the listed ones with nothing left to change, leave the list. The whole run holds the
    library's writer lease (:func:`_holding_writer`)."""

    selected = None if paths is None else tuple(paths)
    return apply_confirmed_playlist_plan(
        session_factory,
        confirmation_id,
        lambda: (settings, preview_catch_up(session_factory, selected)),
        update_index=True,
    )


def apply_confirmed_playlist_plan(
    session_factory: SessionFactory,
    confirmation_id: str,
    prepare: Callable[[], tuple[Any, CatchUpPlan]],
    *,
    update_index: bool = False,
) -> CatchUpResult:
    """Rebuild a trusted application plan under the writer, then use one receipt and Undo."""
    what = "catch-up" if update_index else "playlist repair"
    with _TRANSACTION_LOCK, _holding_writer(session_factory, what) as still_writing:
        try:
            settings, plan = prepare()
            return _apply_catch_up(
                session_factory,
                settings,
                confirmation_id,
                plan,
                still_writing,
                update_index=update_index,
            )
        finally:
            _RUNNING.clear()


def _apply_catch_up(
    session_factory: SessionFactory,
    settings: Any,
    confirmation_id: str,
    plan: CatchUpPlan,
    still_writing: Callable[[], bool],
    *,
    update_index: bool,
) -> CatchUpResult:
    from beatneat.application.pending_file_recovery import guard_file_paths
    from beatneat.application.playlist_file_transactions import (
        PlaylistPublicationUnconfirmed,
        discard_prepared_playlist_swaps,
        playlist_backup,
        playlist_stage,
        prepare_playlist_swap,
        publish_playlist_swap,
        require_playlist_publication,
    )
    from beatneat.application.playlist_file_updates import playlist_replacement_data
    from beatneat.application.plex_nfo_transactions import _discard_exact_stage

    if not plan.edits or plan.confirmation_id != confirmation_id:
        action = "The playlists to catch up" if update_index else "The playlists to repair"
        raise ValueError(f"{action} changed since the preview; preview them again.")
    backup_directory = getattr(settings, "backup_directory", None)
    if not backup_directory:
        raise ValueError("Choose a recovery folder in Settings before changing playlists.")
    operation_id = uuid4().hex
    _RUNNING.add(operation_id)
    recovery = Path(backup_directory).absolute() / "playlist-catch-up" / operation_id
    require_playlist_recovery_root(plan.edits, Path(backup_directory).absolute())
    guard_file_paths(session_factory, (edit.path for edit in plan.edits))
    if update_index:
        kodi_playlist_recovery.guard_playlist_paths(
            session_factory, (edit.path for edit in plan.edits)
        )
    require_playlist_roots(plan.edits, session_factory, require_resolved_removals=not update_index)
    old_places = {}
    if update_index:
        old_places = {
            os.path.normcase(record.path): list(record.old_paths)
            for key, record in _index(session_factory).catch_up()
            if key in plan.keys
        }
    # A prior stage can match the playlist now. A next stage may need to wait for publication.
    try:
        finish_stages, earlier_missing = _settle_leftover_stages(session_factory, plan.edits)
    except _WriterLost:
        raise CatchUpWriterBusy(
            "Another BeatNeat window or the background server took over writing to this "
            "library, so the catch-up didn't start. No playlist was changed."
        ) from None
    # 0.8.64 (review fix): where the receipt will be, and History's start, before any playlist
    # changes: an interrupted catch-up is still in Activity, with the state its receipt says.
    _remember_receipt(session_factory, operation_id, recovery / RECEIPT_NAME)
    _record_history(session_factory, operation_id, "", started=True)
    changed: list[Path] = []
    backups: list[Path] = []
    unconfirmed: list[str] = []
    unrecorded: list[str] = []
    failure = ""
    lost = False
    noting = _noting_stages(recovery, operation_id)
    for index, (edit, own) in enumerate(zip(plan.edits, plan.edit_changes, strict=True)):
        name = edit.path.name
        backup = playlist_backup(recovery, edit)
        try:
            if not still_writing():
                raise _WriterLost
            data = playlist_replacement_data(edit, {Path(old): Path(new) for old, new in own})
            # 0.8.64 (review fix): the stages it is about to make, recorded before it makes
            # them; each one's exact file is recorded as soon as it is made.
            _intend_stages(
                recovery,
                operation_id,
                operation_id,
                (
                    (
                        playlist_stage(edit, operation_id, "next"),
                        edit.updated_size,
                        edit.updated_sha256,
                    ),
                    (
                        playlist_stage(edit, operation_id, "prior"),
                        edit.original.identity.size_bytes,
                        edit.original.identity.sha256_hex,
                    ),
                ),
            )
            swap = prepare_playlist_swap(
                edit, operation_id, data=data, backup=backup, on_staged=noting
            )
        except _WriterLost:
            failure, lost = _taken_over(f"{name} was not changed"), True
            break
        except _FILE_ERRORS as exc:
            failure = f"{name} was not changed: {exc}"
            break
        item: dict[str, Any] = {
            "edit": edit.document(),
            "backup": str(backup),
            "old_places": old_places.get(os.path.normcase(str(edit.path)), []),
            # 0.8.64 (review fix): the exact objects of the replacement (the original, the staged
            # new bytes, the staged earlier bytes), so Undo knows the catch-up's own object.
            "swap": swap.document(),
        }
        # 0.8.64 (review fix): the receipt names the playlist before it is replaced
        # ("replacing", an open state that never offers Undo) and again once it is (confirmed,
        # "unconfirmed", or "rolled_back" when a failure put it back as it was). The record is
        # read again from disk before each change of it.
        try:
            opening = {**item, "state": "replacing"}
            _update_receipt(recovery, operation_id, _appending(index, opening))
            if edit.kodi is not None:
                kodi_playlist_recovery.remember(
                    session_factory, operation_id, recovery / RECEIPT_NAME, edit.path, opening
                )
        except _WriterLost:
            # Its stages stay, recorded: the next catch-up settles them.
            failure, lost = _taken_over(f"{name} was not changed"), True
            break
        except OSError as exc:
            with contextlib.suppress(_WriterLost):
                _check_writer()
                discard_prepared_playlist_swaps((swap,), operation_id)
            failure = (
                f"the Undo record could not be saved beside the copies, so {name} "
                f"was not changed: {exc}"
            )
            break
        published: NfoFileSnapshot | None = None
        try:
            publish_playlist_swap(swap, operation_id)
            require_playlist_publication(swap)
        except _WriterLost:
            failure, lost = _stopped_part_way(edit.path, backup, "was not changed"), True
            break
        except PlaylistPublicationUnconfirmed as exc:
            # 0.8.64 (review fix): the new bytes are in place, but the file can't be proven to
            # be the staged one: caught up, and its Undo isn't available (never chosen by bytes).
            published = exc.published
        except _FILE_ERRORS as exc:
            try:
                put_back = _put_back(session_factory, recovery, operation_id, index, item, swap)
            except _WriterLost:
                failure, lost = _stopped_part_way(edit.path, backup, "was not changed"), True
                break
            failure = (
                f"{name} was not changed: {exc}"
                if put_back or _present(edit.path)
                else f"{name} was moved aside and couldn't be put back ({exc}); its earlier copy "
                f"is {backup}"
            )
            break
        done = (
            item
            if published is None
            else {**item, "state": "unconfirmed", "published": published.document()}
        )
        try:
            _update_receipt(recovery, operation_id, _settling(index, done))
            if edit.kodi is not None:
                kodi_playlist_recovery.forget(session_factory, operation_id)
        except _WriterLost:
            changed.append(edit.path)
            backups.append(backup)
            (unconfirmed if published is not None else unrecorded).append(name)
            failure = _taken_over(f"the Undo record was not updated after {name} was changed")
            lost = True
            break
        except OSError as exc:
            if published is not None:
                changed.append(edit.path)
                backups.append(backup)
                unconfirmed.append(name)
                failure = (
                    f"the Undo record could not be updated beside the copies after {name} was "
                    f"changed: {exc}"
                )
                break
            # The record can't say it was replaced: it is put back from its stage, kept until
            # then. If even that fails, it stays changed and its Undo isn't available.
            try:
                put_back = _put_back(session_factory, recovery, operation_id, index, item, swap)
            except _WriterLost:
                put_back, lost = _now_original(swap), True
            if not put_back:
                changed.append(edit.path)
                backups.append(backup)
                unrecorded.append(name)
            failure = (
                f"the Undo record could not be updated beside the copies, so {name} was put "
                f"back as it was: {exc}"
                if put_back
                else f"the Undo record could not be updated beside the copies after {name} "
                f"was changed: {exc}"
            )
            break
        # The earlier bytes' stage goes (an altered one is no longer owned: it stays for review).
        with contextlib.suppress(_WriterLost, *_FILE_ERRORS):
            _check_writer()
            _discard_exact_stage(swap.rollback, operation_id)
        changed.append(edit.path)
        backups.append(backup)
        if published is not None:
            unconfirmed.append(name)
    left_stages: list[Path] = []
    if not lost:
        try:
            for finish in finish_stages:
                left_stages.extend(finish())
        except _WriterLost:
            lost = True
    message = catch_up_message(
        len(changed),
        recovery if changed else None,
        failure,
        unconfirmed=unconfirmed,
        unrecorded=unrecorded,
        kodi=not update_index,
    )
    message += _earlier_missing_words(earlier_missing) + _left_stage_words(left_stages)
    if not _finish_history(
        lambda: _record_history(session_factory, operation_id, message, failed=bool(failure)),
        lost,
    ):
        lost = True  # T1014f: History's line was refused by the writer lease
    if update_index and not lost:
        # After a takeover the list is left to the program writing now (its next check).
        done_keys = {os.path.normcase(str(path)) for path in changed}
        gone = [
            key
            for key, record in _index(session_factory).catch_up()
            if key in plan.settled or os.path.normcase(record.path) in done_keys
        ]
        _index(session_factory).forget_catch_up(gone)
    result = CatchUpResult(operation_id, tuple(changed), tuple(backups), message=message)
    if failure:
        raise CatchUpStopped(result)
    return result


def _put_back(
    session_factory: SessionFactory,
    recovery: Path,
    operation_id: str,
    index: int,
    item: dict[str, Any],
    swap: PlaylistSwap,
) -> bool:
    """0.8.64 (review fix): a playlist whose replacement failed after its retirement, or whose
    receipt couldn't record the change, is put back as it was from its stage. The receipt then
    records it closed ("rolled_back"), so an Undo never makes it again after someone removes it,
    and its stages go (an Undo needs them only while the playlist is empty). False: it couldn't
    be put back. Raises :class:`_WriterLost` (nothing more is touched)."""

    from beatneat.application.playlist_file_transactions import (
        align_playlist_swap,
        discard_prepared_playlist_swaps,
    )

    try:
        align_playlist_swap(swap, operation_id, commit=False)
    except _FILE_ERRORS:
        return False
    with contextlib.suppress(OSError):
        _update_receipt(recovery, operation_id, _settling(index, {**item, "state": "rolled_back"}))
    _check_writer()
    discard_prepared_playlist_swaps((swap,), operation_id)
    if swap.edit.kodi is not None:
        kodi_playlist_recovery.forget(session_factory, operation_id)
    return True


def _now_original(swap: PlaylistSwap) -> bool:
    """Whether the playlist is its original object again (or the original put back)."""

    from beatneat.application.playlist_file_transactions import current_playlist, playlist_at

    try:
        current = current_playlist(swap.edit.path)
    except _FILE_ERRORS:
        return False
    return current in (swap.before, playlist_at(swap.rollback, swap.edit.path))


def _present(path: Path) -> bool:
    """Whether a playlist's pathname holds a file (true when that can't be read)."""

    from beatneat.application.companion_files import path_present

    try:
        return path_present(path)
    except OSError:
        return True


def _stopped_part_way(path: Path, backup: Path, untouched: str) -> str:
    """Why a run stopped after a takeover inside a replacement: the playlist untouched, or
    moved aside and not replaced (its earlier copy named)."""

    if not _present(path):
        return _taken_over(
            f"{path.name} was moved aside and not replaced; its earlier copy is {backup}"
        )
    return _taken_over(f"{path.name} {untouched}")


def _finish_history(record: Callable[[], None], lost: bool) -> bool:
    """History's end of a run. The run's work is done: a refusal by the writer lease is logged,
    never reported as the run's error (T1014e), and after a takeover (``lost``) any failure
    of it is logged. False when it wasn't recorded (T1014f: a refusal by the writer lease means
    another program writes now, so the run leaves the index to it)."""

    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    try:
        record()
    except WriterLeaseUnavailableError as exc:
        _LOGGER.info("The end of a playlist catch-up could not be recorded: %s", exc)
        return False
    except Exception as exc:
        if not lost:
            raise
        _LOGGER.info("The end of a playlist catch-up could not be recorded: %s", exc)
        return False
    return True


class CatchUpStopped(Exception):
    """A playlist changed or could not be replaced: the run stopped there (``result``)."""

    def __init__(self, result: CatchUpResult) -> None:
        super().__init__(result.message)
        self.result = result


class CatchUpWriterBusy(ValueError):
    """0.8.64 (review fix): another BeatNeat program holds the library's writer lease, so the
    catch-up or its Undo did not start (nothing was changed)."""


class _WriterLost(Exception):
    """0.8.64 (review fix): another program took over writing to the library: the run stops
    before touching anything more (never a file error: nothing is put back after it)."""


# The writer acquisition a run was admitted under, as the lease row names it (the holder and the
# time that claim began): ``WriterPermit``'s check, which can replace this one.
_LEASE_ROW: Final = "SELECT holder, acquired_at FROM writer_leases WHERE id = 1"


@dataclass(frozen=True, slots=True)
class _Admission:
    """0.8.64 (review fix): the exact writer acquisition a catch-up or its Undo was admitted
    under. :meth:`holds` reads the lease row again: still this lease's live acquisition (by its
    own clock) and still the same holder and ``acquired_at``. A read that fails holds nothing."""

    session_factory: SessionFactory
    lease: WriterLease
    identity: UUID
    holder: str
    acquired_at: str

    def holds(self) -> bool:
        from sqlalchemy.exc import SQLAlchemyError

        if self.lease.acquisition_identity() != self.identity:
            return False
        try:
            with self.session_factory() as session:
                row = session.execute(text(_LEASE_ROW)).first()
        except SQLAlchemyError:
            return False
        return row is not None and (str(row[0]), str(row[1])) == (self.holder, self.acquired_at)

    def check(self) -> None:
        """Raise :class:`_WriterLost` when the run no longer holds its acquisition."""

        if not self.holds():
            raise _WriterLost


def _admitted(session_factory: SessionFactory, lease: WriterLease) -> _Admission | None:
    from sqlalchemy.exc import SQLAlchemyError

    identity = lease.acquisition_identity()
    if identity is None:
        return None
    try:
        with session_factory() as session:
            row = session.execute(text(_LEASE_ROW)).first()
    except SQLAlchemyError:
        return None
    if row is None or str(row[0]) != lease.holder:
        return None
    admission = _Admission(session_factory, lease, identity, lease.holder, str(row[1]))
    return admission if admission.holds() else None


@contextlib.contextmanager
def _holding_writer(session_factory: SessionFactory, what: str) -> Iterator[Callable[[], bool]]:
    """0.8.64 (review fix): a catch-up or its Undo holds the library's writer lease for its whole
    run, so no other process (a window, the automation server, a one-off command) changes the
    same playlists or receipt meanwhile, and a live catch-up never looks stopped to an Undo.

    This process's own lease (a window's or a server's) when it has one; otherwise one taken for
    the run and given back after it. Refused when another process holds it. The acquisition it
    was admitted under (:class:`_Admission`) is read again from the lease row just before each
    retirement and publication of a playlist or stage, and each receipt or stage record write
    (``playlist_file_transactions.fenced``): after a takeover the run stops before the file.
    Yields the same check, for the start of each playlist."""

    from beatneat.application.playlist_file_transactions import fenced
    from beatneat.db.writer_lease import WriterLease, started_lease, writing_has_ended

    engine = session_factory.kw.get("bind")
    if engine is None:
        raise ValueError("The library database is not open.")
    if writing_has_ended(engine):
        # 0.9.11: this program closes: its missing lease is no reason to take one of its own.
        raise CatchUpWriterBusy(f"BeatNeat is closing, so the {what} didn't start.")
    lease = started_lease(engine)
    temporary: WriterLease | None = None
    if lease is None:
        temporary = WriterLease(engine, kind="playlist catch-up", acquire_in_background=False)
        held = temporary.start()
        lease = temporary
    else:
        held = lease.held or lease.acquire()
    admission = _admitted(session_factory, lease) if held else None
    if admission is None:
        if temporary is not None:
            temporary.stop(for_good=False)
        raise CatchUpWriterBusy(
            "Another BeatNeat window or the background server is writing to this library, so "
            f"the {what} didn't start. Nothing was changed; try again when it has finished."
        )
    try:
        with fenced(admission.check):
            yield admission.holds
    finally:
        if temporary is not None:
            temporary.stop(for_good=False)


def _check_writer() -> None:
    """The run's writer check (:func:`_holding_writer`), just before a receipt or stage record
    write or a stage's removal. It refuses when no check is set (T1014e: outside a run, or on a
    thread the run's context didn't reach): never a write without it."""

    from beatneat.application.playlist_file_transactions import current_fence

    check = current_fence()
    if check is None:
        raise _WriterLost
    check()


def _taken_over(what: str) -> str:
    return f"another program took over writing to the library, so {what}"


class _ReceiptChanged(OSError):
    """The receipt on disk is not the one this run wrote last (or can't be read)."""


def _update_receipt(
    recovery: Path,
    operation_id: str,
    change: Callable[[list[Any]], None],
    *,
    undone_at: str | None = None,
) -> None:
    """0.8.64 (review fix): read the receipt again from disk (under the writer lease), change it
    and replace it whole: never an in-memory copy written over a newer one."""

    try:
        document = json.loads((recovery / RECEIPT_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        document = None
    except ValueError as exc:
        raise _ReceiptChanged("The Undo record could not be read.") from exc
    if document is not None and (
        not isinstance(document, dict)
        or document.get("format") != _RECEIPT_FORMAT
        or document.get("operation_id") != operation_id
        or not isinstance(document.get("playlists"), list)
    ):
        raise _ReceiptChanged("The Undo record could not be read.")
    if document is not None and document.get("undone_at"):
        raise _ReceiptChanged("The catch-up was undone meanwhile.")
    playlists: list[Any] = [] if document is None else list(document["playlists"])
    change(playlists)
    _check_writer()
    if undone_at is None:
        _write_receipt(recovery, operation_id, playlists)
    else:
        _write_receipt(recovery, operation_id, playlists, undone_at=undone_at)


def _appending(index: int, member: dict[str, Any]) -> Callable[[list[Any]], None]:
    def change(playlists: list[Any]) -> None:
        if len(playlists) != index:
            raise _ReceiptChanged("The Undo record changed while the catch-up ran.")
        playlists.append(member)

    return change


def _settling(index: int, member: dict[str, Any]) -> Callable[[list[Any]], None]:
    def change(playlists: list[Any]) -> None:
        if (
            len(playlists) != index + 1
            or not isinstance(playlists[index], dict)
            or playlists[index].get("edit") != member["edit"]
        ):
            raise _ReceiptChanged("The Undo record changed while the catch-up ran.")
        playlists[index] = member

    return change


def _intend_stages(
    recovery: Path,
    operation_id: str,
    owner: str,
    stages: Iterable[tuple[Path, int, str]],
) -> None:
    """0.8.64 (review fix): the stages a try is about to make (names of its own, and the bytes
    each will hold), recorded beside the receipt before it makes them. Each one's exact file is
    added as soon as it is made (:func:`_noting_stages`): the only authority to remove it later
    (:func:`_settle_stages`)."""

    entries = _stage_entries(recovery, strict=True)
    entries.extend(
        {"path": str(path), "size_bytes": size, "sha256_hex": sha, "owner": owner}
        for path, size, sha in stages
    )
    _write_stages(recovery, operation_id, entries)


def _stage_entries(recovery: Path, *, strict: bool = False) -> list[dict[str, Any]]:
    """The stage records beside a receipt ([] when there are none). Records that can't be read
    are [] too, or, for a write of them (``strict``), refused: never written over."""

    try:
        document = json.loads((recovery / _STAGES_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        if strict:
            raise _ReceiptChanged("The record of staged copies could not be read.") from exc
        return []
    entries = (
        document.get("stages")
        if isinstance(document, dict)
        and document.get("format") == 1
        and document.get("operation_id") == recovery.name
        else None
    )
    if strict and not isinstance(entries, list):
        raise _ReceiptChanged("The record of staged copies could not be read.")
    return [
        entry for entry in (entries if isinstance(entries, list) else ()) if isinstance(entry, dict)
    ]


def _owned_stage(entry: Mapping[str, Any]) -> bool:
    return (
        isinstance(entry.get("path"), str)
        and isinstance(entry.get("size_bytes"), int)
        and isinstance(entry.get("sha256_hex"), str)
        and isinstance(entry.get("owner"), str)
        and re.fullmatch(r"[0-9a-f]{32}", entry["owner"]) is not None
    )


def _write_stages(recovery: Path, operation_id: str, entries: Sequence[Mapping[str, Any]]) -> None:
    """The stage records, replaced whole (never a half-written file), under the run's writer."""

    _check_writer()
    recovery.mkdir(parents=True, exist_ok=True)
    target = recovery / _STAGES_NAME
    staged = recovery / f"{_STAGES_NAME}.{uuid4().hex}.part"
    with staged.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(
            {"format": 1, "operation_id": operation_id, "stages": list(entries)},
            handle,
            indent=1,
            sort_keys=True,
        )
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(staged, target)


def _noting_stages(recovery: Path, operation_id: str) -> Callable[[NfoFileSnapshot], None]:
    """0.8.64 (review fix): records a stage's exact file (its file ID, size, time and contents)
    beside its intent as soon as it is made; a stage it can't record is removed again."""

    def note(snapshot: NfoFileSnapshot) -> None:
        entries = _stage_entries(recovery, strict=True)
        for entry in entries:
            if (
                _owned_stage(entry)
                and entry.get("file") is None
                and Path(entry["path"]) == snapshot.identity.path
            ):
                entry["file"] = snapshot.document()
                break
        else:
            raise CompanionFileError("The stage was not recorded beside the copies.")
        _write_stages(recovery, operation_id, entries)

    return note


def _stage_playlist(
    entry: Mapping[str, Any], operation_id: str, edits: Sequence[PlaylistEdit]
) -> Path | None:
    """Bind both the intended and recorded copy to this edit's random stage name and bytes."""
    from beatneat.application.playlist_file_transactions import playlist_stage
    from beatneat.application.plex_nfo_planning import NfoFileSnapshot

    recorded = _recorded_stage(entry, NfoFileSnapshot)
    content = entry["size_bytes"], entry["sha256_hex"]
    if (
        recorded is None
        or str(recorded.identity.path) != entry["path"]
        or (recorded.identity.size_bytes, recorded.identity.sha256_hex) != content
    ):
        return None
    owner = entry["owner"]
    for edit in edits:
        original = edit.original.identity
        if content == (original.size_bytes, original.sha256_hex):
            marker = "prior" if owner == operation_id else "next"
        elif content == (edit.updated_size, edit.updated_sha256):
            marker = "next" if owner == operation_id else "prior"
        else:
            continue
        if str(playlist_stage(edit, owner, marker)) == entry["path"]:
            return edit.path
    return None


def _settle_stages(
    recovery: Path,
    operation_id: str,
    edits: Sequence[PlaylistEdit],
    *,
    needed: frozenset[str] = frozenset(),
    before: bool = False,
) -> list[Path]:
    """Check stale stages against the playlist before and after the confirmed change.

    An inode and timestamps can be recycled together. At the operation's own random name,
    remove only bytes already proven in the playlist. Retire the freshly verified object.
    This rule never chooses a playlist for replacement or Undo.
    """

    from beatneat.application.companion_files import path_present
    from beatneat.application.plex_nfo_planning import read_sidecar_file
    from beatneat.application.plex_nfo_transactions import _retire

    entries = _stage_entries(recovery)
    left: list[Path] = []
    marked = False
    for entry in entries:
        if not _owned_stage(entry) or entry.get("settled"):
            continue
        path = Path(entry["path"])
        if _key(path) in needed:
            continue
        try:
            playlist = _stage_playlist(entry, operation_id, edits)
            if playlist is None:
                if not before:
                    left.append(path)
                continue
            if not path_present(path):
                entry["settled"], marked = "gone", True
                continue
            size, digest = entry["size_bytes"], entry["sha256_hex"]
            current, _ = read_sidecar_file(path, maximum_bytes=size)
            if (current.identity.size_bytes, current.identity.sha256_hex) != (size, digest):
                if not before:
                    entry["settled"], marked = "left", True
                    left.append(path)
                continue
            final, _ = read_sidecar_file(playlist, maximum_bytes=size)
            if (final.identity.size_bytes, final.identity.sha256_hex) != (size, digest):
                if not before:
                    left.append(path)
                continue
            _check_writer()
            _retire(current, entry["owner"])
            entry["settled"], marked = "removed", True
        except _FILE_ERRORS:
            if not before:
                left.append(path)  # not marked: looked at again next time
    if marked:
        with contextlib.suppress(OSError):
            _write_stages(recovery, operation_id, entries)
    return left


def _recorded_stage(
    entry: Mapping[str, Any], snapshot: type[NfoFileSnapshot]
) -> NfoFileSnapshot | None:
    try:
        return None if entry.get("file") is None else snapshot.from_document(entry["file"])
    except (KeyError, TypeError, ValueError):
        return None


def _key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _open_vacancies(
    document: Mapping[str, Any], operation_id: str
) -> tuple[frozenset[str], tuple[str, ...], tuple[PlaylistEdit, ...]] | None:
    """A receipt's playlists that are empty while a replacement or an Undo of them is in flight
    (:func:`_in_flight`): the stages they still need (the evidence, and the bytes to put each
    back), and the names of those a catch-up left missing. A playlist whose place can't be read
    keeps its stages. None: the receipt can't be read."""

    needed: set[str] = set()
    missing: list[str] = []
    edits: list[PlaylistEdit] = []
    for item in document["playlists"]:
        try:
            member = _member(item, operation_id)
        except ValueError:
            return None
        edits.append(member.edit)
        if (
            not (member.replacing and member.undo_state is None)
            and member.undo_state != "restoring"
        ):
            continue
        known = _place_known(member.edit.path)
        if known is True or (known is False and not _in_flight(member)):
            continue
        if known is False and member.undo_state is None:
            missing.append(member.name)
        stages: list[NfoFileSnapshot] = []
        if member.forward is not None:
            stages.extend((member.forward.staged, member.forward.rollback))
        if member.undo_swap is not None:
            stages.extend((member.undo_swap.staged, member.undo_swap.rollback))
        if member.undo_stage is not None:
            stages.append(member.undo_stage)
        needed.update(_key(stage.identity.path) for stage in stages)
    return frozenset(needed), tuple(missing), tuple(edits)


def _place_known(path: Path) -> bool | None:
    """Whether a playlist's pathname holds a file (None: it can't be read)."""

    from beatneat.application.companion_files import path_present

    try:
        return path_present(path)
    except OSError:
        return None


def _settle_leftover_stages(
    session_factory: SessionFactory, edits: Sequence[PlaylistEdit]
) -> tuple[list[Callable[[], list[Path]]], list[str]]:
    """0.8.64 (review fix): at the start of a catch-up, the stages earlier ones recorded and
    left (an Apply or Undo that stopped after staging) are settled (:func:`_settle_stages`),
    except those an empty playlist still depends on. A catch-up whose receipt can't be read is
    left as it is; one that never wrote a receipt has no playlist that depends on its stages.
    Returns the checks to finish after publication and the playlists an earlier try left missing.
    A crash before the first receipt leaves only the stage record. In that case the new
    confirmed edit must itself account for the random name and bytes."""

    finish: list[Callable[[], list[Path]]] = []
    missing: list[str] = []
    for operation_id, place in _kept_places(session_factory).items():
        folder = platform_paths.managed_path(Path(place)).parent
        if not any(
            _owned_stage(entry) and not entry.get("settled") for entry in _stage_entries(folder)
        ):
            continue
        try:
            document = json.loads((folder / RECEIPT_NAME).read_text(encoding="utf-8"))
        except FileNotFoundError:
            document = {"format": _RECEIPT_FORMAT, "operation_id": operation_id, "playlists": []}
        except (OSError, ValueError):
            continue
        if (
            not isinstance(document, dict)
            or document.get("format") != _RECEIPT_FORMAT
            or document.get("operation_id") != operation_id
            or not isinstance(document.get("playlists"), list)
        ):
            continue
        vacancies = _open_vacancies(document, operation_id)
        if vacancies is not None:
            needed, names, earlier = vacancies
            missing.extend(names)
            check = partial(_settle_stages, folder, operation_id, (*earlier, *edits), needed=needed)
            check(before=True)
            finish.append(check)
    return finish, missing


def catch_up_running(operation_id: str) -> bool:
    """0.8.64 (review fix, T1014f): whether this catch-up is running in this process now."""

    return operation_id in _RUNNING


def _earlier_missing_words(names: Sequence[str]) -> str:
    """0.8.64 (review fix): playlists an earlier catch-up left missing, in the next one's
    message."""

    if not names:
        return ""
    if len(names) == 1:
        return (
            f" {names[0]} is missing: an earlier catch-up stopped while replacing it. Undo of "
            "that catch-up in Activity puts it, and the other playlists it changed, back."
        )
    return (
        f" {_names(names)} are missing: an earlier catch-up stopped while replacing them. Undo of "
        "that catch-up in Activity puts them, and the other playlists it changed, back."
    )


def missing_words(names: Sequence[str]) -> str:
    """0.8.64 (review fix): playlists a stopped catch-up left missing, for its line in
    Activity (its Undo puts each back)."""

    if len(names) == 1:
        return (
            f"{names[0]} is missing: the catch-up stopped while replacing it. Undo of this "
            "catch-up puts it, and the other playlists it changed, back."
        )
    return (
        f"{_names(names)} are missing: the catch-up stopped while replacing them. Undo of this "
        "catch-up puts them, and the other playlists it changed, back."
    )


def _left_stage_words(left: Sequence[Path]) -> str:
    """0.8.64 (review fix): files named like a stage that cleanup left in place."""

    if not left:
        return ""
    names = [str(path) for path in left]
    if len(names) == 1:
        return f" Left a file named like a stage: {names[0]}."
    return f" Left files named like a stage: {_names(names)}."


def catch_up_message(
    changed: int,
    recovery: Path | None,
    failure: str = "",
    *,
    unconfirmed: Sequence[str] = (),
    unrecorded: Sequence[str] = (),
    kodi: bool = False,
) -> str:
    words = repaired_words(changed) if kodi else caught_up_words(changed)
    if recovery is not None:
        words += f"; the earlier copies are in {recovery}"
    if failure:
        words += f". Stopped: {failure}"
    words += "."
    if unconfirmed:
        words += f" {_unconfirmed_words(unconfirmed)} after the change."
    if unrecorded:
        # 0.8.64 (review fix): changed, but the receipt couldn't record it: no Undo for it.
        whose = "its change" if len(unrecorded) == 1 else "their changes"
        words += (
            f" Undo isn't available for {_names(unrecorded)} because {whose} couldn't be recorded."
        )
    return words


def _unconfirmed_words(names: Sequence[str]) -> str:
    """0.8.64 (review fix): the playlists whose new file couldn't be confirmed."""

    whose = "its file" if len(names) == 1 else "their files"
    return f"Undo isn't available for {_names(names)} because {whose} couldn't be confirmed"


def repaired_words(changed: int, *, unsettled: int = 0) -> str:
    words = f"Repaired {changed:,} Kodi playlist{'' if changed == 1 else 's'}"
    if unsettled:
        words += f". Could not confirm {unsettled:,} more"
    return words


def caught_up_words(changed: int, *, unsettled: int = 0) -> str:
    """0.8.64: a catch-up's title in History, made from its receipt (``unsettled``: playlists
    whose replacement the receipt doesn't confirm, never counted as changed or unchanged)."""

    words = (
        f"Caught up {changed:,} playlist{'' if changed == 1 else 's'} with the moved songs' "
        "new places"
    )
    if unsettled:
        words += f"; {unsettled:,} more couldn't be confirmed"
    return words


@dataclass(frozen=True, slots=True)
class CatchUpStep:
    """0.9.10: one change of a playlist: when, and its size and SHA-256 before and after."""

    at: datetime
    before: tuple[int, str]
    after: tuple[int, str]


@dataclass(frozen=True, slots=True)
class CatchUpState:
    """0.8.64 (review fix): what a catch-up's receipt says now, for Activity.

    ``replaced``: the playlists the catch-up replaced (confirmed, or one whose new file couldn't
    be confirmed; one the receipt still names "replacing" only when its file is the staged one,
    by its ID, size and time); ``to_undo``: those an Undo would put back now (confirmed
    replacements only, not put back yet by an Undo that stopped); ``undone``: the receipt is
    marked undone; ``undo_began``: an Undo began (one that put every playlist back still needs
    its final mark); ``missing``: the receipt isn't where it was kept (no Undo); ``unsettled``:
    playlists the receipt still names "replacing" whose file is neither the staged one nor the
    original (empty, or reported as another file): not counted either way; ``left_missing``
    (T1014e): those it left empty with both stages of their swap intact, a replacement in flight
    when it stopped (a crash, or a takeover): named, and Undo puts each one's earlier copy back
    (the accepted put-back: the user's own original, never over a file)."""

    replaced: int
    to_undo: int
    undone: bool
    undo_began: bool = False
    missing: bool = False
    unsettled: int = 0
    left_missing: tuple[str, ...] = ()
    kodi: bool = False
    waiting: bool = False
    # 0.9.10: the playlist as another program saved it, before an Undo changed its own lines there
    # (``application/playlist_versions``): that playlist.
    kept: str = ""

    @property
    def undoable(self) -> bool:
        return (
            not self.missing
            and not self.undone
            and (self.to_undo > 0 or self.undo_began or bool(self.left_missing))
        )


def _remember_receipt(session_factory: SessionFactory, operation_id: str, receipt: Path) -> None:
    """0.8.64 (review fix): keep where the catch-up's receipt is, before any playlist changes.

    Past :data:`_MAX_RECEIPTS` the oldest finished ones go (:func:`_finished`): read, and undone
    or with nothing left to undo or settle, or gone (T1014e: no receipt, while the folder that
    holds its catch-up's folder can be listed). One that can still be undone, whose Undo still
    needs its final step, or whose receipt couldn't be read (not known) is kept, up to a hard
    limit (:data:`_HARD_MAX_RECEIPTS`): past it go first those the recovery folder lookup still
    finds, then the oldest. The receipts are read outside the database transaction."""

    from beatneat.db.models import AppSettingModel

    with session_factory() as session:
        model = session.get(AppSettingModel, RECEIPTS_SETTING)
        receipts = _receipt_places(None if model is None else model.value)
    receipts.pop(operation_id, None)
    receipts[operation_id] = str(receipt)
    drop = _overflow(session_factory, receipts, operation_id, receipt)
    with session_factory.begin() as session:
        model = session.get(AppSettingModel, RECEIPTS_SETTING)
        current = _receipt_places(None if model is None else model.value)
        current.pop(operation_id, None)
        current[operation_id] = str(receipt)
        for key in drop:
            current.pop(key, None)
        if model is None:
            model = AppSettingModel(key=RECEIPTS_SETTING)
            session.add(model)
        model.value = json.dumps(
            {"schema_version": 1, "receipts": [[key, path] for key, path in current.items()]},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        model.updated_at = datetime.now(UTC)


def _overflow(
    session_factory: SessionFactory, receipts: Mapping[str, str], operation_id: str, receipt: Path
) -> set[str]:
    """The entries to drop from the list (oldest first; never the new catch-up's own)."""

    drop: set[str] = set()
    count = len(receipts)
    for key, place in receipts.items():
        if count <= _MAX_RECEIPTS:
            break
        if key != operation_id and _finished(platform_paths.managed_path(Path(place)), key):
            drop.add(key)
            count -= 1
    if count <= _HARD_MAX_RECEIPTS:
        return drop
    # Where the recovery folder lookup finds a catch-up's receipt: beside the new one, and in
    # the saved recovery folder.
    folders = {_key(receipt.parent.parent)}
    if saved := _saved_recovery_folder(session_factory):
        folders.add(_key(Path(saved).absolute() / "playlist-catch-up"))
    for key, place in receipts.items():
        if count <= _HARD_MAX_RECEIPTS:
            break
        found = platform_paths.managed_path(Path(place))
        if (
            key != operation_id
            and key not in drop
            and found.name == RECEIPT_NAME
            and found.parent.name == key
            and _key(found.parent.parent) in folders
        ):
            drop.add(key)
            count -= 1
    for key in receipts:
        if count <= _HARD_MAX_RECEIPTS:
            break
        if key != operation_id and key not in drop:
            drop.add(key)
            count -= 1
    return drop


def _finished(receipt: Path, operation_id: str) -> bool:
    state = _receipt_state(receipt, operation_id)
    if state is None:
        return _gone(receipt)
    return not state.undoable and not state.unsettled


def _gone(receipt: Path) -> bool:
    """0.8.64 (review fix, T1014e): a receipt known to be gone: not there, while the folder that
    holds its catch-up's folder can be listed, and with no staged copy of it left to settle.
    One that is there but can't be read, or whose folders can't be reached, is not known."""

    try:
        receipt.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return False
    else:
        return False
    try:
        with os.scandir(receipt.parent.parent):
            pass
    except OSError:
        return False
    try:
        entries = _stage_entries(receipt.parent, strict=True)
    except OSError:
        return False  # T1014f: its stage record can't be read just then: not known
    return not any(_owned_stage(entry) and not entry.get("settled") for entry in entries)


def _receipt_places(value: str | None) -> dict[str, str]:
    """{catch-up operation: its receipt's path}, oldest first ({} when unreadable)."""

    try:
        document = json.loads(value) if value else None
    except ValueError:
        return {}
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        return {}
    items = document.get("receipts")
    places: dict[str, str] = {}
    for item in items if isinstance(items, list) else ():
        if (
            isinstance(item, list)
            and len(item) == 2
            and all(isinstance(part, str) and part for part in item)
        ):
            places[item[0]] = item[1]
    return places


def _kept_places(session_factory: SessionFactory) -> dict[str, str]:
    from beatneat.db.models import AppSettingModel

    try:
        with session_factory() as session:
            model = session.get(AppSettingModel, RECEIPTS_SETTING)
            return _receipt_places(None if model is None else model.value)
    except Exception as exc:  # then only the recovery folder setting is looked in
        _LOGGER.info("The playlist catch-up receipts could not be read: %s", exc)
        return {}


def _saved_recovery_folder(session_factory: SessionFactory) -> str | None:
    from beatneat.db.settings_repository import UserSettingsRepository

    try:
        with session_factory() as session:
            folder = UserSettingsRepository(session).load().backup_directory
    except Exception as exc:  # no saved recovery folder to look in
        _LOGGER.info("The saved recovery folder could not be read: %s", exc)
        return None
    return str(folder) if folder else None


def _receipt_candidates(
    places: Mapping[str, str], operation_id: str, recovery_folder: str | None
) -> list[Path]:
    """0.8.64 (review fix): where a catch-up's receipt is looked for, by Activity and by Undo
    alike: where it was kept, then the recovery folder setting."""

    candidates: list[Path] = []
    if (place := places.get(operation_id)) is not None:
        candidates.append(platform_paths.managed_path(Path(place)))
    if recovery_folder:
        fallback = Path(recovery_folder).absolute() / "playlist-catch-up" / operation_id
        if (fallback / RECEIPT_NAME) not in candidates:
            candidates.append(fallback / RECEIPT_NAME)
    return candidates


def locate_receipt(
    session_factory: SessionFactory, operation_id: str, recovery_folder: str | None
) -> Path | None:
    """0.8.64 (review fix): the catch-up's receipt (the first candidate that is there, else the
    first one; None when there is nowhere to look)."""

    candidates = _receipt_candidates(_kept_places(session_factory), operation_id, recovery_folder)
    return next(
        (path for path in candidates if path.is_file()), candidates[0] if candidates else None
    )


def catch_up_states(
    session_factory: SessionFactory, operation_ids: Iterable[str]
) -> dict[str, CatchUpState]:
    """0.8.64 (review fix): each catch-up's state from its receipt (Activity's Undo and title),
    found as Undo finds it (:func:`locate_receipt`, with the saved recovery folder). A catch-up
    with nowhere to look is left out; one whose receipt can't be read is ``missing``."""

    wanted = sorted(set(operation_ids))
    if not wanted:
        return {}
    places = _kept_places(session_factory)
    saved: list[str | None] = []
    states: dict[str, CatchUpState] = {}
    waiting = {pin.operation_id for pin in kodi_playlist_recovery.pending(session_factory)}
    for operation_id in wanted:
        if operation_id in waiting:
            states[operation_id] = CatchUpState(0, 0, False, kodi=True, waiting=True)
            continue
        candidates = _receipt_candidates(places, operation_id, None)
        if not any(path.is_file() for path in candidates):
            if not saved:
                saved.append(_saved_recovery_folder(session_factory))
            candidates = _receipt_candidates(places, operation_id, saved[0])
        if not candidates:
            continue
        state = next(
            (
                found
                for path in candidates
                if (found := _receipt_state(path, operation_id)) is not None
            ),
            None,
        )
        states[operation_id] = state or CatchUpState(0, 0, False, missing=True)
    return states


def _receipt_state(receipt: Path, operation_id: str) -> CatchUpState | None:
    try:
        document = json.loads(receipt.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(document, dict)
        or document.get("format") != _RECEIPT_FORMAT
        or document.get("operation_id") != operation_id
        or not isinstance(document.get("playlists"), list)
    ):
        return None
    replaced = to_undo = unsettled = 0
    began = False
    left_missing: list[str] = []
    for item in document["playlists"]:
        if not isinstance(item, dict):
            continue
        undo = item.get("undo") if isinstance(item.get("undo"), dict) else None
        state = item.get("state")
        if state == "rolled_back":
            continue  # put back as it was by a failure the catch-up handled
        if state == "unconfirmed":
            replaced += 1
            continue
        if state == "replacing":
            # 0.8.64 (review fix): the receipt doesn't confirm it: never offers Undo. An Undo
            # that began on it (an empty playlist put back from its stage) still needs its end.
            if undo is not None:
                began = True
                continue
            place = _replacing_place(item)
            if place == "published":
                replaced += 1
                to_undo += item.get("kept") is True
            elif place == "unsettled":
                if (
                    operation_id not in _RUNNING
                    and (name := _left_missing(item, operation_id)) is not None
                ):
                    left_missing.append(name)
                else:
                    unsettled += 1
            continue
        replaced += 1
        began = began or undo is not None
        if not (undo is not None and undo.get("state") == "restored"):
            to_undo += 1
    return CatchUpState(
        replaced,
        to_undo,
        bool(document.get("undone_at")),
        began,
        unsettled=unsettled,
        left_missing=tuple(left_missing),
        kodi=bool(document["playlists"])
        and all(
            isinstance(item, dict) and isinstance(item.get("edit"), dict) and "kodi" in item["edit"]
            for item in document["playlists"]
        ),
        kept=_kept_playlist(document),
    )


def _kept_playlist(document: Mapping[str, Any]) -> str:
    """0.9.10: the playlist that a receipt of ``application/playlist_versions`` keeps ("": another
    receipt)."""

    for item in document["playlists"]:
        if isinstance(item, dict) and item.get("kept") is True:
            with contextlib.suppress(KeyError, TypeError):
                return str(item["edit"]["original"]["identity"]["path"])
    return ""


def catch_up_steps(session_factory: SessionFactory, playlist: Path) -> list[CatchUpStep]:
    """0.9.10: what catch-ups, playlist repairs and their Undos made of one playlist, by their
    receipts, each at the time of its receipt."""

    steps: list[CatchUpStep] = []
    for place in _kept_places(session_factory).values():
        receipt = platform_paths.managed_path(Path(place))
        with contextlib.suppress(OSError, KeyError, TypeError, ValueError):
            document = json.loads(receipt.read_text(encoding="utf-8"))
            at = datetime.fromtimestamp(receipt.stat().st_mtime, UTC).replace(tzinfo=None)
            for item in document["playlists"]:
                edit = PlaylistEdit.from_document(item["edit"])
                if _key(edit.path) != _key(playlist) or item.get("state") == "rolled_back":
                    continue
                identity = edit.original.identity
                before = identity.size_bytes, identity.sha256_hex
                after = edit.updated_size, edit.updated_sha256
                undone = document.get("undone_at") is not None
                steps.append(CatchUpStep(at, before, after))
                if undone:
                    steps.append(CatchUpStep(at, after, before))
    return steps


def _left_missing(item: Mapping[str, Any], operation_id: str) -> str | None:
    """0.8.64 (review fix, T1014e): the name of a playlist the receipt still names "replacing"
    that is empty while both stages of its swap are intact (a replacement in flight when the
    catch-up stopped); None for anything else."""

    try:
        member = _member(item, operation_id)
    except ValueError:
        return None
    if _place_known(member.edit.path) is not False or not _in_flight(member):
        return None
    return member.name


def _kept_and_written(item: Mapping[str, Any]) -> bool:
    """0.9.10: a version kept before an Undo that wrote its last journal entry, while the program
    ended before it closed this receipt: the playlist is exactly the file which that Undo made."""

    return item.get("kept") is True and _replacing_place(item) == "published"


def _replacing_place(item: Mapping[str, Any]) -> str:
    """Where a playlist the receipt still names "replacing" is, by its file's ID, size and time
    (never by reading it): "published" (the staged object), "original" (the original, or the
    original put back from its stage) or "unsettled" (empty, or any other file)."""

    def key(snapshot: Any) -> tuple[int, int, int]:
        identity = snapshot["identity"]
        return (
            int(identity["size_bytes"]),
            int(identity["modified_time_ns"]),
            int(snapshot["inode"]),
        )

    try:
        swap = item.get("swap") or item["objects"]
        path = Path(str(item["edit"]["original"]["identity"]["path"]))
        staged = key(swap["staged"])
        originals = {key(swap["before"]), key(swap["rollback"])}
    except (KeyError, TypeError, ValueError):
        return "unsettled"
    try:
        observed = os.lstat(path)
    except OSError:
        return "unsettled"
    seen = (observed.st_size, observed.st_mtime_ns, observed.st_ino)
    if seen == staged:
        return "published"
    return "original" if seen in originals else "unsettled"


def _record_history(
    session_factory: SessionFactory,
    operation_id: str,
    message: str,
    *,
    failed: bool = False,
    started: bool = False,
) -> None:
    from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

    store = WorkflowActivityEventStore(session_factory)
    if started:
        store.append(
            operation_kind="tool_run",
            event_type="STARTED",
            source_path=CATCH_UP_TITLE,
            message="Catching up playlists with moved songs.",
            operation_id=operation_id,
        )
        return
    store.append(
        operation_kind="tool_run",
        event_type="FAILED" if failed else "COMPLETED",
        source_path=CATCH_UP_TITLE,
        message=message,
        operation_id=operation_id,
    )


def _write_receipt(
    recovery: Path,
    operation_id: str,
    playlists: Sequence[Mapping[str, Any]],
    *,
    undone_at: str | None = None,
) -> None:
    """The Undo record beside the copies, replaced whole (never a half-written file)."""

    document: dict[str, Any] = {
        "format": _RECEIPT_FORMAT,
        "operation_id": operation_id,
        "playlists": list(playlists),
    }
    if undone_at is not None:
        document["undone_at"] = undone_at
    recovery.mkdir(parents=True, exist_ok=True)
    target = recovery / RECEIPT_NAME
    staged = recovery / f"{RECEIPT_NAME}.{uuid4().hex}.part"
    with staged.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(document, handle, indent=1, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(staged, target)


def undo_id(operation_id: str) -> str:
    """The History operation of a catch-up's Undo (one per catch-up)."""

    return hashlib.sha256(f"playlist-catch-up-undo:{operation_id}".encode()).hexdigest()[:32]


@dataclass(frozen=True, slots=True)
class CatchUpUndoResult:
    """What Undo put back: the playlists restored and the History line."""

    operation_id: str
    restored: tuple[Path, ...]
    message: str

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "restored": [str(path) for path in self.restored],
            "message": self.message,
        }


def undo_catch_up(
    session_factory: SessionFactory, settings: Any, operation_id: str
) -> CatchUpUndoResult:
    """Put back each playlist a catch-up changed, from its verified copy (see the module).

    Refused before any change when the catch-up's record can't be found (where it was kept, or
    in the recovery folder), it was undone already, a playlist is not exactly what the catch-up
    (or an Undo of it that stopped) left there, or a copy is missing or changed; the refusal
    names each such playlist. The whole Undo holds the library's writer lease."""

    if len(operation_id) != 32 or any(c not in "0123456789abcdef" for c in operation_id):
        raise ValueError("Give the operation ID of a playlist catch-up from History.")
    recovery_folder = getattr(settings, "backup_directory", None)
    with _TRANSACTION_LOCK, _holding_writer(session_factory, "Undo") as still_writing:
        receipt = locate_receipt(
            session_factory, operation_id, str(recovery_folder) if recovery_folder else None
        )
        if receipt is None:
            raise ValueError("Choose a recovery folder in Settings before undoing a catch-up.")
        return _undo_catch_up(session_factory, receipt.parent, operation_id, still_writing)


# Where a playlist of the receipt is now (:func:`_status`); those an Undo puts back (or did).
_PUT_BACK: Final = frozenset({"caught_up", "vacant", "restored"})
_UNDO_STATES: Final = frozenset({"restoring", "restored", "rolled_back"})


@dataclass(frozen=True, slots=True)
class _Member:
    """0.8.64 (review fix): one playlist of a catch-up's receipt and the exact objects it names."""

    item: dict[str, Any]
    edit: PlaylistEdit
    backup: Path
    places: list[str]
    # The receipt named it before its replacement and not yet after.
    replacing: bool
    # The replacement's exact objects (None: a receipt of an earlier build, decided by contents).
    forward: PlaylistSwap | None
    # An Undo that began on it: its phase ("restoring", "restored", or "rolled_back": caught up
    # again by a failure it handled), its try (the stages' names), its exact swap or the stage
    # it published at an empty pathname, and the file it published when that couldn't be
    # confirmed.
    undo_state: str | None = None
    undo_attempt: str | None = None
    undo_swap: PlaylistSwap | None = None
    undo_stage: NfoFileSnapshot | None = None
    undo_published: NfoFileSnapshot | None = None

    @property
    def name(self) -> str:
        return self.edit.path.name


def _member(item: object, operation_id: str) -> _Member:
    from beatneat.application.playlist_file_transactions import PlaylistSwap, playlist_stage
    from beatneat.application.plex_nfo_planning import NfoFileSnapshot

    try:
        if not isinstance(item, dict):
            raise TypeError("not a playlist record")
        edit = PlaylistEdit.from_document(item["edit"])
        backup = platform_paths.managed_path(Path(str(item["backup"])))
        places = [str(place) for place in item.get("old_places", [])]
        forward = (
            None
            if item.get("swap") is None
            else PlaylistSwap.from_document(edit, operation_id, item["swap"], undo=False)
        )
        original = edit.original.identity.size_bytes, edit.original.identity.sha256_hex
        undo = item.get("undo")
        state: str | None = None
        attempt: str | None = None
        undo_swap: PlaylistSwap | None = None
        undo_stage: NfoFileSnapshot | None = None
        published: NfoFileSnapshot | None = None
        if undo is not None:
            if not isinstance(undo, dict) or undo.get("state") not in _UNDO_STATES:
                raise ValueError("not an Undo record")
            state = str(undo["state"])
            attempt = str(undo.get("attempt") or undo_id(operation_id))
            if re.fullmatch(r"[0-9a-f]{32}", attempt) is None:
                raise ValueError("not an Undo try")
            if undo.get("swap") is not None:
                undo_swap = PlaylistSwap.from_document(edit, attempt, undo["swap"], undo=True)
            else:
                undo_stage = NfoFileSnapshot.from_document(undo["stage"])
                places_allowed = {playlist_stage(edit, attempt, "next")}
                if forward is not None:
                    places_allowed.add(forward.rollback.identity.path)
                if (
                    undo_stage.identity.path not in places_allowed
                    or (
                        undo_stage.identity.size_bytes,
                        undo_stage.identity.sha256_hex,
                    )
                    != original
                ):
                    raise ValueError("not this playlist's stage")
            if undo.get("published") is not None:
                published = NfoFileSnapshot.from_document(undo["published"])
                if (
                    published.identity.path != edit.path
                    or (
                        published.identity.size_bytes,
                        published.identity.sha256_hex,
                    )
                    != original
                ):
                    raise ValueError("not this playlist's file")
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError(
            "This catch-up's Undo record is not readable. Nothing was changed."
        ) from None
    return _Member(
        item,
        edit,
        backup,
        places,
        item.get("state") == "replacing" and not _kept_and_written(item),
        forward,
        state,
        attempt,
        undo_swap,
        undo_stage,
        published,
    )


def _status(member: _Member) -> tuple[str, NfoFileSnapshot | None]:
    """Where a playlist of the receipt is now, by its exact object (see the module), and that
    object: "caught_up" (the catch-up's own object, its replacement confirmed), "original",
    "vacant" (an in-flight retirement the receipt proves), "restored" (put back by an Undo that
    stopped), "unconfirmed" (its new file couldn't be confirmed, or the receipt never confirmed
    its replacement: no Undo), "settled" (put back as it was by a failure the catch-up handled)
    or "changed"."""

    from beatneat.application.playlist_file_transactions import current_playlist, playlist_at

    state = member.item.get("state")
    if state == "unconfirmed":
        return "unconfirmed", None
    if state == "rolled_back":
        return "settled", None
    path = member.edit.path
    try:
        current = current_playlist(path)
    except _FILE_ERRORS:
        return "changed", None
    forward = member.forward
    if forward is None:
        return _status_by_contents(member, current), current
    if current is None:
        # 0.8.64 (review fix): only a retirement the receipt proves is in flight (see
        # :func:`_in_flight`). A playlist put back and then removed, removed after its
        # replacement finished, or removed after a failure put it back, was removed by someone:
        # refused, never made again.
        return ("vacant" if _in_flight(member) else "changed"), None
    restored: list[NfoFileSnapshot] = []
    caught_up = [playlist_at(forward.staged, path)]
    if member.undo_swap is not None:
        restored.append(playlist_at(member.undo_swap.staged, path))
        caught_up.append(playlist_at(member.undo_swap.rollback, path))
    if member.undo_stage is not None:
        restored.append(playlist_at(member.undo_stage, path))
    if member.undo_published is not None:
        restored.append(member.undo_published)
    if current in restored:
        return "restored", current
    if current in (forward.before, playlist_at(forward.rollback, path)):
        return "original", current
    if current in caught_up:
        # 0.8.64 (review fix): only a replacement the receipt confirmed is undone; one it still
        # names "replacing" isn't (its outcome was never recorded).
        return ("unconfirmed" if member.replacing else "caught_up"), current
    return "changed", current


def _in_flight(member: _Member) -> bool:
    """0.8.64 (review fix): an empty playlist pathname the receipt proves is a replacement in
    flight: the playlist's open state (the catch-up's "replacing" with no Undo yet, or an Undo's
    "restoring") and BOTH stages of its swap still intact (the one it was about to publish and
    the earlier bytes). A replacement that finished used the first; one that a failure put back
    used the second (T1014e: even when its "rolled_back" record never reached disk)."""

    from beatneat.application.playlist_file_transactions import playlist_stage_is_intact

    stages: tuple[NfoFileSnapshot, ...] = ()
    if member.undo_state == "restoring":
        if member.undo_swap is not None:
            stages = (member.undo_swap.staged, member.undo_swap.rollback)
        elif member.undo_stage is not None:
            stages = (member.undo_stage,)
    elif member.replacing and member.undo_state is None and member.forward is not None:
        stages = (member.forward.staged, member.forward.rollback)
    return bool(stages) and all(playlist_stage_is_intact(stage) for stage in stages)


def _status_by_contents(member: _Member, current: NfoFileSnapshot | None) -> str:
    if current is None:
        return "changed"
    contents = current.identity.size_bytes, current.identity.sha256_hex
    if contents == (member.edit.updated_size, member.edit.updated_sha256):
        return "unconfirmed" if member.replacing else "caught_up"
    original = member.edit.original.identity
    if member.replacing and contents == (original.size_bytes, original.sha256_hex):
        return "original"
    return "changed"


def _intact_stage(member: _Member) -> tuple[NfoFileSnapshot, dict[str, Any]] | None:
    """An exact stage of the earlier bytes still beside an empty playlist pathname (the Undo's,
    else the catch-up's own), with the Undo record that names it."""

    from beatneat.application.playlist_file_transactions import playlist_stage_is_intact

    attempt = member.undo_attempt or uuid4().hex
    if member.undo_swap is not None and playlist_stage_is_intact(member.undo_swap.staged):
        return member.undo_swap.staged, {"attempt": attempt, "swap": member.undo_swap.document()}
    if member.undo_stage is not None and playlist_stage_is_intact(member.undo_stage):
        return member.undo_stage, {"attempt": attempt, "stage": member.undo_stage.document()}
    if member.forward is not None and playlist_stage_is_intact(member.forward.rollback):
        return member.forward.rollback, {
            "attempt": attempt,
            "stage": member.forward.rollback.document(),
        }
    return None


def _copy_ready(member: _Member, status: str) -> bool:
    from beatneat.application.playlist_file_transactions import require_playlist_backup

    if status == "vacant" and _intact_stage(member) is not None:
        return True
    try:
        require_playlist_backup(member.edit, member.backup)
    except _FILE_ERRORS:
        return False
    return True


def _discard_undo_stages(member: _Member) -> None:
    """The exact stages an Undo that stopped left beside the playlist (exactly those)."""

    from beatneat.application.playlist_file_transactions import playlist_stage
    from beatneat.application.plex_nfo_transactions import _discard_exact_stage

    attempt = member.undo_attempt
    if attempt is None:
        return
    stages: list[NfoFileSnapshot] = []
    if member.undo_swap is not None:
        stages.extend((member.undo_swap.staged, member.undo_swap.rollback))
    if member.undo_stage is not None and member.undo_stage.identity.path == playlist_stage(
        member.edit, attempt, "next"
    ):
        stages.append(member.undo_stage)
    for stage in stages:
        _check_writer()
        _discard_exact_stage(stage, attempt)


def _discard_every_stage(member: _Member, operation_id: str) -> None:
    """After a finished Undo: every exact stage the catch-up and its Undo recorded (an altered
    one is no longer owned and stays for review)."""

    from beatneat.application.plex_nfo_transactions import _discard_exact_stage

    stages: list[tuple[NfoFileSnapshot, str]] = []
    if member.forward is not None:
        stages.extend(
            ((member.forward.staged, operation_id), (member.forward.rollback, operation_id))
        )
    attempt = member.undo_attempt
    if attempt is not None:
        if member.undo_swap is not None:
            stages.extend(
                ((member.undo_swap.staged, attempt), (member.undo_swap.rollback, attempt))
            )
        if member.undo_stage is not None:
            stages.append((member.undo_stage, attempt))
    for stage, owner in stages:
        _check_writer()
        with contextlib.suppress(*_FILE_ERRORS):
            _discard_exact_stage(stage, owner)


def _read_receipt(recovery: Path, operation_id: str) -> dict[str, Any]:
    try:
        document = json.loads((recovery / RECEIPT_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(
            "This catch-up's earlier copies are no longer in the recovery folder, so it cannot "
            "be undone. Nothing was changed."
        ) from None
    if (
        not isinstance(document, dict)
        or document.get("format") != _RECEIPT_FORMAT
        or document.get("operation_id") != operation_id
        or not isinstance(document.get("playlists"), list)
    ):
        raise ValueError("This catch-up's Undo record is not readable. Nothing was changed.")
    if document.get("undone_at"):
        raise ValueError("This catch-up was undone already. Nothing was changed.")
    return document


def _mirroring(members: Sequence[_Member]) -> Callable[[list[Any]], None]:
    """The receipt on disk with each playlist's Undo record as this Undo holds it (refused when
    the playlists on disk are not the ones it read)."""

    def change(playlists: list[Any]) -> None:
        if len(playlists) != len(members) or any(
            not isinstance(item, dict) or item.get("edit") != member.item.get("edit")
            for item, member in zip(playlists, members, strict=True)
        ):
            raise _ReceiptChanged("The Undo record changed while the Undo ran.")
        for item, member in zip(playlists, members, strict=True):
            record = member.item.get("undo")
            if record is None:
                item.pop("undo", None)
            else:
                item["undo"] = record

    return change


def _undo_words(names: Sequence[str], recovery: Path) -> str:
    whose = "its change" if len(names) == 1 else "their changes"
    copies = "its earlier copy is" if len(names) == 1 else "their earlier copies are"
    return (
        f"Undo isn't available for {_names(names)} because {whose} couldn't be confirmed after "
        f"the catch-up; {copies} in {recovery / 'playlists'}."
    )


def _undo_catch_up(
    session_factory: SessionFactory,
    recovery: Path,
    operation_id: str,
    still_writing: Callable[[], bool],
) -> CatchUpUndoResult:
    from beatneat.application.pending_file_recovery import guard_file_paths
    from beatneat.application.playlist_file_transactions import (
        PlaylistPublicationUnconfirmed,
        align_playlist_swap,
        discard_prepared_playlist_swaps,
        playlist_stage,
        prepare_playlist_swap,
        publish_playlist_stage,
        publish_playlist_swap,
        require_playlist_backup,
        require_playlist_publication,
        stage_playlist_restore,
    )
    from beatneat.application.plex_nfo_transactions import _discard_exact_stage

    document = _read_receipt(recovery, operation_id)
    history_id = undo_id(operation_id)
    members = [_member(item, operation_id) for item in document["playlists"]]
    kept = _kept_playlist(document)
    paths = tuple(member.edit.path for member in members)
    guard_file_paths(session_factory, paths)
    kodi_playlist_recovery.guard_playlist_paths(session_factory, paths)
    found = [(member, *_status(member)) for member in members]
    changed_since = [member.name for member, status, _current in found if status == "changed"]
    missing_copies = [
        member.name
        for member, status, _current in found
        if status in {"caught_up", "vacant"} and not _copy_ready(member, status)
    ]
    if changed_since or missing_copies:
        reasons = []
        if changed_since:
            since = "that Undo" if kept else "the catch-up"
            reasons.append(f"{_names(changed_since)} changed since {since}")
        if missing_copies:
            reasons.append(f"the earlier copy of {_names(missing_copies)} is missing or changed")
        raise ValueError(f"Not undone: {'; '.join(reasons)}. Nothing was changed.")
    unconfirmed = [member.name for member, status, _current in found if status == "unconfirmed"]
    if not any(status in _PUT_BACK for _member_, status, _current in found):
        if unconfirmed:
            raise ValueError(f"{_undo_words(unconfirmed, recovery)} Nothing was changed.")
        raise ValueError("This catch-up changed no playlist, so there is nothing to undo.")
    edits = [member.edit for member in members]
    try:
        _settle_stages(recovery, operation_id, edits, before=True)
    except _WriterLost:
        raise CatchUpWriterBusy("Another writer took over before Undo could start.") from None
    for member, status, _current in found:
        if status == "restored":
            member.item["undo"]["state"] = "restored"
    # Each playlist's Undo is recorded before its change and again once done, so an Undo that
    # stops continues from there; each try stages under names of its own, recorded first, and
    # records each stage's exact file as soon as it is made.
    put_back: list[tuple[_Member, PlaylistSwap | None]] = []
    failure = ""
    lost = False
    stuck: list[str] = []
    noting = _noting_stages(recovery, operation_id)
    for member, status, current in found:
        if status not in {"caught_up", "vacant"}:
            continue
        earlier = member.item.get("undo")
        swap: PlaylistSwap | None = None
        stage: NfoFileSnapshot | None = None
        new_stage = False
        original = member.edit.original.identity
        try:
            if not still_writing():
                raise _WriterLost
            if status == "caught_up":
                attempt = uuid4().hex
                data = require_playlist_backup(member.edit, member.backup)
                _intend_stages(
                    recovery,
                    operation_id,
                    attempt,
                    (
                        (
                            playlist_stage(member.edit, attempt, "next"),
                            original.size_bytes,
                            original.sha256_hex,
                        ),
                        (
                            playlist_stage(member.edit, attempt, "prior"),
                            member.edit.updated_size,
                            member.edit.updated_sha256,
                        ),
                    ),
                )
                _discard_undo_stages(member)
                # 0.8.64 (review fix): the very object approved above, compared again.
                swap = prepare_playlist_swap(
                    member.edit,
                    attempt,
                    data=data,
                    backup=member.backup,
                    undo=True,
                    before=current,
                    on_staged=noting,
                )
                record: dict[str, Any] = {"attempt": attempt, "swap": swap.document()}
            else:
                intact = _intact_stage(member)
                if intact is None:
                    attempt = uuid4().hex
                    _intend_stages(
                        recovery,
                        operation_id,
                        attempt,
                        (
                            (
                                playlist_stage(member.edit, attempt, "next"),
                                original.size_bytes,
                                original.sha256_hex,
                            ),
                        ),
                    )
                    _discard_undo_stages(member)
                    stage = stage_playlist_restore(
                        member.edit, attempt, member.backup, on_staged=noting
                    )
                    record, new_stage = {"attempt": attempt, "stage": stage.document()}, True
                else:
                    stage, record = intact
        except _WriterLost:
            failure, lost = _taken_over(f"{member.name} was not put back"), True
            break
        except _FILE_ERRORS as exc:
            failure = f"{member.name} could not be put back: {exc}"
            break
        attempt = str(record["attempt"])
        member.item["undo"] = {"state": "restoring", **record}
        try:
            _update_receipt(recovery, operation_id, _mirroring(members))
            if member.edit.kodi is not None:
                kodi_playlist_recovery.remember(
                    session_factory,
                    operation_id,
                    recovery / RECEIPT_NAME,
                    member.edit.path,
                    member.item,
                )
        except (_WriterLost, OSError) as exc:
            if earlier is None:
                member.item.pop("undo", None)
            else:
                member.item["undo"] = earlier
            if isinstance(exc, _WriterLost):
                # Its stages stay, recorded: the next catch-up settles them.
                failure, lost = _taken_over(f"{member.name} was not put back"), True
                break
            with contextlib.suppress(_WriterLost):
                _check_writer()
                if swap is not None:
                    discard_prepared_playlist_swaps((swap,), attempt)
                elif stage is not None and new_stage:
                    with contextlib.suppress(*_FILE_ERRORS):
                        _discard_exact_stage(stage, attempt)
            failure = (
                f"its record in the recovery folder could not be updated, so {member.name} was "
                f"not put back: {exc}"
            )
            break
        published: NfoFileSnapshot | None = None
        try:
            if swap is not None:
                publish_playlist_swap(swap, attempt)
                require_playlist_publication(swap)
            elif stage is not None:
                publish_playlist_stage(stage, member.edit.path)
        except _WriterLost:
            failure = _stopped_part_way(member.edit.path, member.backup, "was not put back")
            lost = True
            break
        except PlaylistPublicationUnconfirmed as exc:
            # The earlier bytes are back, in a file that can't be proven to be the stage: kept
            # as put back (nothing is ever chosen by its bytes to be replaced again).
            published = exc.published
        except _FILE_ERRORS as exc:
            if swap is not None:
                try:
                    align_playlist_swap(swap, attempt, commit=False)
                except _WriterLost:
                    failure = _stopped_part_way(member.edit.path, member.backup, "was not put back")
                    lost = True
                    break
                except _FILE_ERRORS:
                    if not _present(member.edit.path):
                        stuck.append(member.name)
                else:
                    # 0.8.64 (review fix): caught up again, and recorded so with the others
                    # (closed: never made again if someone removes it afterwards).
                    member.item["undo"]["state"] = "rolled_back"
                    try:
                        if member.edit.kodi is not None:
                            kodi_playlist_recovery.forget(session_factory, operation_id)
                        _check_writer()
                        discard_prepared_playlist_swaps((swap,), attempt)
                    except _WriterLost:
                        lost = True
            failure = f"{member.name} could not be put back: {exc}"
            break
        member.item["undo"]["state"] = "restored"
        if published is not None:
            member.item["undo"]["published"] = published.document()
        put_back.append((member, swap if published is None else None))
        try:
            _update_receipt(recovery, operation_id, _mirroring(members))
            if member.edit.kodi is not None:
                kodi_playlist_recovery.forget(session_factory, operation_id)
        except _WriterLost:
            failure = _taken_over(
                f"the record of {member.name} was not updated after it was put back"
            )
            lost = True
            break
        except OSError as exc:
            failure = (
                f"its record in the recovery folder could not be updated after {member.name} "
                f"was put back: {exc}"
            )
            break
    if not failure:
        # The record says "undone" before the stages go; when it can't, the playlists this try
        # put back are caught up again from them, so Undo can be tried again.
        try:
            _update_receipt(
                recovery,
                operation_id,
                _mirroring(members),
                undone_at=datetime.now(UTC).isoformat(),
            )
        except _WriterLost:
            failure, lost = _taken_over("the catch-up was not marked as undone"), True
        except OSError as exc:
            failure = f"its record in the recovery folder could not be marked as undone: {exc}"
    if failure:
        _stopped_undo(
            session_factory,
            recovery,
            operation_id,
            members,
            found,
            put_back,
            failure,
            lost=lost,
            stuck=stuck,
        )
    left: list[Path] = []
    try:
        _check_writer()
        for member in members:
            with contextlib.suppress(ValueError):
                _discard_every_stage(_member(member.item, operation_id), operation_id)
        left = _settle_stages(recovery, operation_id, edits)
    except _WriterLost:
        # T1014e: the stages stay, recorded (the next catch-up settles them), and the index is
        # left to the program writing now.
        lost = True
    restored = tuple(member.edit.path for member, status, _current in found if status in _PUT_BACK)
    count = len(restored)
    were = "it was" if count == 1 else "they were"
    message = (
        f"Put back {count:,} playlist{'' if count == 1 else 's'} as {were} before the "
        f"{'Undo' if kept else 'catch-up'}, from the verified copies."
    )
    if unconfirmed:
        message += f" {_undo_words(unconfirmed, recovery)}"
    message += _left_stage_words(left)
    # A finished Undo never reports a lease error (History may refuse it after a takeover).
    if not _finish_history(
        lambda: _record_undo(
            session_factory, history_id, message, failed=False, title=_undo_title(kept)
        ),
        lost,
    ):
        lost = True  # T1014f: History's line was refused by the writer lease
    # They name those old places on purpose now: they are not listed for them again (after a
    # takeover the index is left to the program writing now).
    if not lost:
        try:
            _index(session_factory).leave_old_places(
                (str(member.edit.path), member.places)
                for member, status, _current in found
                if status in _PUT_BACK
            )
        except Exception as exc:  # the playlists are back; the list only follows
            _LOGGER.info("The playlists put back could not be noted in the index: %s", exc)
    return CatchUpUndoResult(history_id, restored, message)


def _stopped_undo(
    session_factory: SessionFactory,
    recovery: Path,
    operation_id: str,
    members: Sequence[_Member],
    found: Sequence[tuple[_Member, str, NfoFileSnapshot | None]],
    put_back: Sequence[tuple[_Member, PlaylistSwap | None]],
    failure: str,
    *,
    lost: bool = False,
    stuck: Sequence[str] = (),
) -> NoReturn:
    """A failure handled part-way: the playlists this try replaced get their caught-up bytes
    again ("rolled_back"; one that was empty, or whose file couldn't be confirmed, keeps its
    earlier bytes); History records it and the Undo can be tried again. After a takeover
    (``lost``) nothing more is touched: the receipt and the files stay as they are, for the next
    holder's Undo (which goes by the exact objects). ``stuck``: playlists a failure left
    without their file (the next Undo puts them back from their stage)."""

    from beatneat.application.playlist_file_transactions import (
        align_playlist_swap,
        discard_prepared_playlist_swaps,
    )

    kept = {id(member) for member, status, _current in found if status == "restored"}
    for member, swap in reversed(put_back):
        attempt = str(member.item["undo"]["attempt"])
        if swap is None or lost:
            kept.add(id(member))
            continue
        try:
            align_playlist_swap(swap, attempt, commit=False)
        except _WriterLost:
            lost = True
            kept.add(id(member))
            continue
        except _FILE_ERRORS:
            kept.add(id(member))
            continue
        member.item["undo"]["state"] = "rolled_back"
        try:
            _check_writer()
            discard_prepared_playlist_swaps((swap,), attempt)
        except _WriterLost:
            lost = True
    if not lost:
        with contextlib.suppress(OSError, _WriterLost):
            _update_receipt(recovery, operation_id, _mirroring(members))
    names = [member.name for member, _status, _current in found if id(member) in kept]
    message = f"Undo of a playlist catch-up stopped: {failure}."
    message += (
        f" {_names(names)} stayed as before the catch-up; the others are caught up again."
        if names
        else " Every playlist is caught up again, as before the Undo."
    )
    if stuck:
        message += (
            f" {_names(stuck)} was left without its file; Undo again puts its earlier copy back."
        )
    _finish_history(lambda: _record_undo(session_factory, uuid4().hex, message, failed=True), lost)
    raise ValueError(message)


def _undo_title(kept: str) -> str:
    from beatneat.application.playlist_versions import KEPT_UNDO_TITLE

    return KEPT_UNDO_TITLE if kept else CATCH_UP_UNDO_TITLE


def _names(names: Sequence[str]) -> str:
    shown = ", ".join(names[:3])
    return shown + (f" and {len(names) - 3:,} more" if len(names) > 3 else "")


def _record_undo(
    session_factory: SessionFactory,
    operation_id: str,
    message: str,
    *,
    failed: bool,
    title: str = CATCH_UP_UNDO_TITLE,
) -> None:
    from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

    store = WorkflowActivityEventStore(session_factory)
    store.append(
        operation_kind="tool_run",
        event_type="STARTED",
        source_path=title,
        message="Putting back playlists from a catch-up's verified copies.",
        operation_id=operation_id,
    )
    store.append(
        operation_kind="tool_run",
        event_type="FAILED" if failed else "COMPLETED",
        source_path=title,
        message=message,
        operation_id=operation_id,
    )


def leave_catch_up(session_factory: SessionFactory, paths: Iterable[str] | None = None) -> int:
    """Take playlists off the list without changing them; how many left it."""

    items = _selected(_index(session_factory).catch_up(), paths)
    # 0.8.64 (review fix): left on purpose: the old places they name never list them again for
    # those moves (a later move of the same song lists them again).
    _index(session_factory).forget_catch_up((key for key, _record in items), left=True)
    return len(items)


__all__ = [
    "CATCH_UP_TITLE",
    "CATCH_UP_UNDO_TITLE",
    "RECEIPTS_SETTING",
    "RECEIPT_NAME",
    "RECOVER_DAYS",
    "CatchUpPlan",
    "CatchUpResult",
    "CatchUpState",
    "CatchUpStopped",
    "CatchUpUndoResult",
    "CatchUpWriterBusy",
    "apply_catch_up",
    "apply_confirmed_playlist_plan",
    "catch_up_message",
    "catch_up_running",
    "catch_up_states",
    "caught_up_words",
    "leave_catch_up",
    "list_catch_up",
    "locate_receipt",
    "missing_words",
    "moved_files_since",
    "preview_catch_up",
    "undo_catch_up",
    "undo_id",
]
