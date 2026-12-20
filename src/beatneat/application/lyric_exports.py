"""Create a new local lyrics companion. No provider or audio write is involved."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from beatneat.application import exact_files
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.filename_rename import (
    FilenameRenameError,
    _verified_copy,
)
from beatneat.application.local_lyrics import LyricComparison, _single_file
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_file_identity,
)
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.path_readiness import (
    PlannedPath,
    path_violation_message,
    write_path_violations,
)
from beatneat.application.pending_file_recovery import guard_file_paths
from beatneat.application.sidecar_streams import require_safe_streams
from beatneat.db.engine import SessionFactory
from beatneat.db.lyric_exports import ExportEvent, LyricExportStore
from beatneat.domain.local_lyrics import LocalLyricsError
from beatneat.domain.path_limits import bounded_operation_name

_ERRORS = (OSError, ValueError, CompanionFileError, MetadataMutationError, FilenameRenameError)


def _stage(event: ExportEvent) -> Path:
    return Path(event.stage_path)


def _beside_song(target: Path, token: str) -> Path:
    return target.parent / bounded_operation_name(
        stem=target.stem,
        token=token,
        marker="lyrics-stage",
        suffix=target.suffix,
        parent=target.parent,
    )


def _private_stage(event: ExportEvent) -> Path:
    return event.backup.parent / "lyrics-stage.tmp"


def _choose_stage(event: ExportEvent) -> Path:
    """Check both drives without creating a probe file or starting a journal entry."""
    song = Path(event.owner_path)
    with song.open("rb") as stream:
        opened = exact_files.Opened(stream.fileno())
        if not opened.at(song):
            raise LocalLyricsError(
                "The music drive needs stable file numbers to save a lyrics file safely."
            )
    destination = _private_stage(event)
    parent = destination.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    folder = parent.stat()
    if folder.st_dev != opened.info.st_dev:
        if not exact_files.same_id(folder, parent.stat()):
            raise LocalLyricsError(
                "Choose a recovery drive with stable file numbers to save a lyrics file safely."
            )
    elif not destination.is_relative_to(Path(event.library_root)):
        return destination
    return _beside_song(event.target, event.operation_id)


def _verify(
    event: ExportEvent, path: Path, *, owned: bool = True
) -> tuple[PathIdentity, os.stat_result]:
    before = _single_file(path)
    if (
        not before.st_ino
        or before.st_size != event.byte_count
        or (owned and not event.matches(before))
    ):
        raise LocalLyricsError(f"Check the file at {path}. It is no longer the reviewed copy.")
    require_safe_streams(path)
    identity = capture_file_identity(path)
    after = _single_file(path)
    if (
        not os.path.samestat(before, after)
        or before.st_mtime_ns != after.st_mtime_ns
        or (identity.size_bytes, identity.sha256_hex) != event.content
    ):
        raise LocalLyricsError(f"The lyrics at {path} changed.")
    return identity, after


def _roots(event: ExportEvent) -> None:
    root = Path(event.library_root)
    backup = Path(event.backup_root)
    for path in (root, backup, event.target, Path(event.owner_path)):
        if not path.is_absolute() or ".." in path.parts:
            raise LocalLyricsError("Choose folders with complete paths.")
        _assert_no_reparse_components(path)
    if not event.target.is_relative_to(root) or not Path(event.owner_path).is_relative_to(root):
        raise LocalLyricsError("Choose a song in the selected music folder.")


def export_intent(
    plan: LyricComparison,
    *,
    library_root: Path,
    backup_root: Path,
    operation_id: str,
    max_path: int | None = None,
) -> ExportEvent:
    """Check the actual output, journal backup and private stage before offering a write."""
    if plan.direction != "export" or not plan.ready:
        raise LocalLyricsError("Review the lyrics in the song before saving a new file.")
    data = plan.words.content
    owner = plan.owner
    event = ExportEvent(
        operation_id,
        1,
        "INTENT_RECORDED",
        str(owner.path),
        owner.size_bytes,
        owner.modified_time_ns,
        owner.sha256_hex,
        str(library_root),
        str(backup_root),
        str(plan.path),
        len(data),
        hashlib.sha256(data).hexdigest(),
        stage_path="",
    )
    _roots(event)
    event = replace(event, stage_path=str(_choose_stage(event)))
    _assert_no_reparse_components(_stage(event))
    problems = write_path_violations(
        (
            PlannedPath("target", event.target),
            PlannedPath("staged_copy", _stage(event)),
            PlannedPath("backup_folder", event.backup.parent, directory=True),
            PlannedPath("backup", event.backup),
        ),
        max_path=max_path,
    )
    if problems:
        raise LocalLyricsError(path_violation_message(problems))
    return event


class LyricExports:
    """Admit the writer again at publication and retirement. Keep the verified backup open."""

    def __init__(
        self, factory: SessionFactory, *, admit: Callable[[], None] = lambda: None
    ) -> None:
        self.admit = admit
        self.factory = factory
        self.store = LyricExportStore(factory)

    def former_files(self, inventory_id: int, song: Path, root: Path) -> list[str]:
        """Display only. Apply leaves the text or moves it with the album under its old name."""

        found: list[str] = []
        for event, moved in self.store.before_apply(inventory_id, song):
            if Path(event.library_root) != root:
                continue
            for path in dict.fromkeys((event.target, moved.parent / event.target.name)):
                if (
                    path == song.with_suffix(".txt")
                    or not path.is_relative_to(root)
                    or ".." in path.parts
                ):
                    continue
                try:
                    _verify(event, path)
                except _ERRORS:
                    continue
                found.append(str(path))
                break
        return list(dict.fromkeys(found))

    def publish(
        self, plan: LyricComparison, *, library_root: Path, backup_root: Path, operation_id: str
    ) -> ExportEvent:
        event = export_intent(
            plan, library_root=library_root, backup_root=backup_root, operation_id=operation_id
        )
        data = plan.words.content
        owner = plan.owner
        guard_file_paths(
            self.factory, (owner.path, plan.path, event.backup, _stage(event)), LocalLyricsError
        )
        plan.require_current()
        self.admit()
        self.store.begin(event)
        try:
            stage = _stage(event)
            _assert_no_reparse_components(stage)
            stage.parent.mkdir(parents=True, exist_ok=True)
            _assert_no_reparse_components(stage)
            with stage.open("xb") as stream:
                event = self.store.advance(event, "STAGING", proof=os.fstat(stream.fileno()))
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
                original = os.fstat(stream.fileno())
            identity, proof = _verify(event, stage, owned=False)
            if not os.path.samestat(original, proof):
                raise LocalLyricsError("The temporary lyrics file was replaced.")
            event = self.store.advance(event, "PREPARED", proof=proof)
            _verified_copy(stage, event.backup, identity)
            _verify(event, event.backup, owned=False)
            _verify(event, stage)
            with exact_files.hold(event.backup, event.content) as held:
                self.admit()
                plan.require_current()
                with exact_files.hold(owner.path, (owner.size_bytes, owner.sha256_hex)) as song:
                    if song.info.st_mtime_ns != owner.modified_time_ns:
                        raise LocalLyricsError("The song changed. Check the lyrics again.")
                    held.check(last_original=True)
                    song.check()
                    exact_files.move(
                        stage, plan.path, identity, approved=proof, require_object=True
                    )
                _verify(event, plan.path)
                held.check(last_original=True)
                return self.store.advance(event, "COMMITTED")
        except _ERRORS as error:
            settled = self._recover(event)
            if settled.phase == "COMMITTED":
                return settled
            raise LocalLyricsError(
                f"Could not save {plan.path}. Check the file and its folder."
            ) from error

    def undo(self, operation_id: str) -> ExportEvent:
        event = self.store.latest(operation_id)
        if not event.active:
            raise LocalLyricsError("This lyrics export is no longer available for Undo.")
        try:
            _roots(event)
            guard_file_paths(self.factory, (event.target, event.backup), LocalLyricsError)
            _verify(event, event.target)
            _verify(event, event.backup, owned=False)
            event = self.store.advance(event, "UNDO_INTENT")
            with exact_files.hold(event.backup, event.content) as copy:
                copy.check(last_original=True)
                evidence, proof = _verify(event, event.target)
                self.admit()
                event = self.store.advance(event, "UNDO_PREPARED")
                exact_files.retire(
                    event.target,
                    evidence,
                    approved=proof,
                    modified=evidence.modified_time_ns,
                    require_object=True,
                    protect_streams=True,
                    keep=copy,
                    last_original=True,
                )
                copy.check(last_original=True)
                return self.store.advance(event, "UNDONE")
        except _ERRORS as error:
            if not event.active and self._recover(event).phase == "UNDONE":
                return self.store.latest(operation_id)
            raise LocalLyricsError(
                f"Check {event.target} and its backup. Undo needs the original file."
            ) from error

    def recover_pending(self) -> int:
        pending = self.store.pending()
        for event in pending:
            self._recover(event)
        return len(pending)

    def keep(self, operation_id: str, event_index: int) -> ExportEvent:
        """Acknowledge one disputed receipt without opening or changing any path."""
        event = self.store.latest(operation_id)
        if event.phase != "RECOVERY_REQUIRED" or event.event_index != event_index:
            raise LocalLyricsError("This entry has changed. Check Activity again.")
        self.admit()
        return self.store.advance(event, "KEPT")

    def _recover(self, event: ExportEvent) -> ExportEvent:
        """A missing song folder can make a published file look absent even on a live drive."""
        paths = (event.owner_path, event.target_path, event.stage_path, event.backup)
        folders = (event.target.parent,)
        if not availability.drives_answer(paths, folders=folders):
            return event
        try:
            outcome = _settle(event)
        except _ERRORS:
            outcome = "RECOVERY_REQUIRED"
        if not availability.drives_answer(paths, folders=folders, again=True):
            return event
        return self.store.advance(event, outcome)


def _discard_stage(event: ExportEvent) -> None:
    stage = _stage(event)
    if event.phase == "STAGING":
        # The file number was journaled while the new file was still open, before writing.
        # A partial or substituted file is left for the person, never inferred by name.
        info = _single_file(stage)
        if (event.device, event.inode) != (str(info.st_dev), str(info.st_ino)):
            raise LocalLyricsError("The temporary lyrics file was replaced.")
        if not info.st_size and event.matches(info):
            event = replace(event, byte_count=0, digest=hashlib.sha256(b"").hexdigest())
        else:
            event = replace(event, modified_ns=info.st_mtime_ns)
    identity, proof = _verify(event, stage)
    exact_files.retire(
        stage,
        identity,
        approved=proof,
        modified=identity.modified_time_ns,
        require_object=True,
        protect_streams=True,
    )


def _settle(event: ExportEvent) -> str:
    """Do not replay publication or Undo. Only a proven private stage can be retired."""
    if event.phase in ("INTENT_RECORDED", "STAGING", "PREPARED"):
        stage = _stage(event)
        if stage not in (_private_stage(event), _beside_song(event.target, event.operation_id)):
            return "RECOVERY_REQUIRED"
        _assert_no_reparse_components(stage)
        if path_present(stage):
            if event.phase == "INTENT_RECORDED":
                return "RECOVERY_REQUIRED"
            _discard_stage(event)
            return "RECOVERY_REQUIRED" if path_present(event.target) else "ABORTED"
        _roots(event)
        if not path_present(event.target):
            return "ABORTED"
        if event.phase != "PREPARED":
            return "RECOVERY_REQUIRED"
        _verify(event, event.target)
        _verify(event, event.backup, owned=False)
        return "COMMITTED"
    _roots(event)
    if event.phase == "UNDO_PREPARED" and not path_present(event.target):
        _verify(event, event.backup, owned=False)
        return "UNDONE"
    _verify(event, event.target)
    return "UNDO_ABORTED"
