"""Post-commit physical-backup policy shared by desktop and automation interfaces."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.writing_authority import changes_files

if TYPE_CHECKING:
    from beatneat.application.artwork_mutation import ArtworkMutationReceipt
    from beatneat.application.metadata_mutation import MetadataMutationReceipt
    from beatneat.application.mutation_plan import MutationManifest
    from beatneat.db.engine import SessionFactory


class BackupPolicyError(RuntimeError):
    """A committed temporary backup could not be released safely."""


def requires_review_backup(manifest: MutationManifest, cover_paths: Collection[Path] = ()) -> bool:
    """Keep this verified original even under Database history only.

    A removal is a per-file rule. A batch with companion or playlist changes, or one that takes
    an album's other files along, additionally protects the whole batch, including members
    without such changes.
    """
    # Replacing a previous credit's sort or an old disc title also removes a
    # possibly personal value. Filling an empty slot follows the usual setting.
    # A change to ID3v2.4 keeps the original too: some players can't read the new tag.
    values = manifest.managed_values
    sorts = getattr(values, "sort_names", None)
    artists = getattr(values, "song_artists", None)
    disc = getattr(values, "disc_title", None)
    inbox = getattr(values, "inbox", None)
    return bool(
        (
            inbox is not None
            and (
                inbox.cover
                or inbox.clear
                or (inbox.tags and any(not entries for _, entries in inbox.tags.fields))
            )
        )
        or (cover_paths and manifest.source.path in cover_paths)
        or values.cleared
        or (sorts is not None and sorts.previous is not None)
        or (artists is not None and (artists.previous or artists.switch_from is not None))
        or (disc is not None and disc.previous is not None)
        or manifest.companions
        or manifest.playlist_edits
        or manifest.takes_files_along
    )


def tag_backup_note(size_bytes: int, backup_root: Path, *, retained: bool) -> str:
    """An estimate for a confirmed tag write, never authority to retain a backup."""
    from beatneat.application.recovery_limit import format_bytes

    if not retained:
        from beatneat.ui.review_messages import APPLY_HISTORY_UNDO

        return APPLY_HISTORY_UNDO.text
    return (
        "Undo is possible. The originals are kept "
        f"(about {format_bytes(size_bytes)} on {backup_root.drive or backup_root.anchor})."
    )


def review_backup_note(
    manifests: Sequence[MutationManifest], *, retained: bool, cover_paths: Collection[Path] = ()
) -> str:
    """Describe the established Apply policy, including a batch with some removals."""
    if not manifests:
        return ""
    if cover_paths:
        covered = (m for m in manifests if retained or requires_review_backup(m, cover_paths))
        return tag_backup_note(
            sum(m.backup_bytes for m in covered)
            + sum(m.source.size_bytes for m in manifests if m.source.path in cover_paths),
            manifests[0].backup_path.parent.parent,
            retained=True,
        )
    originals = [m for m in manifests if retained or requires_review_backup(m)]
    if not originals:
        return "Undo is possible. BeatNeat keeps the old tags."
    note = tag_backup_note(
        sum(m.backup_bytes for m in originals),
        manifests[0].backup_path.parent.parent,
        retained=True,
    )
    if len(originals) < len(manifests):
        note += " For the other songs BeatNeat keeps the old tags."
    return note


def backup_confirmation(write_id: str, retained: bool) -> str:
    """Bind the preview's retention policy without trusting a caller-supplied flag.

    Preserve the established full-backup ID, including previews from older builds.
    A history-only preview has a separate digest over the complete confirmed scope.
    """
    if retained:
        return write_id
    payload = json.dumps(["database_history", write_id], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def full_backups_are_on(session_factory: SessionFactory) -> bool:
    """Whether the saved settings keep every original now, at the end of a write.

    An original goes only when neither the confirmed question nor the current setting keeps it:
    the person can switch full backups on while a confirmed write still waits or runs. Settings
    that cannot be read keep it too.
    """

    from beatneat.db.settings_repository import UserSettingsRepository

    try:
        with session_factory() as session:
            return UserSettingsRepository(session).load().backup_strategy == "full_file"
    except Exception:
        return True


def is_still_there(song: Path, seen: os.stat_result | None) -> bool:
    """Whether the name still shows the file of an earlier look. One look, and no read."""
    from beatneat.application.exact_files import still_there

    try:
        return seen is not None and still_there(song, seen)
    except (FileNotFoundError, NotADirectoryError):
        return False


def release_after_write(
    receipt: MetadataMutationReceipt | ArtworkMutationReceipt, backup_root: Path
) -> str | None:
    """Release the backup of a finished tag or cover write under Database history only.

    The written song has to be there. One look at its name, right before the removal, has to show
    the file that this write left: by its lasting number, otherwise by its size and times. Nothing
    is read. If the look shows anything else, the backup stays, and the answer is the text for the
    person, with its place.
    """
    from beatneat.application.exact_files import version

    song = getattr(receipt, "target_path", receipt.source_path)
    reason = f'Another program changed or moved "{song}" after the save'

    def still() -> bool:
        nonlocal reason
        try:
            if receipt.written is not None:
                return is_still_there(song, receipt.written)
            return version(song.lstat()) == (
                receipt.after.size_bytes,
                receipt.after.modified_time_ns,
            )
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError:
            reason = f'"{song}" can\'t be seen right now'
            return False

    if release_committed_backup(receipt.backup_path, backup_root, still=still):
        return None
    return f'{reason}, so BeatNeat keeps the original at "{receipt.backup_path}".'


@changes_files
def release_committed_backup(
    backup_path: Path, backup_root: Path, *, still: Callable[[], bool]
) -> bool:
    """Delete one exact committed backup and empty operation folders beneath its root.

    Callers must invoke this only after the media transaction and durable inventory projection
    have both committed. A missing file is an idempotent success. ``still`` is asked right before
    the removal: is the file there that makes this backup an extra copy? If it says no, the backup
    stays, and the answer is False. There is no default, so that every caller answers it.
    """

    root = backup_root.expanduser().resolve(strict=False)
    candidate = backup_path.expanduser().resolve(strict=False)
    if candidate == root or not candidate.is_relative_to(root):
        raise BackupPolicyError("Temporary backup escaped the configured recovery root.")
    if root.is_symlink() or candidate.is_symlink():
        raise BackupPolicyError("Temporary backup cleanup refuses indirect paths.")
    if not candidate.exists():
        return True
    if not candidate.is_file():
        raise BackupPolicyError("Temporary backup is not a regular file.")
    if not still():
        return False
    candidate.unlink()
    current = candidate.parent
    while current != root and current.is_relative_to(root):
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent
    # Flush the containing directory where supported. Windows may reject directory handles;
    # deletion has still completed and the transaction journal remains authoritative.
    try:
        descriptor = os.open(root, os.O_RDONLY)
    except OSError:
        return True
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)
    return True
