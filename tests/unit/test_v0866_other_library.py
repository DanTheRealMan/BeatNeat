"""A choice made for one reason cannot replace a person's choice or split two starters."""

import os
from pathlib import Path

import pytest
from tests.unit.test_v0866_data_folders import _database

from beatneat import data_folders as folders
from beatneat.automation import playback_bridge
from beatneat.db import sqlite_library


@pytest.fixture
def both(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    old, new = playback_bridge._families()
    _database(old, songs=2)
    _database(new)
    assert folders.choose_data_folder(old, new).path == old
    return old, new


def _add(folder: Path, number: int):
    db = sqlite_library.connect(folder / "inventory.sqlite3")
    try:
        db.execute("INSERT INTO inventory_records VALUES (?, '2026-01-01')", (number,))
        db.commit()
    finally:
        db.close()


def test_home_asks_once_per_other_library_state(both, monkeypatch):
    from beatneat.application import other_library as other

    old, new = both
    assert other.inspect_other(old, new) is None
    _add(new, 1)
    item = other.inspect_other(old, new)
    assert item.songs == 1 and str(new) in item.text and str(old) in item.text
    other.respond(item, ask=False)
    assert other.inspect_other(old, new) is None
    _add(new, 2)
    assert other.inspect_other(old, new).songs == 2
    assert not other.requested(old, new)
    monkeypatch.setattr(
        folders, "_observe", lambda *args: pytest.fail("startup reread the libraries")
    )
    assert folders.choose_data_folder(old, new).path == old


def test_wish_cannot_switch_under_a_reader_and_manual_answer_wins(both, monkeypatch):
    from beatneat.application import other_library as other

    old, new = both
    _add(new, 1)
    item = other.inspect_other(old, new)
    answer = folders.choice_file(old, new)
    original = answer.read_bytes()
    with folders.library_reader(old, new):
        other.respond(item, ask=True)
        assert other.requested(old, new)
        assert folders.choose_data_folder(old, new).path == old
        assert playback_bridge.default_directory() == old.parent
        assert not other.ask_if_free(old, new, lambda _: pytest.fail("reader running"))
        assert answer.read_bytes() == original
    assert other.ask_if_free(old, new, lambda question: new)
    assert not other.requested(old, new)
    assert folders.choose_data_folder(old, new).path == new
    assert playback_bridge.default_directory() == new.parent
    with pytest.raises(folders.DataFolderStartupError):
        other.respond(item, ask=True)
    monkeypatch.setattr(
        folders, "_observe", lambda *args: pytest.fail("manual answer was reopened")
    )
    assert other.inspect_other(old, new) is None


def test_replaced_automatic_decision_invalidates_an_old_question(both):
    from beatneat.application import other_library as other

    old, new = both
    _add(new, 1)
    item = other.inspect_other(old, new)
    other.respond(item, ask=True)
    answer = folders.choice_file(old, new)
    answer.unlink()
    folders.remember_data_folder(old, new, old, reason="one_history")
    assert not other.requested(old, new)
    assert other.ask_if_free(old, new, lambda _: pytest.fail("wrong binding"))
    assert folders.choose_data_folder(old, new).path == old


def test_only_desktop_asks_under_an_exclusive_lock(both, monkeypatch):
    from types import SimpleNamespace

    from beatneat import platform_paths
    from beatneat.application import folder_startup, update_bootstrap
    from beatneat.application import other_library as other

    old, new = both
    _add(new, 1)
    other.respond(other.inspect_other(old, new), ask=True)
    monkeypatch.setattr(
        platform_paths,
        "platform_data_families",
        lambda: (SimpleNamespace(data_dir=old), SimpleNamespace(data_dir=new)),
    )
    questions = []

    def choose(problem):
        with pytest.raises(folders.DataFolderStartupError), folders.library_reader(old, new):
            pytest.fail("reader entered while answering")
        questions.append(problem)
        return new, None

    monkeypatch.setattr(folder_startup, "_ask_desktop", choose)
    for operation in (
        ["automation", "api"],
        ["automation", "mcp"],
        ["doctor"],
        ["library", "scan"],
    ):
        with update_bootstrap.reader_for_launch(operation):
            assert not questions and folders.choose_data_folder(old, new).path == old
    with update_bootstrap.reader_for_launch([]):
        assert len(questions) == 1 and folders.choose_data_folder(old, new).path == new
    with update_bootstrap.reader_for_launch([]):
        assert len(questions) == 1


def test_reader_keeps_the_question_and_names_a_verified_server(both, monkeypatch):
    from beatneat.application import folder_startup
    from beatneat.application import other_library as other
    from beatneat.application.upgrade_reservation import API_SERVER_KIND
    from beatneat.db import writer_lease
    from beatneat.process_alive import process_is_running

    old, new = both
    _add(new, 1)
    other.respond(other.inspect_other(old, new), ask=True)
    monkeypatch.setattr(folder_startup, "_ask_desktop", lambda _: pytest.fail("reader running"))
    with folders.library_reader(old, new):
        folder_startup.ask_at_clean_start(old, new)
    assert other.requested(old, new)
    assert folders.choose_data_folder(old, new).path == old
    monkeypatch.setattr(writer_lease, "live_holder_record", lambda _: None)
    assert "server" not in other.home_notice(old, new).lower()
    own = writer_lease.LeaseHolder(API_SERVER_KIND, os.getpid(), "example")
    monkeypatch.setattr(writer_lease, "live_holder_record", lambda _: own)
    assert "server" not in other.home_notice(old, new).lower()
    # A Linux test worker can itself have the small PID assigned to a fake server.
    server_pid = os.getpid() + 1
    while process_is_running(server_pid):
        server_pid *= 2
    server = writer_lease.LeaseHolder(API_SERVER_KIND, server_pid, "example")
    monkeypatch.setattr(writer_lease, "live_holder_record", lambda _: server)
    notice = other.home_notice(old, new)
    assert "server" in notice and "Settings" in notice and "Take over writing" in notice
    assert "Try again at the next start" not in notice
    assert notice.index("Check the server") < notice.index("Take over writing")
    assert "if the server answers" in notice.lower()
    for step in (
        "Read-only",
        "Take over writing…",
        "Wait until idle, then take over",
        "Settings > Automation > Automation access > Advanced",
        "After a take-over, on close",
        "Leave it stopped",
        "Save",
        "without signing out",
    ):
        assert step in notice, step
    assert other.requested(old, new)


def test_cancel_leaves_no_new_state_and_revalidates_an_answer(both):
    from beatneat.application import other_library as other

    old, new = both
    _add(new, 1)
    other.respond(other.inspect_other(old, new), ask=True)
    path = folders.choice_file(old, new)
    with folders.library_reader(old, new):
        before = {p.name: p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
    assert other.ask_if_free(old, new, lambda _: None)
    assert before == {p.name: p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
    assert other.requested(old, new)

    def changed(_):
        path.unlink()
        folders.remember_data_folder(old, new, old)
        return new

    with pytest.raises(folders.DataFolderStartupError):
        other.ask_if_free(old, new, changed)
    assert folders.choose_data_folder(old, new).path == old
