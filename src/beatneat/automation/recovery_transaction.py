"""The managed-recovery transaction the media repairs share (0.8.63).

The lossless audio repairs (``audio_repair_operations``), the MPEG Layer II conversion
(``mp2_in_mp3_operations``) and the RIFF-wrapped MP3 remux (``riff_wrapped_mp3_operations``) each
replace a file's bytes the same way: the new file is staged beside the original and verified
(``STAGED``), the original moves to managed recovery (``ORIGINAL_RECOVERED``), the new file takes
the free name, and Undo puts the original back. A write-path review found the same edges in all
three; these helpers close them once:

* :func:`bound_recovery` and :func:`intent_check`: ``STAGED`` journals the exact recovery copy
  (``<backup>/<namespace>/<entry>/<name>``) and the confirmed SHA-256 before the original leaves
  its name; the move (``_move_to_managed_recovery`` with ``expected_sha256``) proves its copy and
  the retired file against them.
* :func:`require_publication_without_replace`: on POSIX a free name is taken with a hard link
  (``_publish_without_replace``); a file system without hard links is refused before anything at
  the name moves.
* :func:`reinstate`, :func:`restore_original` and :func:`roll_back_promotion`: Undo and a failed
  promotion prove the recovery copy and stage it beside the name before the file there moves; a
  missing or different copy changes nothing, and the displaced file is the verified rollback.
* :func:`after_failed_move`: a move that failed after the original left its name puts it back.
* :func:`journal_kept_after_promotion` (0.8.64): an original that stays in recovery after a failed
  promotion journals why, in plain words.
* :func:`resume_staged`: Undo finishes an entry interrupted at ``STAGED`` from the copy it named.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleError,
    _copy_verified,
    _move_to_managed_recovery,
)
from beatneat.application.filename_rename import _publish_without_replace
from beatneat.application.metadata_mutation import (
    capture_file_identity,
    capture_source_identity,
)
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.domain.path_limits import bounded_operation_name

Append = Callable[[str, str, str, str, str, "dict[str, Any] | None"], None]


class RollbackIncomplete(OSError):
    """Putting the original back failed after the file at the name moved, and that file could not
    take its name again either. The message says where each copy is; ``details`` holds the same
    (``rollback_path``, ``rollback_sha256``, ``original_recovery_path``) for the journal."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = details or {}


def proves(path: Path, sha256: object) -> bool:
    """Whether ``path`` is a regular file holding exactly ``sha256``'s bytes."""

    if not isinstance(sha256, str) or not sha256:
        return False
    try:
        return capture_file_identity(path).sha256_hex == sha256
    except (OSError, ValueError, RuntimeError):
        return False


def vacant(path: Path) -> bool:
    try:
        return not path_present(path)
    except OSError:
        return False


def bound_recovery(backup: Path, namespace: str, entry: str, path: Path) -> Path:
    """Where ``_move_to_managed_recovery`` puts ``path`` with ``operation_id=entry``."""

    return backup / namespace / entry / path.name


def intent_check(bound: Path, sha256: str) -> Callable[[Path, str], None]:
    """The move's ``bind_intent``: its copy must be the one ``STAGED`` journaled."""

    def check(copy: Path, digest: str) -> None:
        if copy != bound or digest != sha256:
            raise DuplicateRecycleError(
                "The recovery copy is not the one the journal names; the original stays."
            )

    return check


def require_publication_without_replace(staged: Path) -> None:
    """On POSIX a free name is taken with a hard link, never over a file. A file system without
    hard links refuses here, before anything at the name moves, not once it is free."""

    if os.name == "nt":
        return  # rename refuses an occupied name
    probe = staged.parent / f".{uuid.uuid4().hex}.link-check"
    try:
        os.link(staged, probe)
    except OSError as error:
        raise OSError(
            "This folder's file system cannot take a name without the risk of replacing a file, "
            f"so nothing was changed ({error.strerror or type(error).__name__})."
        ) from error
    os.unlink(probe)


def stage_copy(path: Path, recovery_path: Path, sha256: str) -> Path:
    """A proven copy of ``recovery_path`` beside ``path`` under a new hidden name. The recovery
    copy must hold ``sha256`` before anything is written, and the staged copy after; nothing at
    ``path`` is touched."""

    from beatneat.platform_paths import managed_path

    recovery_path = managed_path(recovery_path)
    if not proves(recovery_path, sha256):
        raise OSError(
            "The recovery copy is missing or does not hold the original's bytes, so nothing "
            "was changed."
        )
    staging = path.parent / bounded_operation_name(
        stem=path.stem,
        token=uuid.uuid4().hex,
        marker="restore",
        suffix=path.suffix,
        parent=path.parent,
    )
    try:
        if _copy_verified(recovery_path, staging) != sha256:
            raise OSError("The recovery copy changed while it was staged, so nothing was changed.")
    except FileExistsError:
        raise  # never this operation's file
    except BaseException:
        staging.unlink(missing_ok=True)
        raise
    return staging


def restore_original(path: Path, recovery_path: Path, sha256: str) -> bool:
    """Put the proven recovery copy back at the free name ``path``; False when it could not. The
    copy is proven and staged beside the name first, so a missing or different copy never leaves
    a partial or wrong file at the name; it is published never over a file."""

    try:
        if path_present(path):
            return False
        staging = stage_copy(path, recovery_path, sha256)
    except Exception:
        return False
    try:
        _publish_without_replace(staging, path)
        return proves(path, sha256)
    except Exception:
        return False
    finally:
        with suppress(OSError):
            staging.unlink(missing_ok=True)


def reinstate(
    path: Path,
    recovery_path: Path,
    sha256: str,
    *,
    backup: Path,
    namespace: str,
    displaced: SourceIdentity | None,
) -> tuple[Path, str] | None:
    """Put the proven original back at ``path`` (Undo, and a failed promotion's rollback).

    The recovery copy is proven and staged beside the name first, while the file at the name
    stays. Only then does ``displaced`` (the new file at the name, or None when the name is free)
    move to managed recovery, byte-verified against its identity: the rollback. The staged
    original takes the free name, never over a file, and is verified. When that fails, the
    displaced file is put back from its recovery copy and the error raised. Returns where the
    displaced file went (its recovery copy and SHA-256)."""

    staging = stage_copy(path, recovery_path, sha256)
    parked: tuple[Path, str] | None = None
    try:
        if displaced is not None:
            require_publication_without_replace(staging)
            parked = _move_displaced(
                path, displaced, recovery_path, backup=backup, namespace=namespace
            )
        try:
            _publish_without_replace(staging, path)
            if not proves(path, sha256):
                raise OSError("The restored original failed byte verification.")
        except Exception as error:
            if parked is None:
                raise
            if restore_original(path, *parked):
                raise OSError(
                    f"The original could not take its name ({error}); the file that was there "
                    "was put back."
                ) from error
            raise RollbackIncomplete(
                f"The original could not take its name ({error}), and the file that was there "
                f"could not either; it is in recovery at {parked[0]}, and the original at "
                f"{recovery_path}.",
                details=_rollback_details(parked, recovery_path),
            ) from error
    finally:
        with suppress(OSError):
            staging.unlink(missing_ok=True)
    return parked


def _move_displaced(
    path: Path,
    displaced: SourceIdentity,
    recovery_path: Path,
    *,
    backup: Path,
    namespace: str,
) -> tuple[Path, str]:
    """Move the file at the name (``displaced``) to managed recovery, the rollback (0.8.63). Where
    it goes is chosen before it moves, so a move that fails once it left its name still finds
    it: it goes back when the name is free, or the error names where it is (another file took the
    name). A move that never took it from its name raises as it is: nothing changed."""

    operation = uuid.uuid4().hex
    rollback = bound_recovery(backup, namespace, operation, path)
    try:
        return _move_to_managed_recovery(
            source=path,
            recovery_directory=backup,
            expected_size=displaced.size_bytes,
            expected_mtime_ns=displaced.modified_time_ns,
            recovery_namespace=namespace,
            operation_id=operation,
            expected_sha256=displaced.sha256_hex,
            bind_intent=intent_check(rollback, displaced.sha256_hex),
        )
    except Exception as error:
        if not proves(rollback, displaced.sha256_hex) or proves(path, displaced.sha256_hex):
            raise
        free = vacant(path)
        if free and restore_original(path, rollback, displaced.sha256_hex):
            raise OSError(
                f"The file at the name could not move to recovery ({error}); it was put back, so "
                "nothing changed."
            ) from error
        taken = (
            "it could not be put back" if free else "another file took the name and was left there"
        )
        raise RollbackIncomplete(
            f"The file at the name left it, but its move to recovery did not complete ({error}), "
            f"and {taken}. The file that was at the name is in recovery at {rollback}, and the "
            f"original at {recovery_path}.",
            details=_rollback_details((rollback, displaced.sha256_hex), recovery_path),
        ) from error


def _rollback_details(parked: tuple[Path, str], recovery_path: Path) -> dict[str, Any]:
    return {
        "rollback_path": str(parked[0]),
        "rollback_sha256": parked[1],
        "original_recovery_path": str(recovery_path),
    }


def roll_back_promotion(
    path: Path,
    staged_sha: str,
    recovery_path: Path,
    original_sha: str,
    *,
    backup: Path,
    namespace: str,
) -> dict[str, Any]:
    """After a failed promotion: ``restored`` (the original is back at its name) and
    ``parked_path`` (where the promoted file went). Only the file this entry published is
    displaced, and only once the original is staged and proven beside it; a file another program
    put at the name stays, and the original then stays in recovery."""

    outcome: dict[str, Any] = {"restored": False, "parked_path": None}
    try:
        current = capture_source_identity(path) if path_present(path) else None
    except (OSError, ValueError, RuntimeError) as error:
        return {**outcome, "rollback_problem": str(error)[:300]}
    if current is None:
        return {**outcome, "restored": restore_original(path, recovery_path, original_sha)}
    if current.sha256_hex != staged_sha:
        return {**outcome, "rollback_problem": "Another file holds the name; it was left there."}
    try:
        parked = reinstate(
            path,
            recovery_path,
            original_sha,
            backup=backup,
            namespace=namespace,
            displaced=current,
        )
    except Exception as error:
        return {**outcome, "rollback_problem": str(error)[:300]}
    return {"restored": True, "parked_path": None if parked is None else str(parked[0])}


def after_failed_move(path: Path, bound: Path, sha256: str) -> dict[str, Any] | None:
    """After a move to recovery raised: None when the original never left its name (it is still
    there, or no proven copy of it was made). Otherwise its retirement is proven: ``restored``
    (put back from the journaled copy, when the name was free) and ``recovery_path``; with
    ``name_taken``, another file took the name after the original left it."""

    if not proves(bound, sha256) or proves(path, sha256):
        return None
    if vacant(path):
        return {"restored": restore_original(path, bound, sha256), "recovery_path": str(bound)}
    return {"restored": False, "recovery_path": str(bound), "name_taken": True}


def failed_move_message(outcome: dict[str, Any] | None) -> str:
    if outcome is None:
        return "The original could not be moved to recovery; nothing changed: "
    if outcome["restored"]:
        return (
            "The original left its name but the move did not complete; it was put back from "
            "recovery: "
        )
    return "The original left its name but the move did not complete, and it is still in recovery: "


def journal_failed_move(
    append: Append,
    *,
    entry: str,
    run: str,
    scope: str,
    error: BaseException,
    path: Path,
    bound: Path,
    sha256: str,
    staged: Path,
    staged_sha256: str,
) -> dict[str, Any]:
    """Journal a move to recovery that raised (0.8.63) and say how it ended: ``FAILED`` when the
    original never left its name or was put back (nothing changed), else ``ORIGINAL_RECOVERED``:
    its retirement is proven and it is in recovery, but it could not take its name again (another
    file took it). That entry stays open, so Undo puts the original back once the name is free; a
    terminal ``FAILED`` would leave it in recovery for good. Returns ``state``, ``error`` and,
    when kept, ``code`` and ``recovery_path``."""

    outcome = after_failed_move(path, bound, sha256)
    if outcome is None or outcome["restored"]:
        append(entry, "FAILED", run, scope, f"{failed_move_message(outcome)}{error}"[:500], outcome)
        return {"state": "FAILED", "error": str(error)[:300]}
    reason = (
        "another file took its name before the move completed"
        if outcome.get("name_taken")
        else "putting it back at its free name failed"
    )
    message = (
        f"The original is in managed recovery (byte-verified), but {reason}; nothing more was "
        "done. Undo puts the original back once its name is free."
    )
    append(
        entry,
        "ORIGINAL_RECOVERED",
        run,
        scope,
        message,
        {
            "recovery_path": str(bound),
            "recovery_sha256": sha256,
            "staged_path": str(staged),
            "staged_sha256": staged_sha256,
            "name_taken": bool(outcome.get("name_taken")),
            "problem": f"{type(error).__name__}: {error}"[:300],
        },
    )
    return {
        "state": "ORIGINAL_RECOVERED",
        "code": "name_taken" if outcome.get("name_taken") else "restore_failed",
        "error": message,
        "recovery_path": str(bound),
    }


def kept_after_promotion(recovery_path: Path, error: BaseException) -> str:
    """The technical words of a failed promotion that could not put the original back (0.8.63),
    kept in the journal event's details (:func:`journal_kept_after_promotion`)."""

    return (
        f"The new file could not take the name ({error}), and the original could not go back "
        f"either (another file holds the name?); it is kept in managed recovery at "
        f"{recovery_path}. Undo puts it back once the name is free."
    )[:500]


def journal_kept_after_promotion(
    append: Append,
    *,
    entry: str,
    run: str,
    scope: str,
    error: BaseException,
    recovery_path: Path,
    recovery_sha256: str,
    staged: Path,
    staged_sha256: str,
    rollback: dict[str, Any],
) -> str:
    """Journal why the original stays in recovery after a failed promotion (0.8.64).

    The new file could not take the name and the original could not go back either, so the
    entry stays at ``ORIGINAL_RECOVERED`` for Undo. Until 0.8.64 nothing more was journaled
    there, so the entry showed only the move's words and no reason. A second
    ``ORIGINAL_RECOVERED`` event (migration 0165 lets it follow the first) now gives the reason
    in plain words, with the same recovery and staged copies Undo reads. Returns its message,
    which the result shows too."""

    try:
        occupied = path_present(Path(scope))
    except OSError:
        occupied = False
    reason = (
        "the original could not go back either: another file holds the name"
        if occupied
        else "the original could not be put back at its free name"
    )
    message = (
        f"The new file could not take the name, and {reason}. The original is kept in managed "
        "recovery (byte-verified); nothing more was changed. Undo puts it back once the name is "
        "free."
    )
    append(
        entry,
        "ORIGINAL_RECOVERED",
        run,
        scope,
        message,
        {
            "recovery_path": str(recovery_path),
            "recovery_sha256": recovery_sha256,
            "staged_path": str(staged),
            "staged_sha256": staged_sha256,
            "kept_in_recovery": "name_taken" if occupied else "restore_failed",
            "problem": kept_after_promotion(recovery_path, error),
            "rollback": {key: value for key, value in rollback.items() if value is not None},
        },
    )
    return message


def rollback_of(error: BaseException) -> dict[str, Any]:
    """The rollback copy an Undo's failure left (``RollbackIncomplete.details``), for the
    ``UNDO_FAILED`` event and the result; else nothing."""

    return dict(error.details) if isinstance(error, RollbackIncomplete) else {}


def resume_staged(
    entry: JournalEntry,
    *,
    append: Append,
    reload: Callable[[str], JournalEntry | None],
    noun: str,
) -> JournalEntry:
    """An entry interrupted at ``STAGED``, whose journal names the recovery copy it bound before
    the original left its name, gets the forward step that is proven, so Undo can finish it. The
    bound copy holds the original's bytes: ``ORIGINAL_RECOVERED`` (Undo then restores the
    original, or finds it still at its name). No such copy, while the original is still at its
    name: ``FAILED`` (it never moved; nothing changed). An entry without a bound copy (before
    0.8.63) is returned as it is; when neither copy verifies, nothing changes and the reason is
    raised. ``noun`` names the operation in the journal ("repair", "conversion")."""

    details = entry.outcome
    original_sha = str(entry.started.get("sha256") or "")
    recovery_text = details.get("recovery_path")
    if (
        not isinstance(recovery_text, str)
        or not original_sha
        or details.get("recovery_sha256") != original_sha
    ):
        return entry
    path = Path(entry.scope)
    staged_text = details.get("staged_path")
    if proves(Path(recovery_text), original_sha):
        append(
            entry.entry_id,
            "ORIGINAL_RECOVERED",
            entry.run_id,
            entry.scope,
            "Resumed after an interruption: the original is in managed recovery "
            "(byte-verified), where the journal named it before it left its name.",
            {
                "recovery_path": recovery_text,
                "recovery_sha256": original_sha,
                "staged_path": staged_text,
                "staged_sha256": details.get("staged_sha256"),
                "resumed": True,
            },
        )
    elif proves(path, original_sha):
        staged = Path(staged_text) if isinstance(staged_text, str) else None
        if staged is not None and proves(staged, details.get("staged_sha256")):
            staged.unlink(missing_ok=True)  # this entry's own staged copy
        append(
            entry.entry_id,
            "FAILED",
            entry.run_id,
            entry.scope,
            f"The {noun} was interrupted before the original left its name; nothing changed.",
            {"resumed": True},
        )
    else:
        raise OSError(
            f"The {noun} was interrupted, and neither the original at its name nor its "
            "recovery copy verifies; nothing was changed."
        )
    found = reload(entry.entry_id)
    if found is None:  # pragma: no cover - the entry was just appended to
        raise OSError(f"The resumed {noun} is missing from the journal.")
    return found


def leftover_to_recovery(
    staged: Path, staged_sha: object, *, backup: Path, namespace: str
) -> dict[str, Any]:
    """Move an interrupted entry's staged copy (still its own bytes) to recovery, once the
    original is back: ``staged_recovery_path``, or ``staged_left_in_place`` when it cannot move
    (named, never an error)."""

    try:
        if not staged.exists():
            return {}
        leftover = capture_source_identity(staged)
        if leftover.sha256_hex != staged_sha:
            return {}
        moved, _digest = _move_to_managed_recovery(
            source=staged,
            recovery_directory=backup,
            expected_size=leftover.size_bytes,
            expected_mtime_ns=leftover.modified_time_ns,
            recovery_namespace=namespace,
            expected_sha256=leftover.sha256_hex,
        )
    except Exception as error:
        return {"staged_left_in_place": f"{staged}: {error}"[:300]}
    return {"staged_recovery_path": str(moved)}


__all__ = [
    "RollbackIncomplete",
    "after_failed_move",
    "bound_recovery",
    "failed_move_message",
    "intent_check",
    "journal_failed_move",
    "journal_kept_after_promotion",
    "kept_after_promotion",
    "leftover_to_recovery",
    "proves",
    "reinstate",
    "require_publication_without_replace",
    "restore_original",
    "resume_staged",
    "roll_back_promotion",
    "rollback_of",
    "stage_copy",
    "vacant",
]
