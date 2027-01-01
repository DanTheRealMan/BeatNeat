"""The manual Hidden songs check and its in-place, journaled Windows repair.

Only a mark changes, and no byte of a song. So no song is copied to the backup folder first. The
journal has the marks and the digest from before the change, and that is all Undo needs."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application import gui_yield, hidden_songs
from beatneat.application.filename_playlist_recovery import guard_rename_paths
from beatneat.application.repair_candidates import hidden_candidates
from beatneat.automation.media_repairs import _PROTECTED
from beatneat.automation.recovery_transaction import (
    Standing,
    Swap,
    is_write_protected,
    standing,
    words,
)
from beatneat.automation.repair_owners import still_writing
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.song_changes import Renames, changed_days

if TYPE_CHECKING:
    from beatneat.automation.audio_repair_operations import AudioRepairOperations
    from beatneat.db.engine import SessionFactory

KIND: Final = "hidden_songs"
LABEL: Final = "Hidden songs"
WINDOWS_ONLY: Final = "Only Windows uses the Hidden mark on songs."
_VISIBLE: Final = ("visible", "windows_only")
_CHANGED: Final = "The song changed while its mark was being changed. Try again."
_LATER: Final = "The repair stopped, and the song at {path} changed or moved since."
_REMOVED: Final = "Removed the Hidden mark."
_STOPPED: Final = "The repair stopped before the Hidden mark changed."


def _item(path: Path, status: str, reason: str, **facts: Any) -> dict[str, Any]:
    step = {
        "kind": KIND,
        "label": LABEL,
        "status": status,
        "reason": reason,
        "changed_on": None,
        **facts,
    }
    return {"path": str(path), "status": status, "reason": reason, "repairs": [step]}


def _failed(path: Path, error: OSError) -> dict[str, Any]:
    ordinary = not isinstance(error, hidden_songs.NoOrdinaryFile)
    reason = "unreadable" if ordinary else "not_a_regular_file"
    return _item(path, "refused", reason, error=words(error))


def _marked(scan: hidden_songs.FolderScan, path: Path) -> dict[str, Any]:
    """What its folder's listing says of a song. ``ready``: only this one is worth a read."""
    if not hidden_songs.WINDOWS:
        return _item(path, "skipped", "windows_only")
    try:
        marks, separate = scan.marks(path)
    except OSError as error:
        return _failed(path, error)
    if separate:
        return _item(path, "refused", "hidden_by_name")
    if not marks & hidden_songs.HIDDEN:
        return _item(path, "not_needed", "visible")
    if marks & hidden_songs.SYSTEM:
        return _item(path, "refused", "system_file")
    if marks & hidden_songs.ONLINE:
        return _item(path, "refused", "online_only")
    return _item(path, "ready", "")


def _read(factory: SessionFactory, path: Path, renames: Renames | None) -> dict[str, Any]:
    """The whole song: what the confirmation binds, and what the journals are asked for."""
    try:
        with hidden_songs.held(path, write=False) as fd:
            plan = hidden_songs.identity(path, fd)
    except OSError as error:
        return _failed(path, error)
    if not plan["marks"] & hidden_songs.HIDDEN:
        return _item(path, "refused", "changed_while_read")
    reason = "write_protected" if is_write_protected(path) else ""
    days = {} if renames is None else changed_days(factory, {str(path): plan["sha256"]}, renames)
    item = _item(
        path,
        "refused" if reason else "ready",
        reason,
        action="clear_hidden",
        plan=plan,
        changed_on=days.get(str(path)),
    )
    return {**item, **{name: plan[name] for name in ("size_bytes", "modified_time_ns", "sha256")}}


def check(
    factory: SessionFactory,
    paths: Sequence[Path],
    stop: Callable[[], bool],
    *,
    audio: Callable[[Sequence[Path]], Iterator[dict[str, Any]]] | None,
    dated: bool = True,
) -> Iterator[dict[str, Any]]:
    """Check marks once per folder and read only the hidden songs, one at a time, so each one shows
    as progress. ``audio`` looks at the others, in their order. ``dated``: say when BeatNeat
    changed a hidden song."""
    scan = hidden_songs.FolderScan(stop)
    renames = Renames(factory, stop) if dated else None
    for batch in batched(paths, 128):
        if stop():
            return
        known = hidden_candidates(factory, batch)
        items: list[dict[str, Any]] = []
        for path in batch:
            gui_yield.pause_for_gui()
            if stop():
                return
            name = known.get(normalize_path(path))
            items.append(
                _item(path, "refused", "not_in_library") if name is None else _marked(scan, name)
            )
        if stop():  # in the middle of a folder: what it did not list is no answer
            return
        others = [Path(item["path"]) for item in items if item["reason"] in _VISIBLE]
        heard = audio(others) if audio and others else iter(())
        for item in items:
            if stop():
                return
            if item["status"] == "ready":
                item = _read(factory, Path(item["path"]), renames)
                if stop():  # perhaps before its day was found
                    return
                yield item
            elif audio and item["reason"] in _VISIBLE:
                answer = next(heard, None)
                if answer is None:  # stopped
                    return
                yield answer
            else:
                yield item


def _require_own(ops: AudioRepairOperations, entry: JournalEntry) -> None:
    """The last look before the mark changes: the computer may have slept since the last step, and
    another program may have settled this entry or taken the writing role."""
    newest = ops._journal().entry(entry.entry_id)
    if (
        newest is None
        or newest.state != entry.state
        or not still_writing(ops._service.session_factory)
    ):
        raise OSError("Another BeatNeat program took over while this one waited.")


def _record(
    ops: AudioRepairOperations,
    entry: JournalEntry,
    event: str,
    message: str,
    details: dict[str, Any],
) -> None:
    """Resolve a lost journal reply under the same handle. Never repeat the file change."""
    try:
        ops._step(entry, event, message, details)
    except Exception:
        current = ops._journal().entry(entry.entry_id)
        if current is None:
            raise
        if current.state != event:
            if current.state != entry.state:
                raise
            ops._step(current, event, message, details)


def repair(ops: AudioRepairOperations, item: Mapping[str, Any], run: str) -> dict[str, Any]:
    path, plan = Path(item["path"]), item["plan"]
    guard_rename_paths(ops._service.session_factory, (path,))
    with ops._working(
        item,
        run=run,
        backup=None,
        message="Checking the Hidden mark.",
        kind=KIND,
        plan=plan,
        selection_id=run,  # Activity shows the songs of one Apply as one row, with one Undo
    ) as entry:
        named = {"repair_id": entry.entry_id}
        try:
            # Nobody can write to the song or take its name while it is held. The run read it
            # whole just before, and ``change`` wants the number, size and every time of that look.
            with hidden_songs.held(path, write=True) as fd:
                entry = ops._step(entry, "STAGED", "Checked the song and its marks.", {})
                before = {"marks": plan["marks"], "sha256": plan["sha256"]}
                entry = ops._step(
                    entry, "ORIGINAL_RECOVERED", "Wrote down the marks from before.", before
                )
                _require_own(ops, entry)
                after = hidden_songs.change(path, fd, plan, hide=False)
                _record(ops, entry, "REPAIRED", _REMOVED, _done(after))
                return {**named, "state": "REPAIRED", "after_sha256": after["sha256"]}
        except Exception as error:
            if entry.state != "ORIGINAL_RECOVERED":
                return ops._refused(entry, words(error), "repair_failed")
            # The process may have lost the reply to either Windows or the journal.
            current = ops._journal().entry(entry.entry_id) or entry
            if current.state == "REPAIRED":
                return {**named, "state": "REPAIRED"}
            return {**named, **settle(ops, current, words(error))}


def _done(after: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "after": dict(after),
        "sha256": after["sha256"],
        "size_bytes": after["size_bytes"],
    }


def _song(ops: AudioRepairOperations, entry: JournalEntry) -> tuple[Swap, Standing, Path]:
    """Where the song of an entry is now. Its bytes say so, also after BeatNeat renamed it."""
    plan = entry.started["plan"]
    swap = Swap(Path(entry.scope), str(plan["sha256"]), "", sizes=(int(plan["size_bytes"]),))
    where, place = standing(swap, ops._elsewhere(entry))
    return swap, where, place


def settle(ops: AudioRepairOperations, entry: JournalEntry, problem: str = "") -> dict[str, Any]:
    """End a repair that stopped, on what the song shows: its mark is there, so nothing changed, or
    it is gone, so the repair is done and has its Undo. This changes no mark and no audio."""
    if entry.state != "ORIGINAL_RECOVERED":
        return ops._refused(entry, problem or _STOPPED, "repair_failed")
    swap = Swap(Path(entry.scope), str(entry.started["sha256"]), "")
    try:
        swap, where, place = _song(ops, entry)
        if where == "old":
            marks = hidden_songs.listed_marks(place)
            if marks & hidden_songs.HIDDEN:
                return ops._refused(entry, problem or _STOPPED, "repair_failed")
            after = {**entry.started["plan"], "marks": marks}
            _record(ops, entry, "REPAIRED", _REMOVED, _done(after))
            return {"state": "REPAIRED"}
        reason = _LATER.format(path=entry.scope)
    except Exception as error:
        reason = words(error)
    if problem and problem != reason:
        reason = f"{problem} {reason}"
    return ops._stays_open(entry, {}, swap, reason)


def undo(ops: AudioRepairOperations, entry: JournalEntry) -> dict[str, Any]:
    """Put the mark back on the song, wherever BeatNeat moved it since. Its bytes tell that it is
    the song. A new time, access rule or other mark is newer than the repair, and stays."""
    factory, restored = ops._service.session_factory, False
    try:
        swap, where, place = _song(ops, entry)
        if where != "old":
            return {"state": entry.state, "error": ops._why_not(entry, swap, where)}
        guard_rename_paths(factory, (place,))
        if is_write_protected(place):
            raise OSError(_PROTECTED.format("undo"))
        with hidden_songs.held(place, write=True) as fd:
            now = hidden_songs.identity(place, fd)
            if now["sha256"] != swap.old:
                raise OSError(_CHANGED)
            # It is there when an Undo stopped right after its change, or a person set it.
            if not now["marks"] & hidden_songs.HIDDEN:
                _require_own(ops, entry)
                hidden_songs.change(place, fd, now, hide=True)
                restored = True
            _record(ops, entry, "UNDONE", "Put the Hidden mark back.", {"place": str(place)})
        return {"state": "UNDONE"}
    except Exception as error:
        # A mark that is back although that was not recorded: the next Undo records it.
        back = {"restored": True} if restored else {}
        return {"state": entry.state, "error": words(error), **back}
