"""Replace a playlist under its parent's durable, exact write or Undo receipt."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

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
from beatneat.application.plex_nfo_planning import NfoFileSnapshot, read_sidecar_file
from beatneat.application.plex_nfo_transactions import _discard_exact_stage, _retire, _write_new
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.domain.playlist_files import (
    PlaylistEntryChange,
    PlaylistFormatError,
    replace_playlist_lines,
)

_FILE_ERRORS = (CompanionFileError, FilenameRenameError, MetadataMutationError, OSError, ValueError)
PLAYLIST_SWAP_EVIDENCE = "playlist_swaps"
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
    """A before object, a staged destination and an independently verified rollback stage."""

    edit: PlaylistEdit
    before: NfoFileSnapshot
    staged: NfoFileSnapshot
    rollback: NfoFileSnapshot

    def document(self) -> dict[str, object]:
        return {
            "before": self.before.document(),
            "staged": self.staged.document(),
            "rollback": self.rollback.document(),
        }

    @classmethod
    def from_document(
        cls, edit: PlaylistEdit, operation_id: str, value: object, *, undo: bool
    ) -> PlaylistSwap:
        proof = _require_exact_dict(value, {"before", "staged", "rollback"})
        swap = cls(
            edit,
            NfoFileSnapshot.from_document(proof["before"]),
            NfoFileSnapshot.from_document(proof["staged"]),
            NfoFileSnapshot.from_document(proof["rollback"]),
        )
        swap.require_bound(operation_id, undo=undo)
        return swap

    def require_bound(self, operation_id: str, *, undo: bool) -> None:
        original = _content(self.edit.original)
        updated = self.edit.updated_size, self.edit.updated_sha256
        before, after = (updated, original) if undo else (original, updated)
        if undo and self.edit.shared and _content(self.before) != updated:
            # 0.9.8: an Undo that puts back only its own lines of a playlist that other albums
            # of the same whole-library Rename changed since: it stages the playlist as it is
            # with those lines put back, which changes its size exactly as the Rename did.
            # Recovery checks the staged bytes before it publishes them.
            before = _content(self.before)
            after = before[0] - (updated[0] - original[0]), _content(self.staged)[1]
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
            if snapshot != self._snapshots[candidate.path]:
                raise CompanionFileError("A library playlist changed after preview.")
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
    return {"operation_id": operation_id, "files": [swap.document() for swap in swaps]}


def playlist_swaps_from_evidence(
    edits: tuple[PlaylistEdit, ...],
    value: object,
    *,
    undo: bool,
    operation_id: str | None = None,
) -> tuple[PlaylistSwap, ...]:
    if not edits and value is None:
        return ()
    evidence = _require_exact_dict(value, {"operation_id", "files"})
    operation = evidence["operation_id"]
    files = evidence["files"]
    if (
        not isinstance(operation, str)
        or (operation_id is not None and operation != operation_id)
        or not isinstance(files, list)
        or len(edits) != len(files)
        or not edits
    ):
        raise ValueError("Invalid playlist journal evidence for this operation.")
    return tuple(
        PlaylistSwap.from_document(edit, operation, proof, undo=undo)
        for edit, proof in zip(edits, files, strict=True)
    )


def prepare_review_playlist_swaps(
    manifest: MutationManifest,
    operation_id: str,
    *,
    undo: bool,
    shared_lines: Callable[[PlaylistEdit], Collection[PlaylistEntryChange]] = lambda _: (),
) -> tuple[PlaylistSwap, ...]:
    recovery = manifest.backup_path.parent
    if undo:
        recovery = platform_paths.managed_path(recovery)
    changes: dict[Path, Path | None] = {
        manifest.source.path: manifest.target_path,
        **{move.source.path: move.target_path for move in manifest.playlist_departures},
    }
    return prepare_playlist_swaps(
        manifest.playlist_edits,
        changes,
        recovery,
        operation_id,
        undo=undo,
        shared_lines=shared_lines,
    )


def prepare_playlist_swaps(
    edits: tuple[PlaylistEdit, ...],
    changes: Mapping[Path, Path | None],
    recovery: Path,
    operation_id: str,
    *,
    undo: bool,
    shared_lines: Callable[[PlaylistEdit], Collection[PlaylistEntryChange]] = lambda _: (),
) -> tuple[PlaylistSwap, ...]:
    """``shared_lines`` (0.9.8): for an Undo, the others' lines in a shared playlist
    (:func:`undo_shared_playlist`)."""
    prepared: list[PlaylistSwap] = []
    playlist: Path | None = None
    try:
        for edit in edits:
            playlist = edit.path
            backup = playlist_backup(recovery, edit)
            if undo and edit.shared:
                others = partial(shared_lines, edit)
                prepared.append(_prepare_shared_undo(edit, operation_id, backup, others))
                continue
            data = (
                require_playlist_backup(edit, backup)
                if undo
                else playlist_replacement_data(edit, changes)
            )
            prepared.append(
                prepare_playlist_swap(edit, operation_id, data=data, backup=backup, undo=undo)
            )
    except _FILE_ERRORS as exc:
        discard_prepared_playlist_swaps(tuple(prepared), operation_id)
        name = "" if playlist is None else f' "{playlist.name}"'
        error = MetadataMutationError(f"Could not prepare the update of the playlist{name}: {exc}")
        error.playlist = playlist  # 0.9.9: which one, so the others can still be changed
        raise error from exc
    return tuple(prepared)


def discard_prepared_playlist_swaps(swaps: tuple[PlaylistSwap, ...], operation_id: str) -> None:
    for swap in swaps:
        try:
            discard_playlist_stages(swap, operation_id)
        except _FILE_ERRORS:
            # An altered staging name is no longer owned. Leave it in place for review.
            continue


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
    stage's exact file as soon as it is made (a stage it can't record is removed again)."""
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

    changed = _changed_since(edit)
    try:
        current, data = read_sidecar_file(edit.path, maximum_bytes=MAX_PLAYLIST_BYTES)
    except _FILE_ERRORS as exc:
        raise CompanionFileError(changed) from exc
    if _content(current) == (edit.updated_size, edit.updated_sha256):
        return None
    if edit.shared_base is None:
        raise CompanionFileError(changed)
    own = {entry.line for entry in edit.entries}
    texts: dict[int, tuple[set[str], str]] = {}
    for entry in others():
        allowed, before = texts.setdefault(entry.line, (set(), entry.before))
        if entry.line in own or before != entry.before:
            raise CompanionFileError(changed)
        allowed.update((entry.before, entry.after or ""))
    lines = {line: (allowed, before) for line, (allowed, before) in texts.items()}
    backup_data = require_playlist_backup(edit, backup)
    try:
        restored = _own_lines_back(edit, data)
        for version in (restored, backup_data):
            before_all = replace_playlist_lines(edit.path, version, lines, encoding=edit.encoding)
            if _bytes_identity(before_all) != edit.shared_base:
                raise CompanionFileError(changed)
    except PlaylistFormatError as exc:
        raise CompanionFileError(changed) from exc
    return current, data, restored


def _changed_since(edit: PlaylistEdit) -> str:
    return f'Undo refused because an updated playlist has changed: "{edit.path.name}".'


def _own_lines_back(edit: PlaylistEdit, data: bytes) -> bytes:
    """``data`` with this change's lines at their old text and every other byte as it is."""

    lines = {entry.line: ((entry.after or "",), entry.before) for entry in edit.entries}
    return replace_playlist_lines(edit.path, data, lines, encoding=edit.encoding)


def _prepare_shared_undo(
    edit: PlaylistEdit,
    operation_id: str,
    backup: Path,
    others: Callable[[], Collection[PlaylistEntryChange]],
) -> PlaylistSwap:
    """0.9.8: stage the Undo of a shared playlist's lines. The playlist stays unchanged."""

    restore = undo_shared_playlist(edit, backup, others)
    if restore is None:
        data = require_playlist_backup(edit, backup)
        return prepare_playlist_swap(edit, operation_id, data=data, backup=backup, undo=True)
    current, data, restored = restore
    staged: NfoFileSnapshot | None = None
    rollback: NfoFileSnapshot | None = None
    try:
        staged = _write_new(playlist_stage(edit, operation_id, "next"), restored)
        rollback = _write_new(playlist_stage(edit, operation_id, "prior"), data)
        swap = PlaylistSwap(edit, current, staged, rollback)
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
    if not edit.shared or _content(swap.before) == (edit.updated_size, edit.updated_sha256):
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
    edit: PlaylistEdit,
    operation_id: str,
    backup: Path,
    others: Callable[[], Collection[PlaylistEntryChange]],
) -> bool:
    """0.9.9: retire what an Undo had staged for a shared playlist when it stopped before it
    recorded that. The playlist itself never changed, and only stages with exactly the bytes
    that Undo would write again are removed. False: the playlist is exactly as this change left
    it, so the usual rules hold and nothing was done."""

    restore = undo_shared_playlist(edit, backup, others)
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
) -> tuple[NfoFileSnapshot, ...]:
    """0.9.9: the copies of a playlist that an Apply (or the Undo of one song) had prepared when
    the program ended before it recorded them, so its journal holds only the intent.

    Such a change never touched the playlist: publishing comes after two later records. A copy
    is its own when it has the name made of the operation's id and holds the bytes this change
    writes there: the playlist as it was or as it becomes, both made again from the verified
    backup. A copy cut off while it was written holds the start of them. Anything else raises.
    Read-only; without such a copy nothing is read."""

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
    expected = {"next": rewrite.data, "prior": original}
    if undo:
        expected = {"next": original, "prior": rewrite.data}
        if edit.shared:
            now = read_sidecar_file(edit.path, maximum_bytes=MAX_PLAYLIST_BYTES)[1]
            if now != rewrite.data:  # others of the same run changed their lines
                expected = {"next": _own_lines_back(edit, now), "prior": now}
    stages = []
    for marker, stage in present:
        snapshot, held = read_sidecar_file(stage, maximum_bytes=MAX_PLAYLIST_BYTES)
        if not _begins(expected[marker], held):
            raise CompanionFileError(f'Check the prepared playlist copy at "{stage}".')
        stages.append(snapshot)
    return tuple(stages)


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

    try:
        snapshot, data = read_sidecar_file(edit.path, maximum_bytes=edit.updated_size)
    except _FILE_ERRORS as exc:
        raise CompanionFileError(_changed_since(edit)) from exc
    if _content(snapshot) != (edit.updated_size, edit.updated_sha256) or (
        exact is not None and snapshot != exact
    ):
        raise CompanionFileError(_changed_since(edit))
    return snapshot, data


def require_prepared_playlist_swap(swap: PlaylistSwap) -> None:
    _require_stage(swap.staged)
    _require_stage(swap.rollback)
    if not playlist_before_is_intact(swap):
        raise CompanionFileError("A library playlist changed before publication.")


def publish_playlist_swap(swap: PlaylistSwap, operation_id: str) -> None:
    """Retire exactly the reviewed object, then publish without replacing either pathname."""
    _require_stage(swap.staged)
    _require_stage(swap.rollback)
    check_fence()
    _retire(swap.before, operation_id)
    check_fence()
    _publish_and_verify(swap.staged, swap.edit.path)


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


def align_playlist_swap(swap: PlaylistSwap, operation_id: str, *, commit: bool) -> None:
    """Settle a prepared journal to the requested side without touching unowned bytes."""
    path = swap.edit.path
    current = _current(path)
    result = _at(swap.staged, path)
    restored = _at(swap.rollback, path)
    if (commit and current == result) or (not commit and current in (swap.before, restored)):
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


def discard_playlist_stages(swap: PlaylistSwap, operation_id: str) -> None:
    for stage in (swap.staged, swap.rollback):
        _discard_exact_stage(stage, operation_id)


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
    published = read_sidecar_file(target, maximum_bytes=staged.identity.size_bytes)[0]
    if published != _at(staged, target):
        # 0.8.64 (review fix): the rename happened and the bytes are the staged ones, but the
        # file isn't provably the staged one: published, and said so (never retired by bytes).
        if _content(published) == _content(staged) and not path_present(staged.identity.path):
            raise PlaylistPublicationUnconfirmed(published)
        raise CompanionFileError("The published playlist could not be verified.")
