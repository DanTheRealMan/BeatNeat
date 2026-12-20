"""An ordinary launch must not do move work. Only the desktop can ask."""

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tests.unit.application.test_v0867_data_move import DB, established_library
from tests.unit.application.test_v0867_data_move import pair as pair

from beatneat import data_folders, platform_paths
from beatneat.application import update_bootstrap
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore


@pytest.mark.parametrize(
    "kind",
    ["new", "safe", "first", "setup", "restore", "compaction", "update", "two", "waiting"],
)
def test_one_question_at_a_time(pair, kind, monkeypatch):
    from beatneat.application import data_move_start as start

    old, new = pair
    root = old
    if kind == "new":
        old.rename(new)
        root = new
    elif kind == "two":
        new.mkdir()
    elif kind == "setup":
        monkeypatch.setenv("BEATNEAT_SETUP_DESKTOP", "1")
    elif kind == "update":
        (old / "server-restart-pending.json").touch()
    flag = Mock(return_value=kind == "waiting")
    start.arm(
        old,
        new,
        root,
        guide_waits=flag,
        safe_mode=kind == "safe",
        first_install=kind == "first",
        restored=kind in ("restore", "compaction"),
    )
    assert start.pending(old, new) is None
    if kind != "waiting":
        flag.assert_not_called()


def test_only_next_clean_desktop_can_offer_and_later_is_remembered(pair, monkeypatch):
    from beatneat.application import data_move_start as start

    old, new = pair
    requested = []

    def ask(item):
        requested.append(item)
        start.dismiss(item)

    monkeypatch.setattr(start, "ask", ask)
    start.arm(old, new, old, guide_waits=lambda: False)
    assert start.pending(old, new)
    for command in (["--safe-mode"], ["doctor"], ["automation", "mcp"], ["automation", "api"]):
        with update_bootstrap.reader_for_launch(command):
            assert not requested
    with monkeypatch.context() as patch:
        patch.setenv("BEATNEAT_SETUP_DESKTOP", "1")
        with update_bootstrap.reader_for_launch([]):
            assert not requested
    for name in ("pending-database-restore.json", "pending-database-compaction.json"):
        path = old / name
        path.touch()
        with update_bootstrap.reader_for_launch([]):
            assert not requested
        path.unlink()
    with update_bootstrap.reader_for_launch([]):
        assert len(requested) == 1 and not requested[0].back
    guard = Mock(side_effect=AssertionError("ordinary start read the library for a move"))
    monkeypatch.setattr(sqlite_library, "connect", guard)
    start.arm(old, new, old, guide_waits=guard)
    with update_bootstrap.reader_for_launch([]):
        assert len(requested) == 1
    start.request(old, new)
    with update_bootstrap.reader_for_launch([]):
        assert len(requested) == 2
    assert (old / DB).is_file() and not new.exists()


@pytest.mark.parametrize("key", ["ui-first-start-v1", "version_num"])
def test_pending_request_waits_through_guide_or_upgrade(pair, key):
    from beatneat.application import data_move as move
    from beatneat.application import data_move_start as start

    old, new = pair
    start.request(old, new)
    with closing(sqlite_library.connect(old / DB)) as db, db:
        if key == "version_num":
            db.execute("UPDATE alembic_version SET version_num='older'")
        else:
            db.execute("INSERT INTO app_settings VALUES ('ui-first-start-v1','waiting')")
    with pytest.raises(move.DeferMove):
        move.preview(old, new)
    assert start.pending(old, new) is not None
    assert (old / DB).is_file() and not new.exists()


def test_a_genuine_move_in_each_direction_is_reported_once_even_after_a_restart(pair):
    from beatneat.application import data_move as move
    from beatneat.application import data_move_start as start

    old, new = pair
    established_library(old)
    for direction, root in ((False, new), (True, old)):
        start.request(old, new)
        request = start.pending(old, new)
        assert request.back == direction
        plan = move.preview(old, new)
        start.dismiss(request)
        move.execute(plan)
        engine = create_database(root / DB)
        try:
            factory = create_session_factory(engine)
            start.record_arrival(old, new, root, factory)
            start.record_arrival(old, new, root, factory)
            events = WorkflowActivityEventStore(factory).list_recent()
            assert len(events) == int(direction) + 1
            assert events[0].message == plan.summary
            assert str(old) in events[0].message and str(new) in events[0].message
            assert events[0].event_type == "COMPLETED"
        finally:
            engine.dispose()
        start.arm(old, new, root, guide_waits=lambda: False)
        assert start.pending(old, new) is None


def test_setup_open_desktop_defers_the_question(tmp_path: Path):
    from beatneat.installer.flows import start_choice

    env = SimpleNamespace(spawn=Mock(), windows=False, python=tmp_path / "fake")
    session = SimpleNamespace(layout=SimpleNamespace(bin=tmp_path), env=env, console=Mock())
    start_choice(session, "desktop")
    assert env.spawn.call_args.kwargs["extra_env"]["BEATNEAT_SETUP_DESKTOP"] == "1"


def test_an_update_starts_without_a_previous_versions_question(pair, monkeypatch):
    from beatneat.application import data_move_start as start

    old, new = pair
    start.request(old, new)
    assert start.pending(old, new)
    monkeypatch.setattr(start, "__version__", "newer")
    assert start.pending(old, new) is None
    start.arm(old, new, old, guide_waits=lambda: False)
    assert start.pending(old, new)


def test_renamed_paths_or_an_occupied_destination_cancel_the_request(pair):
    from beatneat.application import data_move_start as start

    old, new = pair
    start.request(old, new)
    assert start.pending(old, new)
    assert start.pending(old, new.parent.with_name("different") / new.name) is None
    new.mkdir()
    assert start.pending(old, new) is None
    assert not data_folders.choice_file(old, new).exists()
    assert not platform_paths.has_admitted_paths()


def test_a_crash_after_activity_commits_does_not_suppress_the_next_move(pair, monkeypatch):
    from beatneat.application import data_move as move
    from beatneat.application import data_move_start as start

    old, new = pair
    established_library(old)
    plan = move.preview(old, new)
    start.note_arrival(plan)
    engine = create_database(old / DB)
    try:
        factory = create_session_factory(engine)
        start.record_arrival(old, new, old, factory)
        assert not WorkflowActivityEventStore(factory).list_recent()
    finally:
        engine.dispose()

    note = start._arrival(new, back=False)
    remove = Path.unlink

    def interrupt(self, *args, **kwargs):
        if self == note:
            raise OSError("interrupted")
        return remove(self, *args, **kwargs)

    for index, root in enumerate((new, old, new), 1):
        move.execute(move.preview(old, new))
        engine = create_database(root / DB)
        try:
            factory = create_session_factory(engine)
            if index == 1:
                with monkeypatch.context() as patch:
                    patch.setattr(Path, "unlink", interrupt)
                    with pytest.raises(OSError, match="interrupted"):
                        start.record_arrival(old, new, root, factory)
                assert note.is_file()
            start.record_arrival(old, new, root, factory)
            events = WorkflowActivityEventStore(factory).list_recent()
            assert len(events) == index
            assert not start._arrival(root, back=root == old).exists()
        finally:
            engine.dispose()
