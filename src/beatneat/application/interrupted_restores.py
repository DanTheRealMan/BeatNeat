"""Close each restore that a stop interrupted (0.9.2).

A restore first journals ``STARTED``. After a stop it stayed there, and a second try found the
file at its own name and refused it as occupied. Now the next start lets the files decide:

* the restored bytes are at the name: the restore is finished;
* the name is free: nothing came back, and the restore can be asked again;
* another file has the name: the text says where the original is and what to do.

No recovery copy is removed here. That a file is back now says nothing about the next moment. A
file that can't be read now, or whose folder or drive is away, waits. Home then shows the restore
with its reason and Try again now (``waiting_restores``).

0.9.10: a restore can also break off without a stop: the file is back, and the Library record or
the journal can't be written (a full drive). ``settle_broken_restore`` lets the files decide at
once. What it can't finish waits like the others, on Home and in Activity.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application import exact_files
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import path_present
from beatneat.application.companion_removal import companion_restore_staging
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleError,
    _stable_identity,
    project_restored_removal,
    restore_staging,
)
from beatneat.application.folder_art import FOLDER_ART_ARTIFACT, FolderArtJournal
from beatneat.application.removal_playlists import settle_playlist_restore
from beatneat.application.restored_file import kept_copy_notice
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel
from beatneat.platform_paths import managed_path

_STOPPED = "BeatNeat stopped during this restore."
_BROKE_OFF: Final = "This restore broke off after the file was back."
# Only a start or a retry that left the restore open writes this, or a restore that broke off. A
# restore that runs now has none.
_WAITING: Final = "interrupted_restore:"
# The marks that could not be written (a full drive), for as long as BeatNeat runs.
_UNWRITTEN: Final[dict[str, str]] = {}


class _NotYet(Exception):
    """The files can't answer now. The text says why, and what to do."""


class RestoreUnfinishedError(DuplicateRecycleError):
    """The file is back, or can't be read now, and its restore still waits."""


def _drive_full(error: BaseException) -> bool:
    from beatneat.application import data_move  # only when something failed

    return data_move._drive_full(error)


def plain_failure(error: BaseException) -> str:
    """Why a restore failed. A database error's own text is its SQL: nobody can use that."""
    if isinstance(error, (OSError, SQLAlchemyError)):
        if _drive_full(error):
            return "The drive is full. Free some space, then try again."
        if isinstance(error, SQLAlchemyError):
            return "BeatNeat couldn't write its own records. Try again."
    return str(error) or type(error).__name__


@dataclass(frozen=True, slots=True)
class WaitingRestore:
    operation_id: str
    occurred_at: datetime
    target: Path
    reason: str


@dataclass(frozen=True, slots=True)
class _File:
    """One file of an interrupted restore: where it belongs, its bytes, its other copy, and the
    hidden name under which the restore prepared it. ``mirror``: the other copy is the person's
    own backup copy, which no restore ever removes."""

    target: Path
    data: exact_files.Content
    copy: Path
    staging: Path
    mirror: bool = False

    def has(self, path: Path) -> bool:
        if not path_present(path):
            return False
        found = _stable_identity(path)
        return (found[0], found[2]) == self.data

    def _recovery_folder(self) -> Path:
        """The person's own folder. The ones below it go with the last copy in them."""
        own = (folder.parent for folder in self.copy.parents if folder.name.endswith("-recovery"))
        return next(own, self.copy.parent)

    def close(self, *, asked: bool, came_back: bool = False) -> tuple[bool, str]:
        """Whether the file is back, and what the person is told. Its hidden copy goes.

        ``asked``: the person wants an answer now, also while the folder is away. ``came_back``:
        it was seen in its place after this restore, so only its bytes are others now."""
        folder = self.target.parent
        away = not path_present(folder)
        if away and not asked:
            raise _NotYet(
                f'"{folder}" is missing. Put the folder back or connect its drive. Then choose '
                "Try again now."
            )
        back, there = self.has(self.target), path_present(self.target)
        kept = self.has(self.copy)
        if back or kept:
            with suppress(OSError):
                self.staging.unlink(missing_ok=True)
        if back:
            extra = kept and not self.mirror
            notice = kept_copy_notice(self.target, self.data, self.copy) if extra else ""
            if not kept and not self.mirror and not path_present(self._recovery_folder()):
                notice = (
                    "The recovery folder is missing. If it comes back, the recovery copy is at "
                    f'"{self.copy}".'
                )
            return True, f'"{self.target}" is back and verified. {notice}'.strip()
        what = "backup copy" if self.mirror else "recovery copy"
        if there and came_back:
            found = f'"{self.target}" is back, and it was changed since.'
            if kept:
                return False, (
                    f'{found} The {what} is at "{self.copy}". If you want the file as it was, move '
                    "the changed one away and restore again."
                )
            return False, f'{found} Scan "{folder}", so that the Library knows it.'
        if there:
            found, then = f'Another file is at "{self.target}".', "Move the other file away and "
        elif away:
            found = f'"{folder}" is missing, so BeatNeat can\'t see "{self.target}".'
            then = "Put the folder back. If the file is not in it, "
        else:
            found, then = f'"{self.target}" did not come back.', ""
        if kept:
            again = "restore again." if there else "restore it again."
            again = then + again if then else again.capitalize()
            return False, f'{found} The {what} is at "{self.copy}". {again}'
        state = "has changed" if path_present(self.copy) else "is missing"
        lost = f'The {what} at "{self.copy}" {state}, so BeatNeat can\'t restore it again.'
        if not self.has(self.staging):
            if there:
                # The recovery copy also goes when the file is back, just before the end.
                return False, (
                    f'A file is at "{self.target}". It was changed after this restore, or it is '
                    f"another one. {lost} If it is the wrong one, look for another backup of it."
                )
            return False, f"{found} {lost} Look for another backup of it."
        first = "Move the other file away first. " if there else ""
        return False, (
            f'{found} {lost} A whole copy is still at "{self.staging}". {first}'
            f'Rename it to "{self.target.name}".'
        )


def waiting_restores(factory: SessionFactory) -> list[WaitingRestore]:
    """The restores that a start or a retry had to leave open. No file is looked at."""
    with factory() as session:
        marks = {
            row.key.removeprefix(_WAITING): row.value
            for row in session.scalars(
                select(AppSettingModel).where(
                    AppSettingModel.key.startswith(_WAITING, autoescape=True)
                )
            )
        }
    marks = {**_UNWRITTEN, **marks}
    if not marks:
        return []
    store = DuplicateRecoveryEventStore(factory)
    return [
        WaitingRestore(
            event.operation_id,
            event.occurred_at,
            Path(str(event.payload["source_path"])),
            str(json.loads(marks[event.operation_id])["reason"]),
        )
        for event in (*store.interrupted_restores(), *store.pending_playlist_changes())
        if event.operation_id in marks
    ]


def retry_waiting_restore(factory: SessionFactory, operation_id: str) -> dict[str, str]:
    """Try again now on Home. An empty answer: no such restore waits."""
    if operation_id not in {item.operation_id for item in waiting_restores(factory)}:
        return {}
    settle_playlist_restore(factory, operation_id)
    recover_interrupted_restores(factory, asked=operation_id)
    last = DuplicateRecoveryEventStore(factory).load_operation(operation_id)[-1]
    outcome = {"COMPLETED": "committed", "FAILED": "recovery_required"}.get(last.event_type)
    detail = str(last.payload["message"])
    if outcome is None:
        outcome = "waiting"
        detail = next(
            (
                item.reason
                for item in waiting_restores(factory)
                if item.operation_id == operation_id
            ),
            detail,
        )
    return {"operation_id": operation_id, "outcome": outcome, "detail": detail}


def finish_waiting_restore_of(factory: SessionFactory, removal_id: str) -> dict[str, str]:
    """Before another restore of the same removal: settle the one that still waits."""
    store = DuplicateRecoveryEventStore(factory)
    for item in waiting_restores(factory):
        event = store.load_operation(item.operation_id)[0]
        removal = _removal(store, event)
        if removal is not None and removal.operation_id == removal_id:
            with availability.settling, availability.recovery_run():
                return retry_waiting_restore(factory, item.operation_id)
    return {}


def settle_broken_restore(
    factory: SessionFactory, operation_id: str, error: Exception, *, back: bool
) -> str:
    """A restore broke off just now. Its file decides, as at the next start.

    The restored bytes are at the name: the restore is finished, and the text says what the person
    needs to know. Otherwise it failed, and ``error`` is raised again. ``back``: whether the file
    can be there at all (nothing had the name before)."""
    store = DuplicateRecoveryEventStore(factory)
    event = store.load_operation(operation_id)[0]
    removal = _removal(store, event)
    closed, unread = False, None
    if back and removal is not None and path_present(Path(str(event.payload["source_path"]))):
        try:
            file = _file_of(event, removal)
            if file.has(file.target):
                _close_file(factory, store, event, removal, asked=True, opening=_BROKE_OFF)
                closed = True
        except _NotYet as reason:
            unread = str(reason)
        except (DuplicateRecycleError, OSError) as again:
            if availability.unavailable(again):
                unread = _cannot_read(event, again)
        except (KeyError, TypeError, ValueError):
            pass  # an incomplete record: the restore failed
    if closed:
        last = store.load_operation(operation_id)[-1]
        if last.event_type == "COMPLETED":
            return str(last.payload["message"])
        raise error
    if unread is not None:
        _wait(factory, event, unread, opening=_BROKE_OFF)
        raise RestoreUnfinishedError(unread) from error
    with suppress(SQLAlchemyError):  # then the next start closes it
        _finish(store, event, False, plain_failure(error), removal)
    raise error


def broken_playlist_restore(
    factory: SessionFactory, removal_id: str, error: Exception
) -> Exception:
    """A restore with playlists broke off and still waits: list it, and say what helps. Any other
    ``error`` is the answer as it is."""
    store = DuplicateRecoveryEventStore(factory)
    for event in store.pending_playlist_changes():
        details: Any = event.payload["details"]
        if (event.transaction_kind, details.get("parent_operation_id")) != (
            "duplicate_restore",
            removal_id,
        ):
            continue
        target = Path(str(event.payload["source_path"]))
        removal = _removal(store, event)
        try:
            back = removal is not None and _file_of(event, removal).has(target)
        except (DuplicateRecycleError, OSError, KeyError, TypeError, ValueError):
            back = True  # nobody can tell now
        if back:
            first = "Free some space on its drive. Then choose" if _drive_full(error) else "Choose"
            reason = f'"{target}" is back, but its playlists or its Library record are not. {first}'
        else:
            reason = f'Another file is at "{target}". Move it away. Then choose'
        reason += " Try again now."
        _wait(factory, event, reason, opening=_BROKE_OFF)
        return RestoreUnfinishedError(reason) if back else DuplicateRecycleError(reason)
    return error


def recover_interrupted_restores(factory: SessionFactory, *, asked: str | None = None) -> int:
    """Settle every interrupted restore, or only the one that the person ``asked`` for."""
    store = DuplicateRecoveryEventStore(factory)
    pending = [
        event for event in store.interrupted_restores() if asked in (None, event.operation_id)
    ]
    for event in pending:
        removal = _removal(store, event)
        if removal is None:
            _finish(store, event, False, f"{_STOPPED} Check the file and the recovery folder.")
            continue
        if not availability.drives_answer(event.payload, removal.payload):
            _wait(
                factory,
                event,
                "A drive or share of this restore did not answer. Connect it. Then choose Try "
                "again now.",
            )
            continue
        try:
            if removal.payload["details"].get("artifact") == FOLDER_ART_ARTIFACT:  # type: ignore[attr-defined]
                journal = FolderArtJournal(factory)
                _close_pictures(journal, event, removal.operation_id, asked=asked is not None)
            else:
                _close_file(factory, store, event, removal, asked=asked is not None)
        except _NotYet as reason:
            _wait(factory, event, str(reason))
        except (DuplicateRecycleError, OSError) as error:
            if availability.unavailable(error):
                _wait(factory, event, _cannot_read(event, error))
            else:
                _finish(store, event, False, f"{_STOPPED} {error}", removal)
        except (KeyError, TypeError, ValueError):
            message = f"{_STOPPED} Check the file and the recovery folder."
            _finish(store, event, False, message, removal)
    _forget_finished(factory)
    return len(pending)


def _cannot_read(event: DuplicateRecoveryEvent, error: BaseException) -> str:
    cause: BaseException | None = error
    while cause is not None and not getattr(cause, "filename", None):
        cause = cause.__cause__ or cause.__context__
    path = getattr(cause, "filename", None) or event.payload["source_path"]
    return (
        f'"{path}" can\'t be read. Allow your account to read it, or close the program that has it '
        "open. Then choose Try again now."
    )


def _wait(
    factory: SessionFactory, event: DuplicateRecoveryEvent, reason: str, *, opening: str = ""
) -> None:
    opening = opening or _opening(factory, event)
    value = json.dumps({"reason": reason, "opening": opening})
    _UNWRITTEN.pop(event.operation_id, None)
    try:
        with factory.begin() as session:
            session.merge(
                AppSettingModel(
                    key=_WAITING + event.operation_id, value=value, updated_at=datetime.now(UTC)
                )
            )
    except SQLAlchemyError:
        _UNWRITTEN[event.operation_id] = value


def _opening(factory: SessionFactory, event: DuplicateRecoveryEvent) -> str:
    """What ended this restore early: a stop, or something that broke while BeatNeat ran."""
    with factory() as session:
        mark = session.get(AppSettingModel, _WAITING + event.operation_id)
        value = _UNWRITTEN.get(event.operation_id) if mark is None else mark.value
    return str((json.loads(value) if value else {}).get("opening") or _STOPPED)


def _forget_finished(factory: SessionFactory) -> None:
    """A mark without an open restore shows nothing. It only goes."""
    with factory() as session:
        marks = set(
            session.scalars(
                select(AppSettingModel.key).where(
                    AppSettingModel.key.startswith(_WAITING, autoescape=True)
                )
            )
        )
    waiting = {item.operation_id for item in waiting_restores(factory)}
    for operation in set(_UNWRITTEN) - waiting:
        _UNWRITTEN.pop(operation, None)
    marks -= {_WAITING + operation for operation in waiting}
    if marks:
        with factory.begin() as session:
            for row in session.scalars(
                select(AppSettingModel).where(AppSettingModel.key.in_(sorted(marks)))
            ):
                session.delete(row)


def _removal(
    store: DuplicateRecoveryEventStore, event: DuplicateRecoveryEvent
) -> DuplicateRecoveryEvent | None:
    """The removal that this restore undoes. Before 0.9.2 a song's restore did not name it."""
    details = event.payload.get("details")
    parent = details.get("parent_operation_id") if isinstance(details, dict) else None
    if isinstance(parent, str):
        found = list(store.load_operation(parent))
    else:
        source = str(event.payload.get("source_path"))
        found = [
            *store.completed_for_source(transaction_kind="library_delete", source_path=source),
            *store.completed_for_source(transaction_kind="duplicate_remove", source_path=source),
        ]
    completed = [
        item
        for item in found
        if item.event_type == "COMPLETED"
        and item.sequence < event.sequence
        and isinstance(item.payload.get("details"), dict)
    ]
    return max(completed, key=lambda item: item.sequence, default=None)


def _close_file(
    factory: SessionFactory,
    store: DuplicateRecoveryEventStore,
    event: DuplicateRecoveryEvent,
    removal: DuplicateRecoveryEvent,
    *,
    asked: bool,
    opening: str = "",
) -> None:
    from beatneat.application.backup_copies import _restored_already, project_backup_restore

    opening = opening or _opening(factory, event)
    details: Any = removal.payload["details"]
    own: Any = event.payload.get("details") or {}
    file = _file_of(event, removal)
    target = file.target
    if _restored_already(factory, removal.operation_id, after=event.sequence):
        message = f'{opening} A later restore brought "{target}" back.'
        _finish(store, event, False, message, removal)
        return
    back, message = file.close(asked=asked, came_back=opening == _BROKE_OFF)
    facts_now: dict[str, object] = {}
    if back:
        size, modified, _digest = _stable_identity(target)
    try:
        if back and file.mirror:
            project_backup_restore(factory, target, details, original=bool(own.get("original")))
            facts_now["restored_modified_time_ns"] = modified  # for its Undo
        elif back and details.get("artifact") != "companion_file":
            try:
                project_restored_removal(
                    factory,
                    target,
                    details.get("prior_status"),
                    details.get("prior_error_message"),
                    identity=(size, modified),
                    evidence=details.get("prior_evidence"),
                )
            except DuplicateRecycleError:  # only a scan can make a new record
                message += f' The Library has no record of it. Scan "{target.parent}".'
        _finish(store, event, back, f"{opening} {message}", removal, facts_now)
    except (OSError, SQLAlchemyError) as error:
        if not back:
            raise
        first = "Free some space on its drive. Then choose" if _drive_full(error) else "Choose"
        raise _NotYet(
            f'"{target}" is back, but BeatNeat couldn\'t record that in its library. {first} '
            "Try again now."
        ) from error


def _file_of(event: DuplicateRecoveryEvent, removal: DuplicateRecoveryEvent) -> _File:
    details: Any = removal.payload["details"]
    own: Any = event.payload.get("details") or {}
    from_backup = own.get("source") == "backup_copy"
    facts = (
        (own["size_bytes"], own["sha256"], own["backup_path"])
        if from_backup
        else (details["size_bytes"], details["recovery_sha256"], details["recovery_path"])
    )
    companion = details.get("artifact") == "companion_file"
    staging = companion_restore_staging if companion else restore_staging
    target = Path(details["path"])
    return _File(
        target,
        (int(facts[0]), str(facts[1])),
        managed_path(Path(str(facts[2]))),
        staging(target, event.operation_id),
        mirror=from_backup,
    )


def _close_pictures(
    journal: FolderArtJournal, event: DuplicateRecoveryEvent, removal_id: str, *, asked: bool
) -> None:
    (operation,) = [
        item for item in journal.operations(removal_id) if item.operation_id == removal_id
    ]
    restored, blocked, notices = [], [], []
    for receipt in operation.remaining():
        if receipt.get("destination") != "managed_recovery":
            continue
        data = int(receipt["size_bytes"]), str(receipt["sha256"])
        copy = managed_path(Path(str(receipt["recovery_path"])))
        target = Path(str(receipt["path"]))
        file = _File(target, data, copy, restore_staging(target, event.operation_id))
        back, message = file.close(asked=asked)
        if not back:
            blocked.append({"path": str(file.target), "message": message})
            continue
        restored.append(str(receipt["path"]))
        if os.path.lexists(file.copy) or f'"{file.copy}"' in message:
            notices.append(message)
    journal.restore_finished(
        restore_id=event.operation_id,
        parent=operation,
        restored=restored,
        blocked=blocked,
        notices=[_STOPPED, *notices],
    )


def _finish(
    store: DuplicateRecoveryEventStore,
    event: DuplicateRecoveryEvent,
    done: bool,
    message: str,
    removal: DuplicateRecoveryEvent | None = None,
    facts: Mapping[str, object] | None = None,
) -> None:
    own = event.payload.get("details")
    parent = {} if removal is None else {"parent_operation_id": removal.operation_id}
    store.append(
        operation_id=event.operation_id,
        transaction_kind="duplicate_restore",
        event_type="COMPLETED" if done else "FAILED",
        source_path=str(event.payload["source_path"]),
        message=message,
        details={**(own if isinstance(own, dict) else {}), **parent, **(facts or {})},
        fields_set=() if done else None,
    )
