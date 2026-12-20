"""Close each restore that a stop interrupted (0.9.2).

A restore first journals ``STARTED``. After a stop it stayed there, and a second try found the
file at its own name and refused it as occupied. Now the next start lets the files decide:

* the restored bytes are at the name: the restore is finished;
* the name is free: nothing came back, and the restore can be asked again;
* another file has the name: the text says where the original is and what to do.

No recovery copy is removed here. That a file is back now says nothing about the next moment. A
file that can't be read now, or whose folder or drive is away, waits. Home then shows the restore
with its reason and Try again now (``waiting_restores``).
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
from beatneat.application.restored_file import kept_copy_notice
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel
from beatneat.platform_paths import managed_path

_STOPPED = "BeatNeat stopped during this restore."
# Only a start or a retry that left the restore open writes this. A restore that runs now has none.
_WAITING: Final = "interrupted_restore:"


class _NotYet(Exception):
    """The files can't answer now. The text says why, and what to do."""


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

    def close(self, *, asked: bool) -> tuple[bool, str]:
        """Whether the file is back, and what the person is told. Its hidden copy goes.

        ``asked``: the person wants an answer now, also while the folder is away."""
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
    if not marks:
        return []
    return [
        WaitingRestore(
            event.operation_id,
            event.occurred_at,
            Path(str(event.payload["source_path"])),
            str(json.loads(marks[event.operation_id])["reason"]),
        )
        for event in DuplicateRecoveryEventStore(factory).interrupted_restores()
        if event.operation_id in marks
    ]


def retry_waiting_restore(factory: SessionFactory, operation_id: str) -> dict[str, str]:
    """Try again now on Home. An empty answer: no such restore waits."""
    if operation_id not in {item.operation_id for item in waiting_restores(factory)}:
        return {}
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


def _wait(factory: SessionFactory, event: DuplicateRecoveryEvent, reason: str) -> None:
    with factory.begin() as session:
        session.merge(
            AppSettingModel(
                key=_WAITING + event.operation_id,
                value=json.dumps({"reason": reason}),
                updated_at=datetime.now(UTC),
            )
        )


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
    marks -= {_WAITING + item.operation_id for item in waiting_restores(factory)}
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
) -> None:
    from beatneat.application.backup_copies import _restored_already, project_backup_restore

    details: Any = removal.payload["details"]
    own: Any = event.payload.get("details") or {}
    target = Path(details["path"])
    if _restored_already(factory, removal.operation_id):
        message = f'{_STOPPED} A later restore brought "{target}" back.'
        _finish(store, event, False, message, removal)
        return
    from_backup = own.get("source") == "backup_copy"
    facts = (
        (own["size_bytes"], own["sha256"], own["backup_path"])
        if from_backup
        else (details["size_bytes"], details["recovery_sha256"], details["recovery_path"])
    )
    companion = details.get("artifact") == "companion_file"
    staging = companion_restore_staging if companion else restore_staging
    back, message = _File(
        target,
        (int(facts[0]), str(facts[1])),
        managed_path(Path(str(facts[2]))),
        staging(target, event.operation_id),
        mirror=from_backup,
    ).close(asked=asked)
    facts_now: dict[str, object] = {}
    if back and from_backup:
        project_backup_restore(factory, target, details, original=bool(own.get("original")))
        facts_now["restored_modified_time_ns"] = _stable_identity(target)[1]  # for its Undo
    elif back and not companion:
        size, modified, _digest = _stable_identity(target)
        project_restored_removal(
            factory,
            target,
            details.get("prior_status"),
            details.get("prior_error_message"),
            identity=(size, modified),
        )
    _finish(store, event, back, f"{_STOPPED} {message}", removal, facts_now)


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
