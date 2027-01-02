"""An Inbox folder beside a small synthetic library, on the same drive or on another one (0.9.13).

Everything here is invented and lives below the test's own folder."""

from __future__ import annotations

import errno
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from tests.naming_fixtures import NamedLibrary, named_library

from beatneat.application import duplicate_recycle, exact_files, filename_rename
from beatneat.application.filename_rename import FilenameRenamePreview, FilenameRenameReceipt
from beatneat.application.inbox_move import InboxMove
from beatneat.application.inbox_rules import InboxRules
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.inbox import InboxGrant

PLAIN = "{album_artist}/{album}/{disc_track} - {title}.mp3"


class Crash(BaseException):
    """The program stops here: nothing after this line runs."""


class Box:
    """An Inbox folder, the library its songs go to, and the permission a person gave for it."""

    def __init__(self, library: NamedLibrary, inbox: Path, backups: Path) -> None:
        self.library = library
        self.service = library.service
        self.root = library.root
        self.inbox = inbox
        self.backups = backups
        self.arrivals = NamedLibrary(library.service, inbox)
        self.rules = InboxRules(library.service.session_factory)
        self.move = InboxMove(library.service.session_factory)
        self.choose(destination=library.root)

    @property
    def grant(self) -> InboxGrant:
        """What the folder may do now. The person gives the permission when it asks for one."""

        if (grant := self.rules.grant(self.inbox)) is None:
            shown = self.rules.preview_permission(self.inbox)
            assert shown.problem is None, shown.problem
            self.rules.give_permission(self.inbox, shown.confirmation_id)
            grant = self.rules.grant(self.inbox)
        assert grant is not None
        return grant

    def choose(self, **values: Any) -> None:
        self.rules.change(self.inbox, values)

    def put(self, place: str, content: bytes | None = None) -> Path:
        path = self.inbox / place
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(place.encode() if content is None else content)
        return path

    def preview(self, songs: list[Path]) -> FilenameRenamePreview:
        return self.move.preview(tuple(songs), destination=self.root, grant=self.grant)

    def file(self, songs: list[Path]) -> FilenameRenameReceipt:
        plan = self.preview(songs).plan
        return self.move.execute(plan, confirmation_id=plan.plan_id, grant=self.grant)

    def tree(self) -> dict[str, tuple[bytes, int]]:
        """Every file of the Inbox and the library with its bytes and its time."""

        return {
            path.relative_to(self.root.parent).as_posix(): (
                path.read_bytes(),
                path.stat().st_mtime_ns,
            )
            for place in (self.root, self.inbox)
            for path in place.rglob("*")
            if path.is_file()
        }

    def files(self) -> dict[str, tuple[bytes, int]]:
        """The same, but a playlist that was written again may have a new time."""

        return {
            name: (data, 0 if name.endswith(".m3u8") else time)
            for name, (data, time) in self.tree().items()
        }

    def names(self) -> set[str]:
        return set(self.tree())

    def paths_in_library(self) -> set[str]:
        """What the Library lists as there."""

        with self.service.session_factory() as session:
            rows = session.scalars(
                select(InventoryRecordModel.path).where(
                    InventoryRecordModel.status != "unavailable"
                )
            )
            return {Path(path).relative_to(self.root.parent).as_posix() for path in rows}


@contextmanager
def inbox_box(tmp_path: Path, **settings: Any) -> Iterator[Box]:
    inbox = tmp_path / "Inbox"
    inbox.mkdir()
    with named_library(
        tmp_path, **{"naming_template": PLAIN, "intake_folders": [str(inbox)], **settings}
    ) as library:
        # The Inbox is saved separately. A music root inside an Inbox cannot be granted.
        yield Box(library, inbox, tmp_path / "backups")


def two_drives(monkeypatch: pytest.MonkeyPatch, *drives: Path) -> list[tuple[Path, Path]]:
    """Each of ``drives`` behaves as a drive of its own: nothing is renamed from one to another.
    Returns the renames that were refused."""

    refused: list[tuple[Path, Path]] = []

    def drive(path: Path) -> Path | None:
        found = [root for root in drives if Path(path).is_relative_to(root)]
        return max(found, key=lambda root: len(root.parts), default=None)

    def apart(source: Path, target: Path) -> None:
        if drive(source) != drive(target):
            refused.append((source, target))
            error = OSError(errno.EXDEV, "Another drive", str(target))
            if sys.platform == "win32":
                error = OSError(errno.EXDEV, "Another drive", str(source), 17, str(target))
            raise error

    def checked(function: Callable[..., Any]) -> Callable[..., Any]:
        def called(source: Path, target: Path, *rest: Any, **named: Any) -> Any:
            apart(Path(source), Path(target))
            return function(source, target, *rest, **named)

        return called

    monkeypatch.setattr(exact_files, "move", checked(exact_files.move))
    monkeypatch.setattr(exact_files, "move_by_number", checked(exact_files.move_by_number))
    monkeypatch.setattr(os, "rename", checked(os.rename))
    monkeypatch.setattr(os, "replace", checked(os.replace))
    return refused


class Stops:
    """Ends the program at the chosen step. Every change of a file or of the database is a step
    before and after it, and one in the middle of each copy. Once it has ended, nothing that would
    still run in a real process changes anything."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.count = 0
        self.at: int | None = None
        self.dead = False
        for module, name in (
            (exact_files, "move"),
            (exact_files, "move_by_number"),
            (exact_files, "retire"),
            (exact_files, "replace"),
            (exact_files, "publish_link"),
            (os, "unlink"),
            (os, "remove"),
            (os, "rmdir"),
            (os, "mkdir"),
        ):
            monkeypatch.setattr(module, name, self._around(getattr(module, name)))
        for owner in (filename_rename, duplicate_recycle):
            copy = owner._copy_from_stable_handle
            monkeypatch.setattr(owner, "_copy_from_stable_handle", self._half(copy))
        for name in ("before_commit", "after_commit"):
            event.listen(Session, name, self._commit)
        self.events = ("before_commit", "after_commit")

    def close(self) -> None:
        self.at, self.dead = None, False
        for name in self.events:
            event.remove(Session, name, self._commit)

    def arm(self, at: int) -> None:
        self.at, self.count, self.dead = at, 0, False

    def disarm(self) -> None:
        self.at, self.dead = None, False

    def point(self) -> None:
        if self.at is None:
            return
        self.count += 1
        if self.dead or self.count == self.at:
            self.dead = True
            raise Crash

    def _commit(self, _session: Session) -> None:
        self.point()

    def _around(self, function: Callable[..., Any]) -> Callable[..., Any]:
        def called(*args: Any, **named: Any) -> Any:
            self.point()
            done = function(*args, **named)
            self.point()
            return done

        return called

    def _half(self, function: Callable[..., Any]) -> Callable[..., Any]:
        def called(source: Path, target: Path, *rest: Any, **named: Any) -> Any:
            self.point()
            try:
                self.point()
            except Crash:
                Path(target).write_bytes(Path(source).read_bytes()[:50])
                raise
            done = function(source, target, *rest, **named)
            self.point()
            return done

        return called


@contextmanager
def stopping(monkeypatch: pytest.MonkeyPatch) -> Iterator[Stops]:
    made = Stops(monkeypatch)
    try:
        yield made
    finally:
        made.close()


__all__ = ["PLAIN", "Box", "Crash", "Stops", "inbox_box", "stopping", "two_drives"]
