"""A failed guided rollback must preserve existing databases and competing names."""

import shutil
from pathlib import Path

import pytest
from tests.installer_fixtures import FakeMachine, make_environment, make_session

from beatneat.installer import steps
from beatneat.installer.flows import _context
from beatneat.installer.layout import Manifest
from beatneat.installer.logs import Secrets


@pytest.fixture
def restore(tmp_path: Path):
    machine = FakeMachine(tmp_path)
    session = make_session(make_environment(tmp_path, machine))
    ctx = _context(session, Manifest(root=str(session.layout.root), python=""), Secrets(), {})
    database = session.env.locations.database_path
    machine._set_revision("old")
    source = tmp_path / "before.sqlite3"
    shutil.copyfile(database, source)
    machine._set_revision("current")
    backup = {"path": str(source), "sha256": steps._sha256(source), "revision": "old"}
    return ctx, database, backup


@pytest.mark.parametrize("race", [False, True])
def test_restore_never_removes_someone_elses_stage(restore, monkeypatch, race):
    ctx, database, backup = restore
    digest = steps._sha256(database)
    stage = database.with_name(database.name + ".restoring")
    other = b"someone else's file"
    if race:
        sha256 = steps._sha256

        def replace_after_verification(path):
            result = sha256(path)
            if path == stage:
                stage.rename(stage.with_suffix(".saved"))
                stage.write_bytes(other)
            return result

        monkeypatch.setattr(steps, "_sha256", replace_after_verification)
    else:
        stage.write_bytes(other)
    with pytest.raises((OSError, steps.StepFailed)):
        steps.restore_database(ctx, backup)
    assert stage.read_bytes() == other
    assert steps._sha256(database) == digest
    assert steps._revision(database) == "current"


@pytest.mark.parametrize("mode", ["bad-hash", "wrong-revision", "missing-hash"])
def test_invalid_backup_leaves_the_live_files_in_place(restore, mode):
    ctx, database, backup = restore
    digest = steps._sha256(database)
    if mode == "wrong-revision":
        backup["revision"] = "different"
    else:
        backup["sha256"] = "0" * 64 if mode == "bad-hash" else ""
    with pytest.raises(steps.StepFailed):
        steps.restore_database(ctx, backup)
    assert steps._sha256(database) == digest
    assert steps._revision(database) == "current"
    assert not database.with_name(database.name + ".restoring").exists()


@pytest.mark.parametrize("failure", ["companion", "publication", "occupied"])
def test_partial_moves_roll_back_without_displacing_an_arrival(restore, monkeypatch, failure):
    ctx, database, backup = restore
    digest = steps._sha256(database)
    wal, shm, journal = steps._database_companions(database)
    for companion in (wal, shm, journal):
        companion.write_bytes(companion.name.encode())
    move = steps.move_without_replace

    def interrupt(source, target):
        if source == shm and failure == "companion":
            raise PermissionError("held companion")
        if source.name.endswith(".restoring"):
            if failure == "publication":
                raise PermissionError("held stage")
            if failure == "occupied":
                database.write_bytes(b"arrived during restore")
        move(source, target)

    monkeypatch.setattr(steps, "move_without_replace", interrupt)
    with pytest.raises((OSError, steps.StepFailed)):
        steps.restore_database(ctx, backup)
    if failure == "occupied":
        assert database.read_bytes() == b"arrived during restore"
        (held,) = (ctx.env.locations.token_directory / "setup-backups").glob("*-replaced-database")
        assert steps._sha256(held / database.name) == digest
        for companion in (wal, shm, journal):
            assert (held / companion.name).read_bytes() == companion.name.encode()
    else:
        assert steps._sha256(database) == digest
        for companion in (wal, shm, journal):
            assert companion.read_bytes() == companion.name.encode()
    assert not database.with_name(database.name + ".restoring").exists()


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_a_truncated_path_never_reaches_the_native_move(tmp_path, monkeypatch, platform):
    """A C filename must not silently end at a NUL before the reviewed suffix."""
    import ctypes

    from beatneat.installer import layout

    class Native:
        def renameat2(self, *_args):
            pytest.fail("native call would receive a truncated name")

        renamex_np = renameat2

    monkeypatch.setattr(ctypes, "CDLL", lambda *args, **kwargs: Native())
    with pytest.raises(ValueError, match="null"):
        layout._move_posix(tmp_path / "stage", tmp_path / "occupied\0-extra", platform)


def test_a_restore_sets_the_note_about_permissions_aside(restore, monkeypatch):
    """An older database can name permissions that were taken back since."""
    ctx, database, backup = restore
    note = database.with_name(database.name + "-permissions.json")
    note.write_text("{}", encoding="utf-8")
    inode = note.stat().st_ino
    move = steps.move_without_replace

    def refused(source, target):
        if source.name.endswith(".restoring"):
            raise PermissionError("held stage")
        move(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(steps, "move_without_replace", refused)
        with pytest.raises(PermissionError):
            steps.restore_database(ctx, backup)
    # The database stayed, so its note is back, and it is the very same file.
    assert note.stat().st_ino == inode
    steps.restore_database(ctx, backup)
    assert steps._revision(database) == "old"
    assert not note.exists()
