"""Real transactions on synthetic drives whose file IDs cannot prove identity.

Each operation starts in its usual state, including a completed Apply before Undo.
A competing save changes one byte while preserving the size and modification time.
The transaction must keep that save and its own verified copy.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import count
from pathlib import Path

import pytest
from tests.unit.application import test_artwork_mutation as art
from tests.unit.application import test_v0865_apply_safety as tags
from tests.unit.application.test_duplicate_recycle import _record_current_path
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_v0773_rename_onto_removed_copy import _restore_receipt

from beatneat.application import duplicate_recycle as removal
from beatneat.application import filename_rename as rename
from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.metadata_mutation import MetadataMutationError, MetadataMutationExecutor
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.repositories import InventoryRepository

pytestmark = [
    pytest.mark.parametrize("drive", ["renumber", "no-id", "changing-id"]),
    pytest.mark.parametrize("competing_save", [False, True], ids=["exact", "different"]),
]


@contextmanager
def _drive(monkeypatch: pytest.MonkeyPatch, mode: str) -> Iterator[None]:
    """Change only the inode field. Keep nanosecond times and Windows attributes intact.

    Track a name change even when Windows renames by handle, bypassing os.rename.
    The handle sees the new number once the target name has been observed.
    """
    names: dict[tuple[int, int], str] = {}
    numbers: dict[tuple[int, int], int] = {}
    ids = count(2**60)
    changed = False

    def report(original):
        def look(path, *args, **kwargs):
            nonlocal changed
            info = original(path, *args, **kwargs)
            if not stat.S_ISREG(info.st_mode):
                return info
            if mode == "renumber":
                key = info.st_dev, info.st_ino
                if not isinstance(path, int):
                    name = os.path.normcase(os.path.abspath(os.fsdecode(path)))
                    if names.setdefault(key, name) != name:
                        numbers[key] = next(ids)
                        names[key] = name
                if key not in numbers:
                    return info
                number = numbers[key]
            else:
                number = 0 if mode == "no-id" else next(ids)
            changed = True
            fields, extra = info.__reduce__()[1]
            return os.stat_result((*fields[:1], number, *fields[2:]), extra)

        return look

    with monkeypatch.context() as patch:
        for function in ("stat", "lstat", "fstat"):
            patch.setattr(os, function, report(getattr(os, function)))
        yield
    assert changed, "the operation did not encounter the simulated drive"


def _other_save(path: Path) -> bytes:
    """Exchange the entry, preserving the size and mtime a quick check would see."""
    before = path.stat()
    data = path.read_bytes()
    different = data[:-1] + bytes([data[-1] ^ 1])
    other = path.with_name("other-program.tmp")
    other.write_bytes(different)
    os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
    other.stat()  # The drive sees the other program's name before its replace.
    os.replace(other, path)
    return different


@pytest.mark.parametrize("kind", ["apply", "cover"])
@pytest.mark.parametrize("undo", [False, True], ids=["write", "undo"])
def test_tag_and_cover_transactions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    drive: str,
    competing_save: bool,
    kind: str,
    undo: bool,
) -> None:
    if kind == "apply":
        store, manifest, source = tags._in_place_manifest(tmp_path, "drive")
        backup_root = manifest.backup_path.parent
        error = MetadataMutationError

        def write():
            return tags._apply(store, manifest)

        def revert(receipt):
            tags._complete_projection(store, receipt.operation_id)
            return lambda: MetadataMutationExecutor(event_store=store).undo(receipt)

    else:
        source = art._source_mp3(tmp_path / "music" / "song.mp3")
        executor, proof, auth, store = art._authorized_executor(tmp_path, source)
        backup_root = tmp_path / "backups"
        error = ArtworkMutationError

        def write():
            return executor.apply(
                source=source,
                artwork=art.EmbeddedArtwork(art._PNG, "image/png"),
                backup_directory=backup_root,
                provenance=proof,
                authorization=auth,
            )

        def revert(receipt):
            art._finalize_projection(store, receipt.operation_id)
            return lambda: executor.undo(receipt.operation_id)

    original = source.read_bytes()
    action = revert(write()) if undo else write
    if undo:
        assert source.read_bytes() != original
    arrivals = []
    replace = os.replace

    def publish(staged, target, **kwargs):
        replace(staged, target, **kwargs)
        if competing_save and Path(target) == source and not arrivals:
            # Our competing replace must bypass this hook.
            with monkeypatch.context() as save:
                save.setattr(os, "replace", replace)
                arrivals.append(_other_save(source))

    monkeypatch.setattr(os, "replace", publish)
    with _drive(monkeypatch, drive):
        if competing_save:
            with pytest.raises(error):
                action()
        else:
            action()
    if competing_save:
        assert arrivals == [source.read_bytes()]
    elif undo:
        assert source.read_bytes() == original
    else:
        assert source.read_bytes() != original
    assert any(p.is_file() and p.read_bytes() == original for p in backup_root.rglob("*"))


@pytest.mark.parametrize("undo", [False, True], ids=["rename", "undo"])
def test_rename_transaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    drive: str,
    competing_save: bool,
    undo: bool,
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(factory, tmp_path / "library")
    original = source.read_bytes()
    service = rename.FilenameRenameService(factory)
    plan = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    target = plan.members[0].target_path
    if undo:
        receipt = service.execute(plan, confirmation_id=plan.plan_id)
        source, target = target, source
    arrivals = []
    publish = rename._publish_without_replace

    def publish_then_save(stage, destination, **kwargs):
        publish(stage, destination, **kwargs)
        if competing_save and destination == target and not arrivals:
            arrivals.append(_other_save(target))

    monkeypatch.setattr(rename, "_publish_without_replace", publish_then_save)

    def run():
        if undo:
            service.undo(receipt.operation_id)
        else:
            service.execute(plan, confirmation_id=plan.plan_id)

    with _drive(monkeypatch, drive):
        if competing_save:
            with pytest.raises(rename.FilenameRenameError):
                run()
        else:
            run()
    if competing_save:
        assert arrivals == [target.read_bytes()]
        assert source.read_bytes() == original
    else:
        assert not source.exists() and target.read_bytes() == original
    with factory() as session:
        current = InventoryRepository(session).get_by_path(source if competing_save else target)
    assert current is not None and current.fingerprint == "synthetic-fingerprint"


@pytest.mark.parametrize("restore", [False, True], ids=["remove", "restore"])
def test_managed_removal_transaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    drive: str,
    competing_save: bool,
    restore: bool,
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "song.mp3"
    original = b"managed recovery bytes"
    source.write_bytes(original)
    _record_current_path(factory, source)
    recovery = tmp_path / "managed"
    service = removal.RecoverableFileRemovalService(factory)
    if restore:
        receipt = _restore_receipt(service.remove(path=source, recovery_directory=recovery))
        assert not source.exists()
    copy = removal._copy_verified
    identity = removal._stable_identity
    arrivals = []

    def copied(path, destination, **options):
        digest = copy(path, destination, **options)
        if not restore and path == source:
            # Change the source only once a complete recovery copy exists.
            if competing_save:
                arrivals.append(_other_save(source))
            elif drive == "renumber":
                moved = source.rename(source.with_name("moved.mp3"))
                moved.stat()
                moved.rename(source)
        return digest

    def published(path):
        if restore and competing_save and path == source and source.exists() and not arrivals:
            arrivals.append(_other_save(source))
        return identity(path)

    monkeypatch.setattr(removal, "_copy_verified", copied)
    monkeypatch.setattr(removal, "_stable_identity", published)

    def run():
        if restore:
            removal.DuplicateRecycleService(factory).restore(receipt)
        else:
            service.remove(path=source, recovery_directory=recovery)

    with _drive(monkeypatch, drive):
        if competing_save:
            with pytest.raises(removal.DuplicateRecycleError):
                run()
        else:
            run()
    if competing_save:
        assert arrivals == [source.read_bytes()]
    elif restore:
        assert source.read_bytes() == original
    else:
        assert not source.exists()
    copies = [p.read_bytes() for p in recovery.rglob(source.name)]
    # Only a lasting number proves that the restored song is still there.
    released = restore and not competing_save and drive not in {"no-id", "changing-id"}
    assert copies == ([] if released else [original])
    with factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None
    unavailable = competing_save if restore else not competing_save
    assert (record.status == "unavailable") == unavailable


def test_shared_copy_rollback_on_a_drive_that_rounds_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str, competing_save: bool
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    root = tmp_path / "library"
    moving = _seed_track(factory, root, name="incoming/one.mp3")
    _seed_track(factory, root, name="incoming/two.mp3")
    image = moving.with_name("Folder.jpg")
    image.write_bytes(b"shared art")
    service = rename.FilenameRenameService(factory)
    plan = service.preview(
        (moving,),
        naming_template="{album}/{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    (copy,) = plan.companion_moves
    target = copy.target_path
    alias = target.with_name("cover.png")
    publish = rename._publish_without_replace
    publish_image = rename._publish_album_copy
    recoveries = []

    def round_at_publication(stage, destination, **kwargs):
        publish(stage, destination, **kwargs)
        if destination == target:
            info = target.lstat()
            tick = 2_000_000_000
            rounded = info.st_mtime_ns // tick * tick
            os.utime(target, ns=(info.st_atime_ns, rounded))

    def interrupt(move, backup_root, operation_id):
        published = publish_image(move, backup_root, operation_id)
        recoveries.append(published.move_to_target.source.path)
        if competing_save:
            # An editor saves the same bytes in place on the next two-second tick.
            info = target.lstat()
            target.write_bytes(image.read_bytes())
            os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
        alias.write_bytes(b"new cover")
        return published

    monkeypatch.setattr(rename, "_publish_without_replace", round_at_publication)
    monkeypatch.setattr(rename, "_publish_album_copy", interrupt)
    with _drive(monkeypatch, drive), pytest.raises(rename.FilenameRenameError) as error:
        service.execute(plan, confirmation_id=plan.plan_id)
    (recovery,) = recoveries
    assert moving.is_file() and alias.read_bytes() == b"new cover"
    assert image.read_bytes() == b"shared art"
    event = FilenameRenameEventStore(factory).list_recent(limit=1)[0]
    if competing_save:
        assert error.value.code == "filename_rename_recovery_required"
        assert event.event_type == "RECOVERY_REQUIRED"
        assert target.read_bytes() == image.read_bytes() and not recovery.exists()
    else:
        assert error.value.code == "filename_rename_rolled_back"
        assert event.event_type == "ROLLED_BACK"
        assert not target.exists() and recovery.read_bytes() == image.read_bytes()
