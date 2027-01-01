"""What the Undo of one removal does to the playlists it shares with other removals (0.9.10).

A removal changes a playlist's line to the copy that stays, or takes the line out, and keeps a
verified copy of the playlist as it was. When the removals after it are undone first, that copy
is the playlist as it must be again. When one of them can't be undone (its recovery copy is
gone), the copy would bring back that song's old line too.

So the playlist is built anew from the journal: a verified copy from before, with the changes of
the removals that still stand. It is used only when the same way, with this removal included,
gives exactly the playlist as it is now. A replacement requires a continuous chain of recorded
versions. After an outside save only an entry removed entirely can go beside one neighbor
(``playlist_placed``). The song itself comes back all the same. The
changes that BeatNeat itself made to other songs of it (a Rename, an Apply, a conversion)
are steps on that way, too: ``db/newer_playlist_changes``.

A playlist that can't be read or replaced at this moment is something else (:class:`PlaylistWait`):
another program has it open, or its library folder is away. Were it left alone, its lines would be
lost for good, since the song is back then and has no second Undo. So the whole Undo waits.

The journal's entry of an Undo keeps the removal's own playlist changes, word for word: the
database accepts nothing else. What a partial Undo does instead stands beside them
(:meth:`PlaylistUndo.document`) and is part of the evidence that the database checks before any
playlist is replaced (:func:`undo_swaps`).
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal

from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.filesystem_safety import open_for_change
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import (
    _playlists_from_document,
    _require_exact_dict,
    _require_text,
)
from beatneat.application.playlist_catch_up import catch_up_steps
from beatneat.application.playlist_file_transactions import (
    PlaylistSwap,
    playlist_backup,
    playlist_swaps_from_evidence,
    recorded_replacement,
    require_playlist_backup,
)
from beatneat.application.playlist_file_updates import (
    MAX_PLAYLIST_BYTES,
    PlaylistEdit,
    require_playlist_folders,
    require_playlist_roots,
)
from beatneat.application.playlists_left import (
    CHANGED_TOO,
    LEFT_REASONS,
    PLAYLIST_BUSY,
    PLAYLIST_FOLDER_AWAY,
    LeftCode,
    PlaylistLeft,
    worth_naming,
)
from beatneat.application.plex_nfo_planning import SidecarReadLimitError, read_sidecar_file
from beatneat.application.removal_playlists import (
    PlaylistRemovalSuccessor,
    require_no_pending_managed_playlist_edits,
)
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.newer_playlist_changes import (
    PlaylistStep,
    playlist_steps,
    unknown_version,
    utc,
)
from beatneat.db.repositories import RootRepository
from beatneat.domain.playlist_files import playlist_path_key, put_song_back

type WaitCode = Literal[
    "playlist_busy", "playlist_read_only", "playlist_folder_away", "playlist_unfinished"
]
WAIT_REASONS: Final[Mapping[WaitCode, str]] = {
    "playlist_busy": PLAYLIST_BUSY,
    "playlist_read_only": 'The playlist "{path}" is read-only. Allow changes and try again.',
    "playlist_folder_away": PLAYLIST_FOLDER_AWAY,
    "playlist_unfinished": (
        'BeatNeat could not finish the playlist "{path}" because it was in use. It does that at '
        "its next start. Then try again."
    ),
}


@dataclass(frozen=True, slots=True)
class PlaylistWait:
    """A playlist that can't be read or replaced now, so an Undo of its songs has to wait."""

    path: Path
    code: WaitCode

    def document(self) -> dict[str, str]:
        message = WAIT_REASONS[self.code].format(path=self.path)
        return {"path": str(self.path), "code": self.code, "message": message}


class PlaylistUndoWaits(ValueError):
    """This Undo changed no playlist. It works once these can be opened: never a refusal that
    stands."""

    def __init__(self, *waits: PlaylistWait) -> None:
        self.waits = waits
        super().__init__(" ".join(each.document()["message"] for each in waits))


@dataclass(frozen=True, slots=True)
class PlaylistUndo:
    """How one Undo changes the playlists of its removal."""

    # Each playlist's change to take back: its ``original`` is the playlist after the Undo.
    edits: tuple[PlaylistEdit, ...] = ()
    # Also those among ``edits`` with the line beside its former neighbor (``playlist_placed``), and
    # those that another program saved since (``playlist_own_lines``).
    left: tuple[PlaylistLeft, ...] = ()
    # The playlists after the Undo, when one is not the copy that the removal itself saved.
    rebuilt: Mapping[Path, bytes] | None = None
    # The copy that the lines name now: the one that stayed, or the one that stayed for it when
    # it was removed later (None: the lines were taken out).
    successor: Mapping[str, object] | None = None

    @property
    def plain(self) -> bool:
        """Every playlist becomes the copy that the removal saved."""

        return self.rebuilt is None and not self.left

    def leaving(self, paths: Collection[str]) -> PlaylistUndo:
        """This Undo, when something else saved these playlists before it could change them."""

        taken = {edit.path for edit in self.edits if str(edit.path) in paths}
        return replace(
            self,
            edits=tuple(edit for edit in self.edits if edit.path not in taken),
            left=(
                *(each for each in self.left if each.path not in taken),
                *(
                    _changed(edit.path, Path(edit.entries[0].before), self.successor)
                    for edit in self.edits
                    if edit.path in taken
                ),
            ),
        )

    def left_documents(self) -> list[dict[str, str]]:
        """The playlists that a person has to know of."""

        return [each.document() for each in worth_naming(self.left)]

    def document(self) -> dict[str, object]:
        """What this Undo does, for the journal and its evidence, when it is not plain."""

        return {
            "edits": [edit.document() for edit in self.edits],
            "successor": None if self.successor is None else dict(self.successor),
            "left": [each.record() for each in self.left],
            "rebuilt": self.rebuilt is not None,
        }


def undo_edits(document: object) -> tuple[PlaylistEdit, ...]:
    """The changes that a partial Undo takes back, from its document."""

    fields = _require_exact_dict(document, {"edits", "successor", "left", "rebuilt"})
    return _playlists_from_document(fields["edits"])


def undo_swaps(
    removal: tuple[PlaylistEdit, ...], source: Path, value: object, *, operation_id: str
) -> tuple[PlaylistSwap, ...]:
    """The staged playlists of a partial Undo, when its evidence is bound to the removal.

    Each playlist of the removal is named once: changed, or left as it is. A changed one is in
    the same place, and every line of it names exactly the removed file and the copy that stays
    now. The stages are bound to these changes as those of any other Undo."""

    evidence = _require_exact_dict(value, {"operation_id", "files", "undo"})
    fields = _require_exact_dict(evidence["undo"], {"edits", "successor", "left", "rebuilt"})
    edits, left = undo_edits(fields), fields["left"]
    successor = fields["successor"]
    target = None if successor is None else PlaylistRemovalSuccessor.from_document(successor).path
    if not isinstance(left, list) or type(fields["rebuilt"]) is not bool:
        raise ValueError("The partial playlist Undo is invalid.")
    said = [_require_exact_dict(each, {"path", "code"}) for each in left]
    stays = [each for each in said if each["code"] not in CHANGED_TOO]
    placed = {each["path"] for each in said if each["code"] in CHANGED_TOO}
    planned = {edit.path: edit for edit in removal}
    if (
        sorted(map(str, planned))
        != sorted(
            [*(str(edit.path) for edit in edits), *(_require_text(each["path"]) for each in stays)]
        )
        or any(each["code"] not in LEFT_REASONS for each in stays)
        or not placed <= ({str(edit.path) for edit in edits} if fields["rebuilt"] else set())
        or target == source
        or any(
            (edit.library_root, edit.kodi)
            != (planned[edit.path].library_root, planned[edit.path].kodi)
            or edit.shared
            or not all(edit.matches_change(entry, source, target) for entry in edit.entries)
            for edit in edits
        )
        # A playlist that was not built anew becomes the copy that the removal saved.
        or (not fields["rebuilt"] and any(edit != planned[edit.path] for edit in edits))
    ):
        raise ValueError("The partial playlist Undo is not bound to its removal.")
    staged = {"operation_id": evidence["operation_id"], "files": evidence["files"]}
    if not edits:
        if staged != {"operation_id": operation_id, "files": []}:
            raise ValueError("The partial playlist Undo is not bound to its removal.")
        return ()
    return playlist_swaps_from_evidence(edits, staged, undo=True, operation_id=operation_id)


# What the lines of a file name after a change: the proof of the copy that stayed, another place,
# or nothing.
type _Target = Mapping[str, object] | Path | None
type _Step = _Change | PlaylistStep


class _Left(Exception):
    def __init__(self, code: LeftCode) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class _Change:
    """One removal's change of a playlist, or its Undo."""

    change: str
    undo: bool
    edit: PlaylistEdit
    source: Path
    successor: Mapping[str, object] | None
    # Where the removal saved the playlist as it was.
    folder: Path
    at: datetime = datetime.min

    @property
    def songs(self) -> Mapping[Path, _Target]:
        return {self.source: self.successor}

    @property
    def before(self) -> tuple[int, str]:
        return _content(self.edit, updated=self.undo)

    @property
    def after(self) -> tuple[int, str]:
        return _content(self.edit, updated=not self.undo)

    @property
    def copy(self) -> Path:
        from beatneat.platform_paths import managed_path

        return managed_path(playlist_backup(self.folder, self.edit))

    def plain(self) -> PlaylistStep:
        """The same as a step among BeatNeat's other changes."""

        songs = {self.source: _path(self.successor)}
        path = self.edit.path
        return PlaylistStep(self.change, self.undo, self.at, path, self.before, self.after, songs)

    def saved(self) -> bytes:
        return require_playlist_backup(self.edit, self.copy)


@dataclass(frozen=True, slots=True)
class _Found:
    """A change to take back, and the playlist after that."""

    change: _Change
    data: bytes
    rebuilt: bool = False
    # A refused substitution carries today's bytes for preview and never enters the write plan.
    left: PlaylistLeft | None = None
    # Whether nobody can tell that the line is at its former place.
    beside: bool = False
    # Whether another program saved the playlist since.
    elsewhere: bool = False

    @property
    def said(self) -> tuple[PlaylistLeft, ...]:
        if self.left is not None:
            return (self.left,)
        path = self.change.edit.path
        if self.beside:
            return (PlaylistLeft(path, "playlist_placed"),)
        return (PlaylistLeft(path, "playlist_own_lines"),) if self.elsewhere else ()


def _content(edit: PlaylistEdit, *, updated: bool) -> tuple[int, str]:
    if updated:
        return edit.updated_size, edit.updated_sha256
    return edit.original.identity.size_bytes, edit.original.identity.sha256_hex


def _identity(data: bytes) -> tuple[int, str]:
    return len(data), hashlib.sha256(data).hexdigest()


def _changes_of(event: DuplicateRecoveryEvent) -> list[_Change]:
    details: Any = event.payload.get("details")
    undo = event.transaction_kind == "duplicate_restore"
    partial = details.get("playlist_undo") if undo else None
    try:
        removal = str(details["parent_operation_id"]) if undo else event.operation_id
        return [
            _Change(
                removal,
                undo,
                edit,
                Path(str(event.payload["source_path"])),
                details.get("playlist_successor"),
                Path(details["recovery_path"]).parent,
                utc(event.occurred_at),
            )
            for edit in (
                _playlists_from_document(details["playlist_edits"])
                if partial is None
                else undo_edits(partial)
            )
        ]
    except (KeyError, TypeError, ValueError):
        return []  # then no unbroken way leads through this entry


def removal_steps(factory: SessionFactory) -> dict[Path, list[_Change]]:
    """What every finished removal and its Undo made of each playlist, the earliest first."""

    steps: dict[Path, list[_Change]] = {}
    for event in DuplicateRecoveryEventStore(factory).playlist_changes():
        for change in _changes_of(event):
            steps.setdefault(change.edit.path, []).append(change)
    return steps


def _standing(steps: Iterable[_Step]) -> list[_Step]:
    """The changes that were not undone, the earliest first. The Undo of one from before the first
    step is a change of its own."""

    standing: dict[str, _Step] = {}
    for step in steps:
        if not step.undo:
            standing[step.change] = step
        elif standing.pop(step.change, None) is None and isinstance(step, PlaylistStep):
            back = {place: song for song, place in step.songs.items() if place is not None}
            standing[f"Undo of {step.change}"] = replace(step, undo=False, songs=back)
    return list(standing.values())


def _targets(standing: Sequence[_Step]) -> list[dict[Path, _Target]]:
    """For each of these changes, what the lines of its files name after all of them: a copy that
    stayed then, or a new place, can be gone by a later one."""

    named: list[dict[Path, _Target]] = []
    later: dict[str, _Target] = {}
    for step in reversed(standing):
        songs: dict[Path, _Target] = {}
        for source, target in step.songs.items():
            place = _path(target)
            songs[source] = target if place is None else later.get(normalize_path(place), target)
        later.update((normalize_path(source), target) for source, target in songs.items())
        named.append(songs)
    return named[::-1]


def _path(target: _Target) -> Path | None:
    return Path(str(target["path"])) if isinstance(target, Mapping) else target


def _song_keys(named: Sequence[dict[Path, _Target]]) -> dict[str, str | None]:
    keys: dict[str, str | None] = {}
    for songs in reversed(named):
        for source, target in songs.items():
            place = _path(target)
            keys[playlist_path_key(source)] = None if place is None else playlist_path_key(place)
    return keys


def _applied(edit: PlaylistEdit, data: bytes, standing: Sequence[_Step]) -> bytes:
    """The playlist after these changes."""

    changes: dict[Path, Path | None] = {}
    for songs in reversed(_targets(standing)):
        changes.update((source, _path(target)) for source, target in songs.items())
    rewrite = edit.rewrite(data, changes)
    return data if rewrite is None else rewrite.data


def _changed(path: Path, song: Path, successor: Mapping[str, object] | None) -> PlaylistLeft:
    if successor is None:
        return PlaylistLeft(path, "playlist_changed")
    kept = str(successor["path"])
    return PlaylistLeft(path, "playlist_changed", f'"{song}", "{kept}"', kept)


class RemovalPlaylistUndo:
    """Plans the Undos of one run, one after another. Nothing is written here."""

    def __init__(
        self, factory: SessionFactory, *, simulate: bool = False, leave: Iterable[Path] = ()
    ) -> None:
        """``simulate``: for a preview, each Undo follows the ones planned before it, and the
        caller asks once for all of them whether a playlist still waits for its recovery. Without
        it every playlist is read as it is on the disk now."""

        self._factory = factory
        self._simulate = simulate
        self._leave = set(leave)
        self._now: dict[Path, bytes] = {}
        self._journal: dict[Path, list[_Change]] | None = None
        self._others: dict[Path, list[PlaylistStep]] | None = None
        self._planned: dict[Path, list[_Change]] = {}

    def replanned(self) -> RemovalPlaylistUndo:
        """Discard predictions after a failed restore, retaining the whole-file refusals."""
        return RemovalPlaylistUndo(self._factory, leave=self._leave)

    def plan(self, operation_id: str, path: Path, details: Mapping[str, Any]) -> PlaylistUndo:
        """The Undo of the removal ``operation_id`` of the file ``path``. It waits
        (:class:`PlaylistUndoWaits`) for a playlist that can't be opened now, and while an earlier
        change of one still needs its recovery."""

        edits = _playlists_from_document(details.get("playlist_edits", []))
        if not self._simulate and (waits := self._unfinished(edits)):
            raise PlaylistUndoWaits(*waits)
        found: list[_Found] = []
        left: list[PlaylistLeft] = []
        folder = Path(str(details["recovery_path"])).parent
        named = details.get("playlist_successor")
        for edit in edits:
            own = _Change(operation_id, False, edit, path, named, folder)
            try:
                now = self._current(edit)
                if edit.path in self._leave:
                    raise _Left("playlist_changed")
                if _identity(now) == own.after and (saved := _saved(own)) is not None:
                    found.append(_Found(own, saved))
                else:
                    result = self._rebuild(own, now)
                    if result.left is not None:
                        left.append(result.left)
                    else:
                        found.append(result)
            except _Left as why:
                if why.code == "playlist_changed":
                    left.append(_changed(edit.path, path, named))
                else:
                    left.append(PlaylistLeft(edit.path, why.code))
        # One journal entry names one copy that stayed, for all its playlists.
        successor = next((each.change.successor for each in found if each.rebuilt), named)
        other = [each for each in found if each.change.successor != successor]
        left += [_changed(each.change.edit.path, path, named) for each in other]
        found = [each for each in found if each.change.successor == successor]
        left += [each for one in found for each in one.said]
        for each in found:
            playlist = each.change.edit.path
            self._now[playlist] = each.data
            self._planned.setdefault(playlist, []).append(replace(each.change, undo=True))
        return PlaylistUndo(
            tuple(each.change.edit for each in found),
            tuple(left),
            {each.change.edit.path: each.data for each in found}
            if any(each.rebuilt for each in found)
            else None,
            successor,
        )

    def waiting(self, edits: Iterable[PlaylistEdit]) -> tuple[PlaylistWait, ...]:
        """The playlists of a whole run that can't be read or replaced now, before any change."""

        groups: dict[Path, list[PlaylistEdit]] = {}
        for edit in edits:
            groups.setdefault(edit.path, []).append(edit)
        each_once = tuple(group[0] for group in groups.values())
        waits = list(self._unfinished(each_once))
        for edit in each_once:
            try:
                now = self._current(edit)
                group = groups[edit.path]
                if len(group) > 1 and any(e.entries[0].after for e in group):
                    self._check_group(edit.path, group, now)
            except _Left:
                continue
            except PlaylistUndoWaits as error:
                waits += [each for each in error.waits if each.path not in {w.path for w in waits}]
        return tuple(waits)

    def _check_group(self, path: Path, group: list[PlaylistEdit], now: bytes) -> None:
        """Check every substitution against the same outside save before the first Undo.

        Individual removals have separate journals. An ambiguous one must also stop its
        siblings from changing this playlist, regardless of the order of the restores.
        """
        current = _identity(now)
        known = {step.change for step in self._way_to(path, current, every=True)}
        by_hash = {step.after: step for step in self._journaled(path) if not step.undo}
        for edit in group:
            if not edit.entries[0].after:
                continue
            own = by_hash.get(_content(edit, updated=True))
            if own is None or own.edit != edit:
                self._leave.add(path)
                return
            if (
                own.change not in known
                and own.after != current
                and self._recorded(own, now) is None
            ):
                self._leave.add(path)
                return

    def _unfinished(self, edits: tuple[PlaylistEdit, ...]) -> tuple[PlaylistWait, ...]:
        try:
            require_no_pending_managed_playlist_edits(edits, self._factory)
        except CompanionFileError:
            own = [each for each in edits if len(edits) == 1 or self._unfinished((each,))]
            return tuple(PlaylistWait(each.path, "playlist_unfinished") for each in own or edits)
        return ()

    def _current(self, edit: PlaylistEdit) -> bytes:
        """The playlist as it is now. It is left alone only when it is gone or its folder was
        taken out of the Library. One that can't be opened now has to be waited for."""

        if self._simulate and edit.path in self._now:
            return self._now[edit.path]
        try:
            require_playlist_folders((edit,), self._factory, away=True)
        except MetadataMutationError as error:
            raise _Left("playlist_out_of_reach") from error
        try:
            require_playlist_folders((edit,), self._factory)
            if not edit.library_root.is_dir():
                raise FileNotFoundError(edit.library_root)
        except (MetadataMutationError, OSError) as error:
            raise PlaylistUndoWaits(PlaylistWait(edit.path, "playlist_folder_away")) from error
        try:
            if not path_present(edit.path):
                raise _Left("playlist_missing")
            mode = edit.path.lstat().st_mode
            if not stat.S_ISREG(mode):
                raise _Left("playlist_changed")
            require_playlist_roots((edit,), self._factory)
            # Windows can grant DELETE access but refuse retirement of a read-only file.
            if not mode & stat.S_IWRITE:
                raise PlaylistUndoWaits(PlaylistWait(edit.path, "playlist_read_only"))
            data = read_sidecar_file(edit.path, maximum_bytes=MAX_PLAYLIST_BYTES)[1]
            # Also when it can be read, another program can keep it from being replaced.
            os.close(open_for_change(edit.path, delete=True, share_delete=True))
        except PlaylistUndoWaits:
            raise
        except (CompanionFileError, MetadataMutationError, OSError, ValueError) as error:
            # A link in its place, or data that another program keeps with it, stays: a change.
            stays = isinstance(error, SidecarReadLimitError | MetadataMutationError)
            if stays and not availability.unavailable(error):
                raise _Left("playlist_changed") from error
            raise PlaylistUndoWaits(PlaylistWait(edit.path, "playlist_busy")) from error
        if self._simulate:
            self._now[edit.path] = data
        return data

    def _rebuild(self, own: _Change, now: bytes) -> _Found:
        """A kept copy is still playable. Only recorded versions identify its original places."""

        try:
            return self._replayed(own, now)
        except _Left as why:
            if own.successor is not None:
                if why.code != "playlist_changed":
                    raise
                if (recorded := self._recorded(own, now)) is not None:
                    return recorded
                left = _changed(own.edit.path, own.source, own.successor)
                return _Found(own, now, left=left)
            if why.code not in ("playlist_changed", "playlist_copy_missing"):
                raise
            if (found := self._beside(own, now)) is None:
                raise
            return found

    def _since(self, own: _Change) -> tuple[_Change, list[_Step]] | None:
        """The exact removal from the journal, followed by the other changes in time order."""

        path = own.edit.path
        steps: list[_Step] = [*self._journaled(path), *self._other_steps(path)]
        steps.sort(key=lambda step: step.at)
        steps += self._planned.get(path, ())
        for at, step in enumerate(steps):
            if (
                isinstance(step, _Change)
                and not step.undo
                and step.change == own.change
                and step.edit == own.edit
            ):
                return step, steps[at + 1 :]
        return None

    def _recorded(self, own: _Change, now: bytes) -> _Found | None:
        """A catch-up or repair can change other lines without a replayable song map.

        Use the original positions only when the receipts bridge every hash and no song
        was taken out or reinserted. A change in line numbering needs full replay.
        """

        if (history := self._since(own)) is None:
            return None
        step, later = history
        if any(isinstance(item, _Change) and item.successor is None for item in later):
            return None
        if self._saved_elsewhere(step, later, now):
            return None
        kept = _path(own.successor)
        if kept is None or (saved := _saved(own)) is None:
            return None
        data = recorded_replacement(own.edit, now, saved, (kept, own.source))
        if data == now:
            return None
        try:
            return _taken_back(own, own.successor, data, now)
        except (_Left, ValueError):
            return None

    def _beside(self, own: _Change, now: bytes) -> _Found | None:
        """Only a line taken out entirely can go beside a former neighbor."""

        if (history := self._since(own)) is None or (saved := _saved(own)) is None:
            return None
        step, later = history
        standing = [own, *_standing(later)]
        named = _targets(standing)
        keys = _song_keys(named)
        if own.edit.rewrite(now, {own.source: None}) is not None:
            raise _Left("playlist_not_needed")
        try:
            put = put_song_back(
                own.edit.path,
                now,
                saved,
                own.source,
                lambda key: keys.get(key, key),
                form=own.edit.kodi,
            )
            if put is None:
                return None
            return replace(
                _taken_back(own, None, put[0], now),
                beside=not put[1],
                elsewhere=self._saved_elsewhere(step, later, now),
            )
        except (_Left, ValueError):  # a line that can't be written in the playlist's form
            return None

    def _saved_elsewhere(self, own: _Change, later: list[_Step], now: bytes) -> bool:
        """Whether another program saved the playlist since the removal: BeatNeat's ``later``
        changes don't lead from what it left to ``now``."""

        written, holds = own.after[1], _identity(now)[1]
        if unknown_version(later, written, holds) is None:
            return False
        first = own.at if own.at != datetime.min else min((e.at for e in later), default=own.at)
        repairs = [e for e in catch_up_steps(self._factory, own.edit.path) if e.at > first]
        every = sorted([*later, *repairs], key=lambda step: step.at)
        return unknown_version(every, written, holds) is not None

    def _replayed(self, own: _Change, now: bytes) -> _Found:
        for every in (False, True):
            way = self._way_to(own.edit.path, _identity(now), every=every)
            at = next(
                (
                    n
                    for n, each in enumerate(way)
                    if isinstance(each, _Change)
                    and not each.undo
                    and each.change == own.change
                    and each.edit == own.edit
                ),
                None,
            )
            if at is not None:
                break
        else:
            raise _Left("playlist_changed")
        if own.change not in {each.change for each in _standing(way[at:])}:
            raise _Left("playlist_not_needed")
        saved, standing = _start(way, at)
        rest = [each for each in standing if each.change != own.change]
        named = _targets(standing)[[each.change for each in standing].index(own.change)]
        successor = self._proof(own, named[own.source])
        try:
            data = _applied(own.edit, saved, rest)
            if data == now:
                raise _Left("playlist_not_needed")
            return _taken_back(own, successor, data, now)
        except ValueError as error:  # also a line that can't be written in the playlist's form
            raise _Left("playlist_changed") from error

    def _proof(self, own: _Change, target: _Target) -> Mapping[str, object] | None:
        """The copy that stayed for this removal, in the place that it has now."""

        if not isinstance(target, Path):
            return target
        with self._factory() as session:
            roots = [root.path for root in RootRepository(session).list_roots()]
        root = next((root for root in roots if target.is_relative_to(root)), None)
        if root is None or own.successor is None:
            raise _Left("playlist_out_of_reach")
        return {**own.successor, "path": str(target), "library_root": str(root)}

    def _way_to(self, path: Path, now: tuple[int, str], *, every: bool) -> list[_Step]:
        """The changes that lead to the playlist as it is now, without a gap, the first ahead.
        ``every``: with those that are no removals. One that left this playlist alone is no step."""

        way: list[_Step] = []
        steps: list[_Step] = [*self._journaled(path)]
        if every:
            steps += self._other_steps(path)
            steps.sort(key=lambda step: step.at)
        for step in reversed([*steps, *self._planned.get(path, ())]):
            if step.after == now:
                way.append(step)
                now = step.before
        return way[::-1]

    def _other_steps(self, path: Path) -> list[PlaylistStep]:
        if self._others is None:
            first = [steps[0].at for steps in (self._journal or {}).values()]
            self._others = playlist_steps(self._factory, min(first, default=datetime.min))
        return self._others.get(path, [])

    def _journaled(self, path: Path) -> list[_Change]:
        if self._journal is None:
            self._journal = removal_steps(self._factory)
            # An Undo planned here and carried out since is in the journal by now.
            for planned_path, planned in self._planned.items():
                done = {each.change for each in self._journal.get(planned_path, ()) if each.undo}
                planned[:] = [each for each in planned if each.change not in done]
        return self._journal.get(path, [])


def _taken_back(
    own: _Change, successor: Mapping[str, object] | None, data: bytes, now: bytes
) -> _Found:
    """``data`` as the playlist after this Undo: the removal has to give exactly ``now`` again."""

    change = own.edit.rewrite(data, {own.source: _path(successor)})
    if change is None or change.data != now:
        raise _Left("playlist_changed")
    size, digest = _identity(data)
    original = own.edit.original
    identity = replace(original.identity, size_bytes=size, sha256_hex=digest)
    effective = PlaylistEdit(
        own.edit.library_root,
        replace(original, identity=identity),
        *_identity(now),
        change.entries,
        kodi=own.edit.kodi,
    )
    return _Found(replace(own, edit=effective, successor=successor), data, rebuilt=True)


def _saved(change: _Change) -> bytes | None:
    """The playlist as this removal saved it. None: that copy is gone or damaged."""

    try:
        return change.saved()
    except (CompanionFileError, MetadataMutationError, OSError, ValueError) as error:
        if availability.unavailable(error) and os.path.lexists(change.copy):
            raise PlaylistUndoWaits(PlaylistWait(change.edit.path, "playlist_busy")) from error
        return None


def _start(way: Sequence[_Step], at: int) -> tuple[bytes, list[_Step]]:
    """A saved copy to build on, and the changes from there that still stand. It is this
    removal's own one, unless an earlier removal was undone since: then that one's."""

    for start in range(at, -1, -1):
        part = way[start:]
        first, made = part[0], {each.change for each in part if not each.undo}
        if first.undo or any(e.change not in made for e in part if isinstance(e, _Change)):
            continue
        if isinstance(first, _Change) and (saved := _saved(first)) is not None:
            return saved, _standing(part)
    raise _Left("playlist_copy_missing")
