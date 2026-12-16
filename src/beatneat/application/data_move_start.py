"""A note requests a question on a later desktop start. It never authorizes a move.

Keep this small. Normal startup checks file names. No SQLite, installer or Qt
imports are needed until the user has a pending request or a move to report.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from beatneat import __version__, data_folders, platform_paths
from beatneat.file_locations import DataFolderStartupError

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

    from beatneat.application.data_move import MovePlan
    from beatneat.db.engine import SessionFactory

_LATER = ".beatneat-move-later"
_SETUP = "BEATNEAT_SETUP_DESKTOP"
_PAUSE = (
    "pending-database-restore.json",
    "pending-database-compaction.json",
    "server-restart-pending.json",
)


@dataclass(frozen=True, slots=True)
class Request:
    old: Path
    new: Path
    back: bool

    @property
    def source(self) -> Path:
        return self.new if self.back else self.old

    @property
    def path(self) -> Path:
        key = sha256(
            b"\0".join((os.fsencode(self.old), os.fsencode(self.new), __version__.encode()))
        ).hexdigest()
        action = "return" if self.back else "move"
        return self.source / f".beatneat-{action}-ask-{key}"


def available(old: Path, new: Path) -> Request | None:
    """Check the names for Settings. A move has separate, stricter checks."""
    if old.is_dir() and not os.path.lexists(new):
        item = Request(old, new, False)
    elif old.is_file() and new.is_dir() and (new / ".beatneat-library.json").is_file():
        item = Request(old, new, True)
    else:
        return None
    if (
        item.source.is_symlink()
        or item.source.is_junction()
        or not (item.source / "inventory.sqlite3").is_file()
        or os.path.lexists(data_folders.choice_file(old, new))
    ):
        return None
    return item


def _marked(path: Path) -> bool:
    try:
        entry = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(entry.st_mode) and entry.st_size == 0 and entry.st_nlink == 1


def _mark(path: Path) -> None:
    if not _marked(path):
        try:
            data_folders._publish_choice(path, b"")
        except (OSError, DataFolderStartupError) as exc:
            from beatneat.application.data_move import (
                TemporaryMoveError,
                _drive_full,
                _space_status,
            )

            if _drive_full(exc):
                raise TemporaryMoveError(
                    f"{_space_status(path.parent)} BeatNeat needs room for one empty file. "
                    "Free some space and try again."
                ) from exc
            raise
    if not _marked(path):
        raise DataFolderStartupError("BeatNeat couldn't save your request. Try again in Settings.")


def request(old: Path, new: Path) -> None:
    """Only ask on next clean start. No background process can accept the offer."""
    item = available(old, new)
    if not item:
        raise DataFolderStartupError("The folders changed. Open BeatNeat again to check them.")
    _mark(item.path)


def retry(item: Request) -> None:
    """A move may have consumed the note. Ask again only in the reviewed direction."""
    if available(item.old, item.new) != item:
        raise DataFolderStartupError("The folders changed. Open BeatNeat again to check them.")
    _mark(item.path)


def pending(old: Path, new: Path) -> Request | None:
    if os.environ.get(_SETUP) == "1":
        return None
    item = available(old, new)
    if (
        item
        and _marked(item.path)
        and not any(os.path.lexists(item.source / name) for name in _PAUSE)
    ):
        return item
    return None


def dismiss(item: Request) -> None:
    """Later survives upgrades. An explicit Settings request can always ask again."""
    if pending(item.old, item.new) != item:
        raise DataFolderStartupError("The request changed. Reopen BeatNeat to check it.")
    _mark(item.source / _LATER)
    if _marked(item.path):
        item.path.unlink()


def arm(
    old: Path,
    new: Path,
    root: Path,
    *,
    guide_waits: Callable[[], bool],
    safe_mode: bool = False,
    first_install: bool = False,
    restored: bool = False,
) -> None:
    """Arm only once from an open, healthy desktop. No question at this start."""
    if (
        safe_mode
        or first_install
        or restored
        or root != old
        or os.environ.get(_SETUP) == "1"
        or os.path.lexists(root / _LATER)
        or os.path.lexists(root / f".beatneat-returned-{__version__}")
        or any(os.path.lexists(root / name) for name in _PAUSE)
    ):
        return
    item = available(old, new)
    if item and not item.back and not os.path.lexists(item.path) and not guide_waits():
        request(old, new)


def ask(item: Request) -> QApplication:
    from beatneat.ui.data_move import ask_to_move

    return ask_to_move(item)


def summary(source: Path, destination: Path, *, back: bool) -> str:
    action = "To move it again" if back else "To move it back"
    return (
        f"Moved your library's data from {source} to {destination}. "
        f"{action}, open Settings > Updates and diagnostics."
    )


def _arrival(path: Path, *, back: bool) -> Path:
    return path / (".beatneat-arriving-back" if back else ".beatneat-arriving")


def note_arrival(plan: MovePlan) -> None:
    """Prepare evidence in the moving folder. It has meaning only at the destination."""
    path = _arrival(plan.source, back=plan.back)
    if not os.path.lexists(path):
        data_folders._publish_choice(path, (plan.identifier + uuid4().hex).encode())
    _read_event(path, plan.identifier)
    if plan.back:
        _mark(plan.source / f".beatneat-returned-{__version__}")


def _read_event(path: Path, identifier: str) -> str:
    item = path.lstat()
    if stat.S_ISREG(item.st_mode) and item.st_size == 64 and item.st_nlink == 1:
        data_folders.verify_file_location(path)
        with path.open("rb") as stream:
            data = stream.read(65)
            if (
                os.path.samestat(item, os.fstat(stream.fileno()))
                and len(data) == 64
                and data.startswith(identifier.encode())
                and all(c in b"0123456789abcdef" for c in data)
            ):
                return data[32:].decode("ascii")
    raise DataFolderStartupError("BeatNeat couldn't check the record of your move.")


def record_arrival(old: Path, new: Path, root: Path, factory: SessionFactory) -> None:
    """Append the same result shown on the desktop, once writing is available."""
    back = root == old
    path = _arrival(root, back=back)
    if not path.is_file() or root not in (old, new):
        return
    import json

    from sqlalchemy import select

    from beatneat.application.maintenance_activity import MAINTENANCE_SCOPE, MaintenanceActivity
    from beatneat.db.models import AppSettingModel, WorkflowActivityEventModel

    with factory() as session:
        row = session.get(AppSettingModel, "database-identity-v1")
        if not row:
            return
        identifier = json.loads(row.value)["id"]
    if not isinstance(identifier, str) or len(identifier) != 32:
        return
    if back:
        if os.path.lexists(new) or not (old / ".beatneat-moved-back").is_file():
            return
    elif not data_folders.exact_notice(old, new):
        return
    original = path.lstat()
    operation = _read_event(path, identifier)
    message = summary(new if back else old, root, back=back)
    job = MaintenanceActivity(factory, "Move library data", "Move library data", operation)
    model = WorkflowActivityEventModel
    with factory() as session:
        recorded = session.scalar(select(model).where(model.operation_id == operation).limit(1))
        if recorded and (
            recorded.operation_kind != "tool_run"
            or recorded.event_type != "COMPLETED"
            or recorded.source_path != MAINTENANCE_SCOPE + job.scope
            or recorded.message != " ".join(message.split())[:4096]
        ):
            return
    # A crash can occur after committing Activity but before removing this exact note.
    if (recorded or job.record("COMPLETED", message)) and (
        _read_event(path, identifier) == operation and os.path.samestat(original, path.lstat())
    ):
        path.unlink()


def desktop_ready(
    root: Path, factory: SessionFactory, *, first_install: bool, restored: bool
) -> None:
    """Called on the startup worker, after the desktop has the writer lease."""
    if not platform_paths.has_admitted_paths():
        return
    old, new = (p.data_dir for p in platform_paths.platform_data_families())
    if root not in (old, new):
        return
    from sqlalchemy.exc import SQLAlchemyError

    def waiting() -> bool:
        from beatneat.db.models import AppSettingModel

        with factory() as session:
            mark = session.get(AppSettingModel, "ui-first-start-v1")
            return mark is not None and mark.value == "waiting"

    # Reports and reminders are advisory. A failure must not prevent opening the library.
    with suppress(
        OSError, DataFolderStartupError, ValueError, TypeError, KeyError, SQLAlchemyError
    ):
        record_arrival(old, new, root, factory)
        arm(old, new, root, guide_waits=waiting, first_install=first_install, restored=restored)
