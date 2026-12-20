"""Second review of T1059 (0.8.67): waiting and stopped groups. Synthetic files only."""

import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from tests.unit.application import test_pending_bulk_recovery as bulk
from tests.unit.application import test_v0760_bounded_staging as staging

from beatneat.application import file_recovery, volume_reachability
from beatneat.application.backup_retention import (
    BackupRetentionService,
    kept_for_interrupted_words,
)
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.application.interrupted_stage import (
    recorded_disposal,
    set_aside_interrupted_stage,
)
from beatneat.application.interrupted_stage_cleanup import _receipt
from beatneat.application.metadata_mutation import MetadataMutationExecutor, receipt_from_event
from beatneat.application.mutation_plan import build_mutation_manifest
from beatneat.application.pending_file_recovery import waiting_entries
from beatneat.application.recovery_check import RecoveryCheckService
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def _originals(files, head):
    """The bytes each song had before the Bulk Apply, from its backup."""
    return [
        Path(str(files.load_transaction(op)[0].payload["backup"])).read_bytes()
        for op in head.payload["member_operation_ids"]
    ]


@pytest.mark.parametrize("given_up", [False, True])
def test_clearing_backups_keeps_the_originals_a_waiting_bulk_undo_needs(
    tmp_path, monkeypatch, given_up
):
    """The drive is away, the Bulk Undo waits. The person clears the backups meanwhile.

    The members' Applies are finished, so each backup counts as no longer needed. ``given_up``:
    the Undo was marked as resolved before, and the person takes the mark back after.
    """
    groups, files, head, paths = bulk._interruption(tmp_path, 0, terminal=False)
    factory = groups.session_factory
    try:
        originals = _originals(files, head)
        with monkeypatch.context() as patch:
            patch.setattr(volume_reachability, "volume_answers", lambda *_a, **_k: False)
            assert not bulk._recover(groups, files).recovery_required
        assert waiting_entries(factory)
        checks = RecoveryCheckService(factory)
        if given_up:
            checks.mark_resolved(head.operation_id, checks.check(head.operation_id).facts_token)
        service = BackupRetentionService(factory)
        root = next(p for p in (tmp_path / "backups", tmp_path / "planned-backups") if p.is_dir())
        plan = service.preview_clear(backup_root=root)
        assert plan.kept_for_interrupted == len(paths)
        assert kept_for_interrupted_words(plan.kept_for_interrupted) == (
            "2 backups stay, because a change that is not finished still needs them"
        )
        for scope in ("no_longer_needed", "undo_copies"):
            later = datetime.now(UTC) + timedelta(days=60)
            old = service.preview(backup_root=root, retention_days=1, scope=scope, now=later)
            assert not old.entries and old.kept_for_interrupted == len(paths)
        service.execute_clear(plan, destination="permanent")
        if given_up:
            checks.undo(head.operation_id)
        bulk._recover(groups, files)  # the drive is there again
        assert [path.read_bytes() for path in paths] == originals, (
            f"{plan.operation_count} of {len(paths)} originals were offered for clearing"
        )
        # The batch has ended. Its backups are like any other now.
        plan = service.preview_clear(backup_root=root)
        assert (plan.operation_count, plan.kept_for_interrupted) == (len(paths), 0)
    finally:
        factory.kw["bind"].dispose()


@pytest.mark.parametrize("given_up", [False, True])
def test_a_stopped_bulk_undo_ends_when_the_person_put_the_last_song_back(
    tmp_path, monkeypatch, given_up
):
    """The Bulk Undo stopped after one of two songs. The person undoes the other one alone.

    ``given_up``: it was waiting and marked as resolved, and the person takes the mark back.
    """
    groups, files, head, paths = bulk._interruption(tmp_path, 1, terminal=not given_up)
    factory = groups.session_factory
    checks = RecoveryCheckService(factory)
    try:
        if given_up:
            with monkeypatch.context() as patch:
                patch.setattr(volume_reachability, "volume_answers", lambda *_a, **_k: False)
                bulk._recover(groups, files)
            checks.mark_resolved(head.operation_id, checks.check(head.operation_id).facts_token)
        else:
            # One song is not back yet. Neither the program nor the database closes the group.
            assert not bulk._recover(groups, files).settled
            with factory.kw["bind"].begin() as db, pytest.raises(IntegrityError):
                bulk._raw_commit(db, head)
        first = files.load_transaction(head.payload["member_operation_ids"][0])
        undone = MetadataMutationExecutor(event_store=files).undo(receipt_from_event(first[-1]))
        bulk._complete_projection(files, undone.operation_id)
        assert [path.read_bytes() for path in paths] == _originals(files, head)
        if given_up:
            checks.undo(head.operation_id)
        bulk._recover(groups, files)
        assert groups.load_transaction(head.operation_id)[-1].event_type == "RECOVERED_COMMITTED"
        left = [
            f"{item.detail} {checks.check(item.operation_id).refusal}"
            for item in checks._attention.inspect().items
        ]
        assert not left, left[0]
    finally:
        factory.kw["bind"].dispose()


@pytest.mark.skipif(os.name != "nt", reason="Windows share modes")
def test_a_bulk_apply_waits_for_its_staged_copy_in_use(tmp_path, monkeypatch):
    """A scanner has the hidden staged copy open while the program starts.

    The song's own change is judged "recovery required", and so the group is given up: one song
    keeps the new tags, the other two the old ones.
    """
    factory, plan = bulk._setup_plan(tmp_path, count=3)
    groups = bulk.BulkFileTransactionEventStore(factory)
    files = FileTransactionEventStore(factory)
    paths = [member.manifest.source.path for member in plan.members]
    original = [path.read_bytes() for path in paths]
    batch = bulk.BulkMetadataMutationExecutor(
        event_store=groups,
        file_event_store=files,
        project=lambda op: bulk._complete_projection(files, op),
    )
    append, prepared = FileTransactionEventStore.append, []

    def stop(store, **kwargs):
        event = append(store, **kwargs)
        if event.event_type == "PREPARED":
            prepared.append(event)
            if len(prepared) == 2:
                raise SystemExit("the PC lost power")
        return event

    try:
        with monkeypatch.context() as patch:
            patch.setattr(FileTransactionEventStore, "append", stop)
            with pytest.raises(SystemExit):
                batch.apply(plan=plan, authorization=bulk._authorize(plan))
        with open(prepared[1].payload["staged"], "rb"):
            recover_file_transactions(files)
            bulk._recover(groups, files)
        for _ in range(2):  # nothing is in use any more
            recover_file_transactions(files)
            bulk._recover(groups, files)
        changed = sum(p.read_bytes() != o for p, o in zip(paths, original, strict=True))
        assert changed == 0, f"{changed} of {len(paths)} songs keep the new tags for good"
    finally:
        factory.kw["bind"].dispose()


def test_a_bulk_apply_ends_whole_after_a_second_power_loss_in_the_recovery(tmp_path, monkeypatch):
    """Power goes while the second song's backup is copied, and again while the recovery moves
    that unfinished backup away. Its half copy in the recovery folder then blocks every start."""
    factory, plan = bulk._setup_plan(tmp_path, count=3)
    groups = bulk.BulkFileTransactionEventStore(factory)
    files = FileTransactionEventStore(factory)
    paths = [member.manifest.source.path for member in plan.members]
    original = [path.read_bytes() for path in paths]
    batch = bulk.BulkMetadataMutationExecutor(
        event_store=groups,
        file_event_store=files,
        project=lambda op: bulk._complete_projection(files, op),
    )
    name = plan.members[1].manifest.backup_path.name
    copy = shutil.copyfileobj

    def half(source, destination, length=0):
        if Path(str(getattr(destination, "name", ""))).name != name:
            return copy(source, destination, length)
        data = source.read()
        destination.write(data[: len(data) // 2])
        destination.flush()
        raise SystemExit("the PC lost power")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(shutil, "copyfileobj", half)
            with pytest.raises(SystemExit):
                batch.apply(plan=plan, authorization=bulk._authorize(plan))
            with pytest.raises(SystemExit):
                recover_file_transactions(files)
        for _ in range(3):
            recover_file_transactions(files)
            bulk._recover(groups, files)
        changed = sum(p.read_bytes() != o for p, o in zip(paths, original, strict=True))
        assert changed == 0, f"{changed} of {len(paths)} songs keep the new tags for good"
        assert not waiting_entries(factory)
        # The half copy in the recovery folder stays, and the whole one has a name of its own.
        kept = {p.name for p in tmp_path.rglob("interrupted-stage/*/*")}
        assert kept == {name, f"2-{name}", "receipt.json"}
    finally:
        factory.kw["bind"].dispose()


@pytest.mark.parametrize("cut_off", [(), ("copy",), ("receipt",), ("copy", "receipt")])
def test_a_part_in_the_recovery_folder_stops_no_later_recovery(tmp_path, cut_off):
    staged = tmp_path / "music" / ".song.mp3.stage.mp3"
    staged.parent.mkdir()
    staged.write_bytes(b"half of a new version")
    folder = tmp_path / "backups" / "interrupted-stage" / ("a" * 32)
    folder.mkdir(parents=True)
    parts = {"copy": (folder / "song.mp3.stage.mp3", b"half of"), "receipt": ()}
    parts["receipt"] = (folder / "receipt.json", b'{"copy_kind": "stag')
    for part in cut_off:
        parts[part][0].write_bytes(parts[part][1])

    moved = set_aside_interrupted_stage(
        staged=staged,
        backup_root=tmp_path / "backups",
        operation_id="a" * 32,
        manifest_id="b" * 64,
        source=tmp_path / "music" / "song.mp3",
        reason="not_larger_than_source",
        remove=remove_verified_file_by_handle,
    )

    assert moved is not None and not staged.exists()
    assert Path(moved.recovery_path).read_bytes() == b"half of a new version"
    for part in cut_off:
        assert parts[part][0].read_bytes() == parts[part][1]
    # The next start and the clean-up in Settings find the whole receipt, not the part.
    assert recorded_disposal(tmp_path / "backups", "a" * 32) == moved
    assert _receipt(folder)["copy_kind"] == "staged_copy"
    assert len(list(folder.iterdir())) == 2 + len(cut_off)


def test_a_full_recovery_drive_collects_no_parts(tmp_path, monkeypatch):
    """Each try makes its own copy. One that fails takes its part away, the original stays."""
    staged = tmp_path / ".song.mp3.stage.mp3"
    staged.write_bytes(b"half of a new version")

    def full(source, destination, length=0):
        destination.write(source.read()[:4])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copyfileobj", full)
    for _ in range(3):
        assert not set_aside_interrupted_stage(
            staged=staged,
            backup_root=tmp_path / "backups",
            operation_id="a" * 32,
            manifest_id="b" * 64,
            source=tmp_path / "song.mp3",
            reason="not_larger_than_source",
            remove=remove_verified_file_by_handle,
        )
    assert staged.read_bytes() == b"half of a new version"
    assert not list((tmp_path / "backups" / "interrupted-stage" / ("a" * 32)).iterdir())


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("cut", ["TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT"])
def test_a_move_whose_second_copy_is_gone_is_known_to_be_taken_back(
    tmp_path, monkeypatch, cut, undo
):
    """The first recovery removed the copy at the new name, and the power went before it could
    record that. The song is whole under its old name, but every later start asked a person, and
    a batch with such a song ended half done."""
    factory = staging._session_factory(tmp_path)
    store = FileTransactionEventStore(factory)
    library = (tmp_path / "library").resolve()
    song = library / "Old" / "song.mp3"
    staging._write_source(song)
    manifest = build_mutation_manifest(
        decision_id=str(uuid4()),
        source=staging._identity(song),
        managed_values=staging._values(1),
        library_root=library,
        target_relative_path=PureWindowsPath("New", "Song.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    allowed = staging._approve(factory, manifest, "test", 1)
    executor = MetadataMutationExecutor(event_store=store)
    if undo:
        done = executor.apply(manifest=manifest, authorization=allowed)
        bulk._complete_projection(store, done.operation_id)
    here, there = (manifest.target_path, song) if undo else (song, manifest.target_path)
    content = here.read_bytes()
    append, remove = store.append, file_recovery._remove_verified_stage

    def stop(**kwargs):
        event = append(**kwargs)
        if event.event_type == cut:
            raise SystemExit("the PC lost power")
        return event

    def stop_after(path, expected):
        assert remove(path, expected)
        raise SystemExit("the PC lost power again")

    try:
        with monkeypatch.context() as patch, pytest.raises(SystemExit):
            patch.setattr(store, "append", stop)
            if undo:
                executor.undo(done)
            else:
                executor.apply(manifest=manifest, authorization=allowed)
        assert there.exists()
        (event,) = store.list_incomplete()
        with monkeypatch.context() as patch, pytest.raises(SystemExit):
            patch.setattr(file_recovery, "_remove_verified_stage", stop_after)
            recover_file_transactions(store)
        assert here.read_bytes() == content and not there.exists()
        recover_file_transactions(store)
        head = store.load_transaction(event.operation_id)[-1]
        assert head.event_type == "RECOVERED_NOT_PROMOTED"
        assert here.read_bytes() == content and not there.exists()
    finally:
        factory.kw["bind"].dispose()
