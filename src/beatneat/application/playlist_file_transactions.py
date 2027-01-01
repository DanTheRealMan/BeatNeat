"""Replace a playlist under its parent's durable, exact write or Undo receipt."""

from __future__ import annotations

import hashlib
import re
import stat
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

from beatneat import platform_paths
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.filename_rename import FilenameRenameError, _publish_without_replace
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.mutation_plan import MutationManifest, _require_exact_dict
from beatneat.application.playlist_file_updates import (
    MAX_PLAYLIST_BYTES,
    PlaylistEdit,
    playlist_replacement_data,
    require_playlist_original,
)
from beatneat.application.playlist_index import playlist_written
from beatneat.application.playlist_turns import only_our_steps, playlist_step
from beatneat.application.playlist_versions import keep_version, settle_version
from beatneat.application.playlists_left import (
    PLAYLIST_BUSY,
    PLAYLIST_FOLDER_AWAY,
    LeftCode,
    PlaylistLeft,
    playlists_left_from,
)
from beatneat.application.plex_nfo_planning import (
    NfoFileSnapshot,
    SidecarReadLimitError,
    read_sidecar_file,
)
from beatneat.application.plex_nfo_transactions import _discard_exact_stage, _retire, _write_new
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.domain.playlist_files import (
    PlaylistEntryChange,
    PlaylistFormatError,
    replace_playlist_lines,
    require_changed_playlist,
)
from beatneat.writing_authority import changes_files

_FILE_ERRORS = (CompanionFileError, FilenameRenameError, MetadataMutationError, OSError, ValueError)
PLAYLIST_SWAP_EVIDENCE = "playlist_swaps"
# Seconds before each try to remove a prepared copy.
_HELD_PAUSES = (0.0, 0.1, 0.3)
# 0.8.64 (review fix): the check a write that holds the writer lease for its whole run (a
# playlist catch-up and its Undo) makes just before each retirement and publication here; it
# raises when another program took over writing, so nothing more is touched.
_FENCE: ContextVar[Callable[[], None] | None] = ContextVar("playlist_fence", default=None)


@contextmanager
def fenced(check: Callable[[], None]) -> Iterator[None]:
    """0.8.64 (review fix): run the playlist replacements inside with ``check`` called just
    before each retirement and each publication (it raises to stop before the file)."""

    token = _FENCE.set(check)
    try:
        yield
    finally:
        _FENCE.reset(token)


def check_fence() -> None:
    """0.8.64 (review fix): the check of :func:`fenced`, when there is one."""

    check = _FENCE.get()
    if check is not None:
        check()


def current_fence() -> Callable[[], None] | None:
    """0.8.64 (review fix): the check of :func:`fenced` in this context (None: there is none,
    for example in another thread)."""

    return _FENCE.get()


class PlaylistPublicationUnconfirmed(CompanionFileError):
    """0.8.64 (review fix): the staged bytes were published, but the file now at the playlist's
    path can't be proven to be the staged one (a file system that gives a renamed file another
    ID). ``published``: that file as it was read."""

    def __init__(self, published: NfoFileSnapshot) -> None:
        super().__init__("The published playlist's file couldn't be confirmed.")
        self.published = published


@dataclass(frozen=True, slots=True)
class PlaylistSwap:
    """A before object, a staged destination and an independently verified rollback stage.

    ``own_lines`` (0.9.10): an Undo that puts back only its own lines of a playlist that BeatNeat
    changed again since (:func:`undo_own_lines`). ``kept``: another program had saved that playlist,
    and this folder has its version from before the Undo (``application/playlist_versions``)."""

    edit: PlaylistEdit
    before: NfoFileSnapshot
    staged: NfoFileSnapshot
    rollback: NfoFileSnapshot
    own_lines: bool = False
    kept: Path | None = None

    def document(self) -> dict[str, object]:
        return {
            "before": self.before.document(),
            "staged": self.staged.document(),
            "rollback": self.rollback.document(),
            **({"own_lines": True} if self.own_lines else {}),
            **({"kept": str(self.kept)} if self.kept else {}),
        }

    @classmethod
    def from_document(
        cls, edit: PlaylistEdit, operation_id: str, value: object, *, undo: bool
    ) -> PlaylistSwap:
        own_lines = isinstance(value, dict) and value.get("own_lines") is True
        kept = value.get("kept") if isinstance(value, dict) else None
        also = (("own_lines",) if own_lines else ()) + (("kept",) if kept else ())
        proof = _require_exact_dict(value, {"before", "staged", "rollback", *also})
        swap = cls(
            edit,
            NfoFileSnapshot.from_document(proof["before"]),
            NfoFileSnapshot.from_document(proof["staged"]),
            NfoFileSnapshot.from_document(proof["rollback"]),
            own_lines,
            Path(kept) if isinstance(kept, str) else None,
        )
        swap.require_bound(operation_id, undo=undo)
        return swap

    def require_bound(self, operation_id: str, *, undo: bool) -> None:
        original = _content(self.edit.original)
        updated = self.edit.updated_size, self.edit.updated_sha256
        before, after = (updated, original) if undo else (original, updated)
        if self.own_lines and (not undo or _content(self.before) == updated):
            raise ValueError("The exact staged playlist evidence is not bound to its plan.")
        if self.kept is not None and not (
            undo
            and self.kept.is_absolute()
            and self.kept.parent.name == "playlist-catch-up"
            and re.fullmatch(r"[0-9a-f]{32}", self.kept.name)
        ):
            raise ValueError("The kept version of the playlist is not bound to its Undo.")
        if undo and (self.edit.shared or self.own_lines) and _content(self.before) != updated:
            # 0.9.8: an Undo that puts back only its own lines of a playlist that other albums
            # of the same whole-library Rename (0.9.10: later changes of BeatNeat) changed
            # since: it stages the playlist as it is with those lines put back, which changes its
            # size exactly as its change did. Recovery checks the staged bytes before it
            # publishes them. A song that was restored since can have some of the lines again.
            before = _content(self.before)
            after = before[0] - (updated[0] - original[0]), _content(self.staged)[1]
            if self.own_lines:
                after = _content(self.staged)
            if after[1] == before[1]:
                raise ValueError("The exact staged playlist evidence is not bound to its plan.")
        if (
            self.before.identity.path != self.edit.path
            or (not undo and self.before != self.edit.original)
            or self.staged.identity.path != playlist_stage(self.edit, operation_id, "next")
            or self.rollback.identity.path != playlist_stage(self.edit, operation_id, "prior")
            or _content(self.before) != before
            or _content(self.staged) != after
            or _content(self.rollback) != before
            or any(
                snapshot.inode <= 0 or snapshot.device < 0
                for snapshot in (self.before, self.staged, self.rollback)
            )
        ):
            raise ValueError("The exact staged playlist evidence is not bound to its plan.")


class PlaylistChanged(CompanionFileError):
    """0.9.10: something else saved, moved or replaced a playlist since BeatNeat wrote it. An Undo
    leaves that one as it is. A playlist that can't be read now is no such one."""

    def __init__(self, edit: PlaylistEdit, code: LeftCode = "playlist_changed") -> None:
        super().__init__(
            f'Undo refused because an updated playlist has changed: "{edit.path.name}".'
        )
        self.code = code


class PlaylistSwaps(tuple[PlaylistSwap, ...]):
    """The prepared playlists of one change. ``edits``: all that it plans, in its order; ``left``
    (0.9.10): the ones of them that an Undo leaves as they are, so nothing is prepared for them."""

    edits: tuple[PlaylistEdit, ...] = ()
    left: tuple[PlaylistLeft, ...] = ()

    @classmethod
    def of(
        cls,
        swaps: Iterable[PlaylistSwap],
        edits: tuple[PlaylistEdit, ...],
        left: tuple[PlaylistLeft, ...] = (),
    ) -> PlaylistSwaps:
        made = cls(swaps)
        made.edits, made.left = edits, left
        return made

    @property
    def named(self) -> tuple[PlaylistLeft, ...]:
        """What an Undo says of its playlists: the ones that stay, and the ones that another
        program had saved, where only its own lines changed."""

        own = (PlaylistLeft(swap.edit.path, "playlist_own_lines") for swap in self if swap.kept)
        return (*self.left, *own)


class PlaylistUpdateBatch:
    """Follow the exact snapshot of each playlist through serial batch commits."""

    def __init__(
        self, edits: tuple[PlaylistEdit, ...], changes: Mapping[Path, Path | None]
    ) -> None:
        self._snapshots = {edit.path: edit.original for edit in edits}
        self._changes = {normalize_path(path): target for path, target in changes.items()}
        self._track_edits: dict[str, list[PlaylistEdit]] = {}
        for edit in edits:
            owners = {edit.source_key(entry) for entry in edit.entries}
            for owner in sorted(key for key in owners if key is not None):
                self._track_edits.setdefault(owner, []).append(edit)

    def affects(self, source: Path) -> bool:
        return normalize_path(source) in self._track_edits

    def member(self, source: Path) -> tuple[PlaylistEdit, ...]:
        key = normalize_path(source)
        candidates = self._track_edits.get(key)
        if not candidates:
            return ()
        changes = {source: self._changes[key]}
        member: list[PlaylistEdit] = []
        for candidate in candidates:
            snapshot, data = read_sidecar_file(candidate.path, maximum_bytes=MAX_PLAYLIST_BYTES)
            if not only_our_steps(candidate.path, self._snapshots[candidate.path], snapshot):
                raise CompanionFileError("A library playlist changed after preview.")
            self._snapshots[candidate.path] = snapshot  # 0.9.10: another change of BeatNeat's
            rewrite = candidate.rewrite(data, changes)
            reviewed = [
                (entry.before, entry.after)
                for entry in candidate.entries
                if candidate.source_key(entry) == key
            ]
            if (
                rewrite is None
                or [(entry.before, entry.after) for entry in rewrite.entries] != reviewed
            ):
                raise CompanionFileError("The exact playlist entries changed after preview.")
            member.append(
                PlaylistEdit(
                    candidate.library_root,
                    snapshot,
                    len(rewrite.data),
                    hashlib.sha256(rewrite.data).hexdigest(),
                    rewrite.entries,
                    kodi=candidate.kodi,
                )
            )
        return tuple(member)

    def committed(self, swaps: tuple[PlaylistSwap, ...]) -> None:
        for swap in swaps:
            if self._snapshots.get(swap.edit.path) != swap.before:
                raise CompanionFileError("The committed playlist is outside the exact batch plan.")
            self._snapshots[swap.edit.path] = _at(swap.staged, swap.edit.path)

    def snapshots(self) -> dict[Path, NfoFileSnapshot]:
        """0.9.10: what each playlist holds after the commits so far."""

        return dict(self._snapshots)

    def put_back(self, before: Mapping[Path, NfoFileSnapshot]) -> None:
        """0.9.10: follow the playlists that a verified restore returned to exactly the bytes of
        ``before``; one that holds anything else keeps its snapshot, so its next edit refuses."""

        for path, snapshot in before.items():
            if self._snapshots.get(path) == snapshot:
                continue
            now, _data = read_sidecar_file(path, maximum_bytes=MAX_PLAYLIST_BYTES)
            if _content(now) == _content(snapshot):
                self._snapshots[path] = now

    def went_on(self, swaps: Iterable[PlaylistSwap]) -> None:
        """0.9.10: take up the playlists as an earlier part of the same run left them.

        Every change of that part, every Undo of one and every change that a start took back wrote
        an exact file that is on record. A playlist that is still one of these files was changed by
        nobody else. Any other playlist stays refused, song by song (:meth:`member`)."""

        own: dict[Path, list[NfoFileSnapshot]] = {}
        for swap in swaps:
            path = swap.edit.path
            own.setdefault(path, []).extend((_at(swap.staged, path), _at(swap.rollback, path)))
        for path, states in own.items():
            with suppress(*_FILE_ERRORS):
                now = _current(path)
                if now is not None and now in states and path in self._snapshots:
                    self._snapshots[path] = now


def playlist_stage(edit: PlaylistEdit, operation_id: str, marker: str) -> Path:
    if re.fullmatch(r"[0-9a-f]{32}", operation_id) is None or marker not in {"next", "prior"}:
        raise ValueError("Invalid playlist stage identity.")
    return edit.path.parent / bounded_operation_name(
        stem=edit.path.stem,
        token=operation_id,
        marker=f"playlist-{marker}",
        suffix=f"{edit.path.suffix}.part",
        parent=edit.path.parent,
    )


def playlist_backup(recovery: Path, edit: PlaylistEdit) -> Path:
    key = hashlib.sha256(str(edit.path).encode()).hexdigest()
    return recovery / "playlists" / f"{key}{edit.path.suffix}"


def kept_playlist_backups(folder: Path, edits: Collection[PlaylistEdit]) -> bool:
    """0.9.9: whether ``folder`` holds nothing but the playlist backups an earlier try of the same
    plan made, each still exactly the playlist that plan read. Such a try that ended early must
    not stop the next one."""

    expected = {playlist_backup(folder.parent, edit): edit for edit in edits}
    if folder not in {path.parent for path in expected}:
        return False
    try:
        _assert_no_reparse_components(folder)
        for path in folder.iterdir():
            if path not in expected:
                return False
            require_playlist_backup(expected[path], path)
    except _FILE_ERRORS:
        return False
    return True


def playlist_swaps_document(
    swaps: tuple[PlaylistSwap, ...], operation_id: str
) -> dict[str, object]:
    left = swaps.left if isinstance(swaps, PlaylistSwaps) else ()
    return {
        "operation_id": operation_id,
        "files": [swap.document() for swap in swaps],
        **({"left": [each.record() for each in left]} if left else {}),
    }


def playlist_swaps_from_evidence(
    edits: tuple[PlaylistEdit, ...],
    value: object,
    *,
    undo: bool,
    operation_id: str | None = None,
    own_lines: bool = False,
) -> PlaylistSwaps:
    """0.9.10: the evidence of an Undo names each playlist of the plan once: prepared, or left.
    ``own_lines``: whether it may put back only its own lines of one (not a removal's, whose lines
    can be gone: ``application/removal_playlist_undo``)."""

    if not edits and value is None:
        return PlaylistSwaps()
    partial = undo and isinstance(value, dict) and "left" in value
    evidence = _require_exact_dict(
        value, {"operation_id", "files", "left"} if partial else {"operation_id", "files"}
    )
    operation = evidence["operation_id"]
    files = evidence["files"]
    left = playlists_left_from(evidence["left"]) if partial else ()
    stay = {each.path for each in left}
    prepared = tuple(edit for edit in edits if edit.path not in stay)
    if (
        not isinstance(operation, str)
        or (operation_id is not None and operation != operation_id)
        or not isinstance(files, list)
        or len(prepared) != len(files)
        or not edits
        or partial != bool(left)
        or len(stay) != len(left)
        or len(prepared) + len(left) != len(edits)
    ):
        raise ValueError("Invalid playlist journal evidence for this operation.")
    swaps = [
        PlaylistSwap.from_document(edit, operation, proof, undo=undo)
        for edit, proof in zip(prepared, files, strict=True)
    ]
    if not own_lines and any(swap.own_lines for swap in swaps):
        raise ValueError("Invalid playlist journal evidence for this operation.")
    return PlaylistSwaps.of(swaps, edits, left)


# The lines that others of one run have in a playlist. With ``newest=True`` it answers nothing, and
# refuses the Undo while the playlist is as a newer change of BeatNeat left it. With ``keep`` it
# only calls that (:func:`_kept_version`).
type SharedLines = Callable[..., Collection[PlaylistEntryChange]]
# The files of a Rename or an Apply that go at its Undo, each with the one that comes back.
type Songs = Mapping[Path, Path]


# What a journal calls with its library and with the time of the change that an Undo takes back.
type WithJournal = Callable[[SessionFactory, datetime], None]


def _nobody_else(
    *_edit: PlaylistEdit,
    newest: bool = False,
    copy: Path | None = None,
    keep: WithJournal | None = None,
) -> tuple[()]:
    return ()


def playlist_changes(manifest: MutationManifest) -> dict[Path, Path | None]:
    """The songs whose lines this change writes: its own, and those of its group that it carries."""

    return {
        manifest.source.path: manifest.target_path,
        **{move.source.path: move.target_path for move in manifest.playlist_departures},
    }


def prepare_review_playlist_swaps(
    manifest: MutationManifest,
    operation_id: str,
    *,
    undo: bool,
    shared_lines: SharedLines = _nobody_else,
) -> PlaylistSwaps:
    recovery = manifest.backup_path.parent
    if undo:
        recovery = platform_paths.managed_path(recovery)
    return prepare_playlist_swaps(
        manifest.playlist_edits,
        playlist_changes(manifest),
        recovery,
        operation_id,
        undo=undo,
        shared_lines=shared_lines,
        songs=manifest_songs(manifest),
    )


def manifest_songs(manifest: MutationManifest) -> Songs:
    return {
        manifest.target_path: manifest.source.path,
        **{move.target_path: move.source.path for move in manifest.playlist_departures},
    }


def prepare_playlist_swaps(
    edits: tuple[PlaylistEdit, ...],
    changes: Mapping[Path, Path | None],
    recovery: Path,
    operation_id: str,
    *,
    undo: bool,
    shared_lines: SharedLines = _nobody_else,
    own_lines: tuple[Path, Path] | None = None,
    songs: Songs | None = None,
) -> PlaylistSwaps:
    """``shared_lines`` (0.9.8): for an Undo, the others' lines in a shared playlist
    (:func:`undo_shared_playlist`). 0.9.10: an Undo leaves the playlists that something else
    changed since (:class:`PlaylistSwaps`). Asked for the ``newest`` change, ``shared_lines``
    refuses while it is one of BeatNeat (``db/newer_playlist_changes``). With ``own_lines``, the
    song's file that goes and the one that comes back, it puts back that song's lines then. So
    does the Undo of a Rename or an Apply with its ``songs``, once no newer change is left."""
    prepared: list[PlaylistSwap] = []
    left: list[PlaylistLeft] = []
    playlist: Path | None = None
    try:
        for edit in edits:
            playlist = edit.path
            backup = playlist_backup(recovery, edit)
            if undo:
                others = partial(shared_lines, edit)
                try:
                    prepared.append(
                        _prepare_undo(edit, operation_id, backup, others, own_lines, songs)
                    )
                except PlaylistChanged as change:
                    left.append(_left(edit, change, others))
                continue
            data = playlist_replacement_data(edit, changes)
            prepared.append(prepare_playlist_swap(edit, operation_id, data=data, backup=backup))
    except _FILE_ERRORS as exc:
        discard_prepared_playlist_swaps(tuple(prepared), operation_id)
        name = "" if playlist is None else f' "{playlist.name}"'
        error = MetadataMutationError(f"Could not prepare the update of the playlist{name}: {exc}")
        error.playlist = playlist  # 0.9.9: which one, so the others can still be changed
        raise error from exc
    return PlaylistSwaps.of(prepared, edits, tuple(left))


def undo_leaves_playlist(
    edit: PlaylistEdit,
    backup: Path,
    others: SharedLines = _nobody_else,
    songs: Songs | None = None,
) -> PlaylistLeft | None:
    """0.9.10: the check before an Undo writes anything, and for its preview. None: this playlist
    gets its lines back. Raises what :func:`prepare_playlist_swaps` would raise."""

    try:
        _undo_from_now(edit, backup, others, songs)
        require_playlist_backup(edit, backup)
        if not edit.shared and songs is None:
            require_written_playlist(edit)
    except PlaylistChanged as change:
        return _left(edit, change, others)
    return None


def _left(edit: PlaylistEdit, change: PlaylistChanged, others: SharedLines) -> PlaylistLeft:
    from beatneat.db.newer_playlist_changes import NewerPlaylistChange

    if change.code == "playlist_changed":
        try:
            others(newest=True)
        except NewerPlaylistChange as newer:
            # It was BeatNeat itself: that change is undone first, unless it was undone already.
            if not (newer.undone or newer.changed_elsewhere):
                raise
    return PlaylistLeft(edit.path, change.code).with_songs([edit])


def leave_changed_playlists(swaps: PlaylistSwaps, *, commit: bool = True) -> PlaylistSwaps:
    """0.9.10: an Undo's prepared playlists without the ones that something else saved since, which
    stay as they are. ``commit=False``: an Undo that is taken back again. Their prepared copies
    are still there (:func:`discard_prepared_playlist_swaps` of ``swaps`` removes them)."""

    left = list(swaps.left)
    ours: list[PlaylistSwap] = []
    for swap in swaps:
        if playlist_changed_elsewhere(swap):
            left.append(PlaylistLeft(swap.edit.path, "playlist_changed"))
        elif (
            not path_present(swap.edit.path)
            and not path_present((swap.staged if commit else swap.rollback).identity.path)
            and swap.edit.library_root.is_dir()  # a drive that went away says "missing", too
        ):
            # Its new version was already in its place: somebody took it away.
            left.append(PlaylistLeft(swap.edit.path, "playlist_missing"))
        else:
            ours.append(swap)
    return PlaylistSwaps.of(ours, swaps.edits, tuple(left))


def playlist_is_half_done(swap: PlaylistSwap) -> bool:
    """0.9.10: whether a change that stopped has this playlist in the middle: it was taken away and
    its new version waits beside its place, or it is written already while the change has not ended.
    Any other playlist holds what it held before, or what something else saved since: nothing about
    it is open. One that can't be read raises."""

    return _in_the_middle(swap.edit.path, swap.staged)


def _in_the_middle(path: Path, staged: NfoFileSnapshot) -> bool:
    current = _current(path)
    if current is None:
        return path_present(staged.identity.path)
    return current == _at(staged, path)


def playlists_still_prepared(swaps: PlaylistSwaps) -> bool:
    """0.9.10: whether each of these playlists can still change with its recorded copies."""

    return all(
        playlist_is_half_done(swap)
        or (
            playlist_before_is_intact(swap)
            and playlist_stage_is_intact(swap.staged)
            and playlist_stage_is_intact(swap.rollback)
        )
        for swap in swaps
    )


def swap_holds_playlist(proof: Mapping[str, Any], wanted: Collection[str]) -> bool:
    """0.9.10: whether an Undo that failed has one of the ``wanted`` playlists (normalized paths) in
    the middle, by its recorded swap. One that can't be read now may be."""

    path = Path(proof["before"]["identity"]["path"])
    if normalize_path(path) not in wanted:
        return False
    try:
        return _in_the_middle(path, NfoFileSnapshot.from_document(proof["staged"]))
    except _FILE_ERRORS:
        return True


def discard_settled_swap(proof: Mapping[str, Any], operation_id: str) -> None:
    """0.9.10: remove what an Undo that ended without its song had prepared for a playlist, by its
    recorded swap. A playlist in the middle keeps its copies."""

    with suppress(*_FILE_ERRORS):
        stages = [NfoFileSnapshot.from_document(proof[name]) for name in ("staged", "rollback")]
        path = Path(proof["before"]["identity"]["path"])
        if any(path_present(stage.identity.path) for stage in stages) and not _in_the_middle(
            path, stages[0]
        ):
            if proof.get("kept"):
                settle_version(Path(proof["kept"]), *stages)
            _discard_stages(stages, operation_id)


def discard_settled_copies(swaps: PlaylistSwaps, operation_id: str) -> None:
    for swap in swaps:
        discard_settled_swap(swap.document(), operation_id)


def prepare_undo_again(
    edits: tuple[PlaylistEdit, ...],
    earlier: PlaylistSwaps,
    recovery: Path,
    operation_id: str,
    *,
    shared_lines: SharedLines,
    own_lines: tuple[Path, Path],
) -> PlaylistSwaps:
    """0.9.10: the playlists of an Undo that is tried again. Only one that the ``earlier`` try has
    in the middle goes on with its copies. The others may have changed since, so they are prepared
    anew, and what was prepared for them goes away. What something else saved stays as it is."""

    kept, again = clear_undo_copies(
        edits, earlier, recovery, operation_id, shared_lines=shared_lines, own_lines=own_lines
    )
    fresh = prepare_playlist_swaps(
        again,
        {},
        recovery,
        operation_id,
        undo=True,
        shared_lines=shared_lines,
        own_lines=own_lines,
    )
    order = {edit.path: number for number, edit in enumerate(edits)}
    return PlaylistSwaps.of(
        sorted((*kept, *fresh), key=lambda swap: order[swap.edit.path]),
        edits,
        (*kept.left, *fresh.left),
    )


def clear_undo_copies(
    edits: tuple[PlaylistEdit, ...],
    earlier: PlaylistSwaps,
    recovery: Path,
    operation_id: str,
    *,
    shared_lines: SharedLines,
    own_lines: tuple[Path, Path],
) -> tuple[PlaylistSwaps, tuple[PlaylistEdit, ...]]:
    """0.9.10: remove what an Undo prepared, recorded in ``earlier`` or not. Returns the playlists
    that it has in the middle, which keep their copies, and the others. A file with the name of
    such a copy that this Undo did not write raises, and stays."""

    half = tuple(swap for swap in earlier if playlist_is_half_done(swap))
    kept = leave_changed_playlists(PlaylistSwaps.of(half, tuple(swap.edit for swap in half)))
    held = {swap.edit.path for swap in kept}
    discard_prepared_playlist_swaps(
        tuple(swap for swap in earlier if swap.edit.path not in held), operation_id
    )
    begun = {swap.edit.path for swap in half}
    again = tuple(edit for edit in edits if edit.path not in begun)
    for edit in again:
        _clear_unrecorded_undo(
            edit, operation_id, playlist_backup(recovery, edit), own_lines, shared_lines
        )
    return kept, again


def _clear_unrecorded_undo(
    edit: PlaylistEdit,
    operation_id: str,
    backup: Path,
    song: tuple[Path, Path],
    others: SharedLines,
) -> None:
    """0.9.10: remove the copies of an Undo that stopped before it could record them. Each holds
    what such an Undo writes there, or the start of it: the playlist as it is now, or as BeatNeat
    had written it then. Without such a copy nothing is read."""

    from beatneat.db.newer_playlist_changes import NewerPlaylistChange

    present = [
        (marker, stage)
        for marker in ("next", "prior")
        if path_present(stage := playlist_stage(edit, operation_id, marker))
    ]
    if not present:
        return
    gone, back = song
    original = require_playlist_backup(edit, backup)
    expected = {"next": [original], "prior": []}
    with suppress(*_FILE_ERRORS):
        written = edit.rewrite(original, {back: gone})
        if written is not None:
            expected["prior"].append(written.data)
        expected["prior"].append(_read_written(edit, MAX_PLAYLIST_BYTES)[1])
    prior = playlist_stage(edit, operation_id, "prior")
    if path_present(prior):
        try:
            others(edit, newest=True, copy=prior)
        except NewerPlaylistChange:
            expected["prior"].append(read_sidecar_file(prior, maximum_bytes=MAX_PLAYLIST_BYTES)[1])
    for whole in expected["prior"]:
        if (
            restored := _songs_lines_back(
                edit, whole, {gone: back}, original, partial(others, edit)
            )
        ) is not None:
            expected["next"].append(restored)
    for marker, stage in present:
        snapshot, held = read_sidecar_file(stage, maximum_bytes=MAX_PLAYLIST_BYTES)
        if not any(_begins(whole, held) for whole in expected[marker]):
            raise CompanionFileError(f'Check the prepared playlist copy at "{stage}".')
        _discard_exact_stage(snapshot, operation_id)


def publish_undo_playlists(swaps: PlaylistSwaps, operation_id: str) -> PlaylistSwaps:
    """0.9.10: put each playlist's lines back, except in one that something else saved since."""

    ours = leave_changed_playlists(swaps)
    for swap in ours:
        publish_playlist_swap(swap, operation_id)
    return ours


def confirm_undo_playlists(swaps: PlaylistSwaps) -> PlaylistSwaps:
    """0.9.10: before an Undo ends: every playlist that has its lines back is still that one."""

    ours = leave_changed_playlists(swaps)
    for swap in ours:
        require_playlist_publication(swap)
    return ours


def discard_prepared_playlist_swaps(swaps: tuple[PlaylistSwap, ...], operation_id: str) -> bool:
    """Remove the prepared copies, each on its own. False: another program still holds one. A
    scanner takes a new file for a moment only, so a held one is asked again."""

    for swap in swaps:
        if swap.kept is not None:
            settle_version(swap.kept, swap.staged, swap.rollback)
    return _discard_stages(
        [stage for swap in swaps for stage in (swap.staged, swap.rollback)], operation_id
    )


def _discard_stages(stages: Iterable[NfoFileSnapshot], operation_id: str) -> bool:
    for pause in _HELD_PAUSES:
        time.sleep(pause)
        stages = [stage for stage in stages if _is_held(stage, operation_id)]
        if not stages:
            break
    return not stages


def _is_held(stage: NfoFileSnapshot, operation_id: str) -> bool:
    from beatneat.application.recovery_availability import unavailable

    try:
        _discard_exact_stage(stage, operation_id)
    except _FILE_ERRORS as error:
        # An altered staging name is no longer owned. Leave it in place for review.
        return unavailable(error)
    return False


def settle_review_playlist_swaps(
    swaps: tuple[PlaylistSwap, ...], operation_id: str, *, commit: bool
) -> bool:
    try:
        for swap in swaps:
            align_playlist_swap(swap, operation_id, commit=commit)
    except _FILE_ERRORS as error:
        from beatneat.application.recovery_availability import check_read

        check_read(error)
        return False
    return True


def prepare_playlist_swap(
    edit: PlaylistEdit,
    operation_id: str,
    *,
    data: bytes,
    backup: Path,
    undo: bool = False,
    before: NfoFileSnapshot | None = None,
    on_staged: Callable[[NfoFileSnapshot], None] | None = None,
) -> PlaylistSwap:
    """Stage forward and rollback bytes after parent intent. The playlist stays unchanged.

    0.8.64 (review fix): an Undo's ``before`` is the exact object it approved: the playlist must
    still be that object (never another file with the same bytes). ``on_staged`` is told each
    stage's exact file as soon as it is made (a stage it can't record is removed again).

    0.9.11: every change of a playlist's lines passes here before the playlist is replaced. The
    new bytes, read as BeatNeat reads any playlist, must name every song that was meant."""
    staged_path = playlist_stage(edit, operation_id, "next")
    rollback_path = playlist_stage(edit, operation_id, "prior")
    original = _content(edit.original)
    updated = edit.updated_size, edit.updated_sha256
    if _bytes_identity(data) != (original if undo else updated):
        raise CompanionFileError("The exact playlist change must be previewed again.")

    prior_backup = (
        require_playlist_backup(edit, backup) if undo else require_playlist_original(edit)
    )
    previous_bytes = prior_backup
    if undo:
        before, previous_bytes = require_written_playlist(edit, exact=before)
    else:
        before = edit.original
        require_changed_playlist(
            edit.path, prior_backup, data, edit.entries, encoding=edit.encoding
        )
        _assert_no_reparse_components(backup)
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not path_present(backup):
            _write_new(backup, prior_backup)
    require_playlist_backup(edit, backup)

    staged: NfoFileSnapshot | None = None
    rollback: NfoFileSnapshot | None = None
    try:
        staged = _write_new(staged_path, data)
        if on_staged is not None:
            on_staged(staged)
        rollback = _write_new(rollback_path, previous_bytes)
        if on_staged is not None:
            on_staged(rollback)
    except _FILE_ERRORS:
        for made in (rollback, staged):
            if made is not None:
                _discard_exact_stage(made, operation_id)
        raise
    swap = PlaylistSwap(edit, before, staged, rollback)
    swap.require_bound(operation_id, undo=undo)
    return swap


def undo_shared_playlist(
    edit: PlaylistEdit, backup: Path, others: Callable[[], Collection[PlaylistEntryChange]]
) -> tuple[NfoFileSnapshot, bytes, bytes] | None:
    """0.9.8: how the Undo of a Rename changes a playlist it shares with other albums of a
    whole-library Rename (0.9.9: or a transaction with others of one Artist names run;
    ``edit.shared``).

    None: the playlist is still exactly as the change left it, and the Undo restores the
    verified backup as usual. Otherwise the playlist as it is now, its bytes, and those bytes
    with only this change's lines put back. ``others`` gives the lines of the others
    (:meth:`FilenameRenameEventStore.shared_playlist_lines`,
    :meth:`FileTransactionEventStore.shared_playlist_lines`), read only when the playlist
    differs: each may have its old or its new text. With them back at their old text, both the
    playlist and the backup must be the playlist the preview read (``edit.shared_base``);
    anything else refuses."""

    current, data = _read_written(edit, MAX_PLAYLIST_BYTES)
    if _content(current) == (edit.updated_size, edit.updated_sha256):
        return None
    restored = _shared_restore(edit, data, partial(require_playlist_backup, edit, backup), others)
    if edit.encoding is not None:
        # The letters of a run's first change. Read on its own, the playlist may have others.
        back = [PlaylistEntryChange(e.line, e.after or "", e.before) for e in edit.entries]
        try:
            require_changed_playlist(edit.path, data, restored, back, encoding=edit.encoding)
        except PlaylistFormatError as exc:
            raise PlaylistChanged(edit) from exc
    return current, data, restored


def _shared_restore(
    edit: PlaylistEdit,
    data: bytes,
    backup: Callable[[], bytes],
    others: Callable[[], Collection[PlaylistEntryChange]],
) -> bytes:
    """``data`` with this change's lines put back, once it is proven that nothing but this change
    and the ``others`` made it (see :func:`undo_shared_playlist`)."""

    if edit.shared_base is None:
        raise PlaylistChanged(edit)
    own = {entry.line for entry in edit.entries}
    texts: dict[int, tuple[set[str], str]] = {}
    for entry in others():
        allowed, before = texts.setdefault(entry.line, (set(), entry.before))
        if entry.line in own or before != entry.before:
            raise PlaylistChanged(edit)
        allowed.update((entry.before, entry.after or ""))
    lines = {line: (allowed, before) for line, (allowed, before) in texts.items()}
    backup_data = backup()
    try:
        restored = _own_lines_back(edit, data)
        for version in (restored, backup_data):
            before_all = replace_playlist_lines(edit.path, version, lines, encoding=edit.encoding)
            if _bytes_identity(before_all) != edit.shared_base:
                raise PlaylistChanged(edit)
    except PlaylistFormatError as exc:
        raise PlaylistChanged(edit) from exc
    return restored


def _is_shared_state(
    edit: PlaylistEdit,
    data: bytes,
    backup: Callable[[], bytes],
    others: Callable[[], Collection[PlaylistEntryChange]],
) -> bool:
    """Whether only this change and ``others`` made ``data`` out of the playlist they share."""

    try:
        _shared_restore(edit, data, backup, others)
    except CompanionFileError:
        return False
    return True


def _read_written(edit: PlaylistEdit, maximum_bytes: int) -> tuple[NfoFileSnapshot, bytes]:
    """The playlist as it is now. ``PlaylistChanged``: it is gone, or something that BeatNeat never
    wrote has its place. Any other error: it can't be read now, so the Undo has to wait."""

    from beatneat.application.recovery_availability import unavailable

    try:
        if not path_present(edit.path):
            if not edit.library_root.is_dir():
                raise CompanionFileError(PLAYLIST_FOLDER_AWAY.format(path=edit.path))
            raise PlaylistChanged(edit, "playlist_missing")
        if not stat.S_ISREG(edit.path.lstat().st_mode):
            raise PlaylistChanged(edit)
        return read_sidecar_file(edit.path, maximum_bytes=maximum_bytes)
    except _FILE_ERRORS as exc:
        if isinstance(exc, PlaylistChanged) or not edit.library_root.is_dir():
            raise
        if isinstance(exc, SidecarReadLimitError | MetadataMutationError) and not unavailable(exc):
            raise PlaylistChanged(edit) from exc
        raise CompanionFileError(PLAYLIST_BUSY.format(path=edit.path)) from exc


def _own_lines_back(edit: PlaylistEdit, data: bytes) -> bytes:
    """``data`` with this change's lines at their old text and every other byte as it is."""

    lines = {entry.line: ((entry.after or "",), entry.before) for entry in edit.entries}
    return replace_playlist_lines(edit.path, data, lines, encoding=edit.encoding)


def undo_own_lines(
    edit: PlaylistEdit, song: tuple[Path, Path] | Songs, others: SharedLines, saved: bytes
) -> tuple[NfoFileSnapshot, bytes, bytes] | None:
    """A replacement pair needs the recorded positions and an unbroken journal. A map
    of departing paths (move, rename or conversion) follows every occurrence instead.

    None means the verified backup is exact. Otherwise return the snapshot, current bytes
    and proposed bytes. Equal bytes mean leave the entire playlist alone.
    """

    from beatneat.db.newer_playlist_changes import NewerPlaylistChange, newer_order

    current, data = _read_written(edit, MAX_PLAYLIST_BYTES)
    if _content(current) == (edit.updated_size, edit.updated_sha256):
        return None
    if isinstance(song, tuple):
        if not _recorded_version(edit, _content(current)[1], others):
            return current, data, data
        return current, data, recorded_replacement(edit, data, saved, song)

    # Following a moved line is safe in an external edit, but would invalidate
    # the exact bytes needed to undo a later reorder by the Playlists page.
    def require_no_order(sessions: SessionFactory, since: datetime) -> None:
        if newer_order(sessions, edit.path, since, _content(current)[1]):
            raise NewerPlaylistChange(edit)

    others(keep=require_no_order)
    restored = _songs_lines_back(edit, data, song, saved, others)
    if restored is not None:
        return current, data, restored
    try:
        others(newest=True)
    except NewerPlaylistChange as newer:
        if newer.undone:  # a restored song has these lines again
            raise PlaylistChanged(edit, "playlist_not_needed") from newer
        if not newer.changed_elsewhere:
            raise
    raise PlaylistChanged(edit)


def _songs(song: tuple[Path, Path] | Songs) -> Songs:
    return {song[0]: song[1]} if isinstance(song, tuple) else song


def _recorded_version(edit: PlaylistEdit, digest: str, others: SharedLines) -> bool:
    from beatneat.db.newer_playlist_changes import saved_elsewhere

    known = False

    def check(sessions: SessionFactory, since: datetime) -> None:
        nonlocal known
        known = saved_elsewhere(sessions, edit.path, edit.updated_sha256, since, digest) is None

    others(keep=check)
    return known


def _matches_original(edit: PlaylistEdit, saved: bytes, songs: Songs) -> bool:
    """Bind the returning paths to the exact saved change, including each numbered line."""

    written = edit.rewrite(saved, {old: new for new, old in songs.items()})
    return (
        written is not None
        and written.entries == edit.entries
        and _bytes_identity(saved) == _content(edit.original)
        and _bytes_identity(written.data) == (edit.updated_size, edit.updated_sha256)
    )


def recorded_replacement(
    edit: PlaylistEdit, data: bytes, saved: bytes, song: tuple[Path, Path]
) -> bytes:
    """After the hash chain is proven, take back exactly the positions in the saved change."""

    try:
        if _matches_original(edit, saved, _songs(song)):
            return _own_lines_back(edit, data)
    except PlaylistFormatError:
        return data
    return data


def _songs_lines_back(
    edit: PlaylistEdit, data: bytes, songs: Songs, saved: bytes, others: SharedLines = _nobody_else
) -> bytes | None:
    """Every occurrence follows a departing file. Recover original spellings on known lines."""

    try:
        if not _matches_original(edit, saved, songs):
            return None
        rewrite = edit.rewrite(data, dict(songs))
        if rewrite is None:
            return None
        # Use original spellings if no intervening change shifted or added entries.
        if [(e.line, e.before) for e in rewrite.entries] == [
            (e.line, e.after) for e in edit.entries
        ] and _recorded_version(edit, _bytes_identity(data)[1], others):
            return _own_lines_back(edit, data)
        return rewrite.data
    except PlaylistFormatError:
        return None


def require_own_lines_stage(
    swap: PlaylistSwap, song: tuple[Path, Path] | Songs, recovery: Path, others: SharedLines
) -> None:
    """0.9.10: before a later start publishes such a playlist: the staged bytes are the playlist it
    replaces (its rollback copy) with exactly this song's lines put back."""

    if not swap.own_lines or _current(swap.edit.path) == _at(swap.staged, swap.edit.path):
        return
    rollback = swap.rollback.identity
    snapshot, data = read_sidecar_file(rollback.path, maximum_bytes=rollback.size_bytes)
    saved = require_playlist_backup(swap.edit, playlist_backup(recovery, swap.edit))
    expected = _songs_lines_back(swap.edit, data, _songs(song), saved, partial(others, swap.edit))
    if (
        snapshot != swap.rollback
        or expected is None
        or _bytes_identity(expected) != _content(swap.staged)
    ):
        raise CompanionFileError("The exact file changed during playlist update.")


def _undo_from_now(
    edit: PlaylistEdit,
    backup: Path,
    others: SharedLines,
    lines: tuple[Path, Path] | Songs | None,
) -> tuple[tuple[NfoFileSnapshot, bytes, bytes] | None, bool]:
    """What an Undo makes of a playlist that is not exactly as its change left it, and whether it
    finds its lines by the files they name (``lines``, :func:`undo_own_lines`) and not by their
    places among those of its run (:func:`undo_shared_playlist`)."""

    if edit.shared:
        try:
            return undo_shared_playlist(edit, backup, others), False
        except PlaylistChanged as change:
            if lines is None or change.code != "playlist_changed":
                raise
    if lines is None:
        return None, False
    saved = require_playlist_backup(edit, backup)
    # These transactions take the new path away, including a conversion's output.
    return undo_own_lines(edit, _songs(lines), others, saved), True


def _prepare_undo(
    edit: PlaylistEdit,
    operation_id: str,
    backup: Path,
    others: SharedLines,
    own_lines: tuple[Path, Path] | None = None,
    songs: Songs | None = None,
) -> PlaylistSwap:
    """Stage the Undo of a playlist, or (0.9.8) of this change's lines in a shared one, or (0.9.10)
    in one that BeatNeat changed again since. The playlist stays unchanged."""

    restore, only_own = _undo_from_now(edit, backup, others, own_lines or songs)
    if restore is None:
        data = require_playlist_backup(edit, backup)
        return prepare_playlist_swap(edit, operation_id, data=data, backup=backup, undo=True)
    current, data, restored = restore
    staged: NfoFileSnapshot | None = None
    rollback: NfoFileSnapshot | None = None
    try:
        staged = _write_new(playlist_stage(edit, operation_id, "next"), restored)
        rollback = _write_new(playlist_stage(edit, operation_id, "prior"), data)
        swap = PlaylistSwap(edit, current, staged, rollback, own_lines=only_own)
        if only_own:
            swap = replace(swap, kept=_kept_version(swap, backup, others))
        swap.require_bound(operation_id, undo=True)
    except _FILE_ERRORS:
        for made in (rollback, staged):
            if made is not None:
                _discard_exact_stage(made, operation_id)
        raise
    return swap


def require_shared_undo_stage(swap: PlaylistSwap) -> None:
    """0.9.8: before an interrupted Undo publishes a playlist in which it puts back only its own
    lines: the staged bytes must be the playlist it replaces (its rollback copy) with exactly
    those lines put back."""

    edit = swap.edit
    if (
        not edit.shared
        or swap.own_lines
        or _content(swap.before) == (edit.updated_size, edit.updated_sha256)
    ):
        return
    if _current(edit.path) == _at(swap.staged, edit.path):
        return
    changed = CompanionFileError("A playlist changed during filename recovery.")
    try:
        rollback = swap.rollback.identity
        snapshot, data = read_sidecar_file(rollback.path, maximum_bytes=rollback.size_bytes)
        expected = _own_lines_back(edit, data)
    except _FILE_ERRORS as exc:
        raise changed from exc
    if snapshot != swap.rollback or _bytes_identity(expected) != _content(swap.staged):
        raise changed


def clear_shared_undo_stages(
    edit: PlaylistEdit, operation_id: str, backup: Path, others: SharedLines, songs: Songs
) -> bool:
    """0.9.9: retire what an Undo had staged for a playlist that others changed, too, when it
    stopped before it recorded that. The playlist itself never changed, and only stages with
    exactly the bytes that Undo would write again are removed. False: the playlist is exactly as
    this change left it, so the usual rules hold and nothing was done."""

    restore = _undo_from_now(edit, backup, others, songs)[0]
    if restore is None:
        return False
    _current_snapshot, data, restored = restore
    for marker, expected in (("next", restored), ("prior", data)):
        stage = playlist_stage(edit, operation_id, marker)
        if not path_present(stage):
            continue
        snapshot, held = read_sidecar_file(stage, maximum_bytes=MAX_PLAYLIST_BYTES)
        if held != expected:
            raise CompanionFileError(f'Check the prepared playlist copy at "{stage}".')
        _discard_exact_stage(snapshot, operation_id)
    return True


def unrecorded_playlist_stages(
    edit: PlaylistEdit,
    operation_id: str,
    backup: Path,
    changes: Mapping[Path, Path | None],
    *,
    undo: bool,
    others: SharedLines = _nobody_else,
) -> tuple[NfoFileSnapshot, ...]:
    """0.9.9: the copies of a playlist that an Apply (or the Undo of one song) had prepared when
    the program ended before it recorded them, so its journal holds only the intent.

    Such a change never touched the playlist: publishing comes after two later records. A copy
    is its own when it has the name made of the operation's id and holds the bytes this change
    writes there: the playlist as it was or as it becomes, both made again from the verified
    backup. A copy cut off while it was written holds the start of them. Anything else raises.
    Read-only; without such a copy nothing is read.

    0.9.11: ``others`` as in :func:`undo_shared_playlist`. When another program has saved a playlist
    that an Undo shares with other changes, a whole copy proves the version the Undo read. Without
    one, nothing proves the copy that was cut off. It stays, and the Undo, which changed nothing,
    can still end."""

    present = [
        (marker, stage)
        for marker in ("next", "prior")
        if path_present(stage := playlist_stage(edit, operation_id, marker))
    ]
    if not present:
        return ()
    original = require_playlist_backup(edit, backup)
    rewrite = edit.rewrite(original, changes)
    if rewrite is None or _bytes_identity(rewrite.data) != (edit.updated_size, edit.updated_sha256):
        raise CompanionFileError("The exact playlist change must be previewed again.")
    expected = also = {"next": rewrite.data, "prior": original}
    if undo:
        expected = {"next": original, "prior": rewrite.data}
        also = expected
        # 0.9.10: one that something else changed since says nothing about these copies.
        with suppress(PlaylistChanged, PlaylistFormatError):
            now = _read_written(edit, MAX_PLAYLIST_BYTES)[1]
            if now != rewrite.data:  # others of the same run, or later changes, are in it
                songs = {new: old for old, new in changes.items() if new is not None}
                if (own := _songs_lines_back(edit, now, songs, original, others)) is not None:
                    also = {"next": own, "prior": now}
                if edit.shared:
                    if not _is_shared_state(edit, now, lambda: original, others):
                        before_save = _staged_version(edit, dict(present), original, others)
                        if before_save is None:
                            if also is expected:
                                return ()
                        else:
                            now = before_save
                    expected = {"next": _own_lines_back(edit, now), "prior": now}
    stages = []
    for marker, stage in present:
        snapshot, held = read_sidecar_file(stage, maximum_bytes=MAX_PLAYLIST_BYTES)
        if not any(_begins(each[marker], held) for each in (expected, also)):
            raise CompanionFileError(f'Check the prepared playlist copy at "{stage}".')
        stages.append(snapshot)
    return tuple(stages)


def _staged_version(
    edit: PlaylistEdit,
    present: dict[str, Path],
    original: bytes,
    others: Callable[[], Collection[PlaylistEntryChange]],
) -> bytes | None:
    """The shared playlist as an Undo read it, from a whole copy that Undo made of it: "prior" is
    that version, and "next" has the Undo's own lines back at their old text."""

    for marker, stage in reversed(present.items()):
        data = read_sidecar_file(stage, maximum_bytes=MAX_PLAYLIST_BYTES)[1]
        if marker == "next":
            lines = {entry.line: ((entry.before,), entry.after or "") for entry in edit.entries}
            try:
                data = replace_playlist_lines(edit.path, data, lines, encoding=edit.encoding)
            except PlaylistFormatError:
                continue
        if _is_shared_state(edit, data, lambda: original, others):
            return data
    return None


def _begins(whole: bytes, copy: bytes) -> bool:
    """Whether ``copy`` is ``whole`` or its start. A power cut can leave zeros for the rest."""

    return len(copy) <= len(whole) and whole.startswith(copy.rstrip(b"\0"))


def discard_unrecorded_stages(stages: tuple[NfoFileSnapshot, ...], operation_id: str) -> bool:
    """0.9.9: remove the copies :func:`unrecorded_playlist_stages` proved, each read again."""

    try:
        for stage in stages:
            _discard_exact_stage(stage, operation_id)
    except _FILE_ERRORS as error:
        from beatneat.application.recovery_availability import check_read

        check_read(error)
        return False
    return True


def require_playlist_backup(edit: PlaylistEdit, backup: Path) -> bytes:
    try:
        snapshot, data = read_sidecar_file(backup, maximum_bytes=edit.original.identity.size_bytes)
    except _FILE_ERRORS as exc:
        raise CompanionFileError("The verified playlist backup could not be read.") from exc
    if _content(snapshot) != _content(edit.original):
        raise CompanionFileError("The verified playlist backup has changed.")
    return data


def require_written_playlist(
    edit: PlaylistEdit, *, exact: NfoFileSnapshot | None = None
) -> tuple[NfoFileSnapshot, bytes]:
    """The updated playlist's object and bytes (0.8.64: ``exact``, the very object approved)."""

    snapshot, data = _read_written(edit, edit.updated_size)
    if _content(snapshot) != (edit.updated_size, edit.updated_sha256) or (
        exact is not None and snapshot != exact
    ):
        raise PlaylistChanged(edit)
    return snapshot, data


def _kept_version(swap: PlaylistSwap, backup: Path, others: SharedLines) -> Path | None:
    """What another program saved is kept before the Undo changes it. Where that isn't possible,
    the playlist stays as it is."""

    kept: list[Path] = []

    def keep(sessions: SessionFactory, since: datetime) -> None:
        folder = keep_version(sessions, since, swap, swap.edit.updated_sha256, backup.parent.parent)
        kept.extend(() if folder is None else (folder,))

    try:
        others(keep=keep)
    except _FILE_ERRORS as error:
        raise PlaylistChanged(swap.edit) from error
    return kept[0] if kept else None


def require_prepared_playlist_swap(swap: PlaylistSwap) -> None:
    _require_stage(swap.staged)
    _require_stage(swap.rollback)
    if not playlist_before_is_intact(swap):
        raise CompanionFileError("A library playlist changed before publication.")


@changes_files
def publish_playlist_swap(swap: PlaylistSwap, operation_id: str) -> None:
    """Retire exactly the reviewed object, then publish without replacing either pathname."""
    _require_stage(swap.staged)
    _require_stage(swap.rollback)
    check_fence()
    try:
        _retire(swap.before, operation_id)
    except _FILE_ERRORS as error:
        # 0.9.10: say what happened, not what the exact comparison stumbled over.
        changed = False
        with suppress(*_FILE_ERRORS):
            changed = playlist_changed_elsewhere(swap)
        if not changed:
            raise
        raise CompanionFileError("A library playlist changed before publication.") from error
    check_fence()
    _publish_and_verify(swap.staged, swap.edit.path)
    playlist_step(swap.edit.path, swap.before, _at(swap.staged, swap.edit.path))


def require_playlist_publication(swap: PlaylistSwap) -> None:
    if _current(swap.edit.path) != _at(swap.staged, swap.edit.path):
        raise CompanionFileError("A published playlist changed before the operation finished.")


def playlist_before_is_intact(swap: PlaylistSwap) -> bool:
    return _current(swap.edit.path) == swap.before


def playlist_was_never_published(swap: PlaylistSwap) -> bool:
    """0.9.9: for an Apply or Undo whose journal ends before the step that publishes playlists:
    whether the playlist holds neither side this change prepared. A person may have saved or
    removed it since; that is no reason to keep the song waiting. One that can't be read raises."""

    path = swap.edit.path
    return _current(path) not in (_at(swap.staged, path), _at(swap.rollback, path))


def playlist_changed_elsewhere(swap: PlaylistSwap) -> bool:
    """0.9.10: whether another program saved the playlist since: it is neither side of this change.
    An empty pathname is this change's own half-done step. One that can't be read raises."""

    path = swap.edit.path
    ours = (None, swap.before, _at(swap.staged, path), _at(swap.rollback, path))
    return _current(path) not in ours


@changes_files
def align_playlist_swap(swap: PlaylistSwap, operation_id: str, *, commit: bool) -> None:
    """Settle a prepared journal to the requested side without touching unowned bytes."""
    path = swap.edit.path
    current = _current(path)
    result = _at(swap.staged, path)
    restored = _at(swap.rollback, path)
    if (commit and current == result) or (not commit and current in (swap.before, restored)):
        # 0.9.10: it may have been published just before BeatNeat ended.
        playlist_written(path)
        return
    if current not in (None, swap.before, result, restored):
        raise CompanionFileError("The exact file changed during playlist update.")
    desired = swap.staged if commit else swap.rollback
    _require_stage(desired)
    if current is not None:
        check_fence()
        _retire(current, operation_id)
    check_fence()
    _publish_and_verify(desired, path)
    playlist_step(path, current or swap.before, _at(desired, path))


def current_playlist(path: Path) -> NfoFileSnapshot | None:
    """0.8.64: the exact object at a playlist's pathname now (None: nothing is there)."""

    return _current(path)


def playlist_at(snapshot: NfoFileSnapshot, path: Path) -> NfoFileSnapshot:
    """0.8.64: a staged object as it is once renamed to ``path`` (same file, bytes and time)."""

    return _at(snapshot, path)


def stage_playlist_restore(
    edit: PlaylistEdit,
    operation_id: str,
    backup: Path,
    *,
    on_staged: Callable[[NfoFileSnapshot], None] | None = None,
) -> NfoFileSnapshot:
    """0.8.64 (review fix): the verified earlier bytes staged beside a playlist whose pathname is
    empty, to be published without replacing anything (:func:`publish_playlist_stage`).
    ``on_staged`` is told the stage's exact file as soon as it is made."""

    data = require_playlist_backup(edit, backup)
    staged = _write_new(playlist_stage(edit, operation_id, "next"), data)
    if on_staged is not None:
        try:
            on_staged(staged)
        except _FILE_ERRORS:
            _discard_exact_stage(staged, operation_id)
            raise
    if _content(staged) != _content(edit.original):
        _discard_exact_stage(staged, operation_id)
        raise CompanionFileError("The staged playlist bytes changed.")
    return staged


@changes_files
def publish_playlist_stage(staged: NfoFileSnapshot, path: Path) -> None:
    """0.8.64 (review fix): publish an exact stage at an empty playlist pathname (never over a
    file that is there), then verify the published object."""

    check_fence()
    _publish_and_verify(staged, path)


def playlist_stage_is_intact(staged: NfoFileSnapshot) -> bool:
    """0.8.64: whether a stage is still exactly the object written (same file, bytes and time)."""

    try:
        _require_stage(staged)
    except _FILE_ERRORS:
        return False
    return True


def _current(path: Path) -> NfoFileSnapshot | None:
    if not path_present(path):
        return None
    return read_sidecar_file(path, maximum_bytes=MAX_PLAYLIST_BYTES)[0]


def _at(snapshot: NfoFileSnapshot, path: Path) -> NfoFileSnapshot:
    return replace(snapshot, identity=replace(snapshot.identity, path=path))


def _content(snapshot: NfoFileSnapshot) -> tuple[int, str]:
    return snapshot.identity.size_bytes, snapshot.identity.sha256_hex


def _bytes_identity(data: bytes) -> tuple[int, str]:
    return len(data), hashlib.sha256(data).hexdigest()


def _require_stage(snapshot: NfoFileSnapshot) -> None:
    if (
        read_sidecar_file(snapshot.identity.path, maximum_bytes=snapshot.identity.size_bytes)[0]
        != snapshot
    ):
        raise CompanionFileError("The staged playlist bytes changed.")


def _publish_and_verify(staged: NfoFileSnapshot, target: Path) -> None:
    _require_stage(staged)
    _publish_without_replace(staged.identity.path, target)
    # 0.9.10: the next search for playlists that name a moved or removed song needs its new lines.
    playlist_written(target)
    published = read_sidecar_file(target, maximum_bytes=staged.identity.size_bytes)[0]
    if published != _at(staged, target):
        # 0.8.64 (review fix): the rename happened and the bytes are the staged ones, but the
        # file isn't provably the staged one: published, and said so (never retired by bytes).
        if _content(published) == _content(staged) and not path_present(staged.identity.path):
            raise PlaylistPublicationUnconfirmed(published)
        raise CompanionFileError("The published playlist could not be verified.")
