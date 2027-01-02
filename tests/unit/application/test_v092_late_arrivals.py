"""Another program saves its own version at the new name right after BeatNeat's move.

Its file belongs to the person. It stays under the name where it was saved, then and after the
next start. It never goes back under one of BeatNeat's hidden names.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_duplicate_recycle import _record_current_path
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_v0773_rename_onto_removed_copy import _restore_receipt

from beatneat.application import duplicate_recycle as removal
from beatneat.application import exact_files
from beatneat.application import filename_rename as rename
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.engine import create_database, create_session_factory
from beatneat.filesystem import no_replace

_TAGS = b"MY NEW TAGS"


def _planned(tmp_path: Path, factory: Any, *, album: bool) -> tuple[Any, Any, Path]:
    root = tmp_path / "library"
    source = _seed_track(factory, root, name="incoming/one.mp3" if album else "original.mp3")
    if album:
        _seed_track(factory, root, name="incoming/two.mp3")
        source.with_name("Folder.jpg").write_bytes(b"shared art")
    service = rename.FilenameRenameService(factory)
    plan = service.preview(
        (source,),
        naming_template="{album}/{title}.mp3" if album else "{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    return service, plan, source


def _operation(
    kind: str, tmp_path: Path, factory: Any
) -> tuple[Callable[[], object], Path, Path | None]:
    """The change itself, the name where it puts a file, and the name that the file has before."""
    if kind == "restore":
        target = tmp_path / "library" / "song.mp3"
        target.parent.mkdir()
        target.write_bytes(b"managed recovery bytes")
        _record_current_path(factory, target)
        service = removal.RecoverableFileRemovalService(factory)
        receipt = _restore_receipt(
            service.remove(path=target, recovery_directory=tmp_path / "managed")
        )
        return lambda: removal.DuplicateRecycleService(factory).restore(receipt), target, None
    if kind == "case-only rename":
        old = tmp_path / "library" / "song.mp3"
        old.parent.mkdir()
        old.write_bytes(b"case only bytes")
        target = old.with_name("Song.mp3")
        member = rename.FilenameRenameMember(
            rename.capture_source_identity(old), target, old.parent
        )
        move = rename.FilenameRenameService._move_member
        folders = rename.MoveFolders([old.parent])
        return lambda: move(member, operation_id="0" * 32, folders=folders), target, None
    service, plan, source = _planned(tmp_path, factory, album=kind == "album picture")
    if kind == "album picture":
        (picture,) = plan.companion_moves
        return (
            lambda: service.execute(plan, confirmation_id=plan.plan_id),
            picture.target_path,
            picture.source.path,
        )
    target = plan.members[0].target_path
    if kind == "rename":
        return lambda: service.execute(plan, confirmation_id=plan.plan_id), target, source
    receipt = service.execute(plan, confirmation_id=plan.plan_id)
    return lambda: service.undo(receipt.operation_id), source, target


def _songs(tmp_path: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}


@pytest.mark.parametrize(
    "kind", ["rename", "rename undo", "case-only rename", "restore", "album picture"]
)
@pytest.mark.parametrize(
    "moment",
    [
        pytest.param(
            "during the move",
            marks=pytest.mark.skipif(
                os.name == "nt", reason="Windows keeps the moved file open. Nobody can replace it."
            ),
        ),
        "after the move",
    ],
)
def test_a_version_saved_at_the_new_name_stays_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, moment: str
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    action, target, old = _operation(kind, tmp_path, factory)
    original = None if old is None else old.read_bytes()
    saved: list[bytes] = []

    def save(name: Path) -> None:
        if Path(name) == target and not saved:
            saved.append(target.read_bytes() + _TAGS)
            own = tmp_path / "other program.tmp"
            own.write_bytes(saved[0])
            os.replace(own, target)

    def then(function: Callable[..., Any], *, name: int = 1) -> Callable[..., Any]:
        def call(*args: Any, **options: Any) -> Any:
            result = function(*args, **options)
            save(args[name])
            return result

        return call

    with monkeypatch.context() as patch:
        if moment == "during the move":
            patch.setattr(no_replace, "move_posix", then(no_replace.move_posix))
            patch.setattr(os, "link", then(os.link))
        else:
            patch.setattr(exact_files, "move", then(exact_files.move))
        with pytest.raises((rename.FilenameRenameError, removal.DuplicateRecycleError, OSError)):
            action()

    assert saved, "the operation did not put a file at the new name"
    for _look in ("now", "after the next start"):
        songs = _songs(tmp_path)
        assert [path for path, data in songs.items() if data == saved[0]] == [target]
        if old is not None:
            assert songs.get(old) == original
        recover_media_transactions(factory)
