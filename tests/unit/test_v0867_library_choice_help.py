"""Library choice messages next to the files that determine the answer. Synthetic homes only."""

from contextlib import closing
from pathlib import Path

import pytest

from beatneat import data_folders as folders
from beatneat import file_locations, platform_paths
from beatneat.application import folder_startup
from beatneat.application import other_library as other
from beatneat.automation import playback_bridge
from beatneat.db import sqlite_library, writer_lease
from beatneat.ui.folder_choice import choice_prompt


@pytest.fixture
def pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    old, new = playback_bridge._families()
    for path in old, new:
        path.mkdir(parents=True)
        with closing(sqlite_library.connect(path / "inventory.sqlite3")) as db, db:
            db.execute("CREATE TABLE inventory_records(id INTEGER PRIMARY KEY, discovered_at TEXT)")
    return old, new


def _add(folder: Path) -> None:
    with closing(sqlite_library.connect(folder / "inventory.sqlite3")) as db, db:
        db.execute("INSERT INTO inventory_records VALUES(1, '2026-01-01')")


@pytest.mark.parametrize("broken", ["main", "picked", "nested", "request", "dismiss"])
def test_a_bad_answer_points_only_to_the_main_choice(pair, broken):
    old, new = pair
    _add(old)
    _add(new)
    folders.remember_data_folder(old, new, new, reason="one_history")
    path = folders.choice_file(old, new)
    payload = path.read_bytes()
    damaged = path
    if broken in ("picked", "nested"):
        damaged = file_locations.choice_note(path, payload, "picked")
    if broken in ("request", "dismiss"):
        item = other.inspect_other(old, new)
        other.respond(item, ask=broken == "request")
        damaged = next(path.parent.glob(f"{path.name}.*-*"))
    damaged.write_bytes(payload if broken == "nested" else b"invalid")
    with pytest.raises(folders.DataFolderStartupError) as error:
        other.home_notice(old, new)
    message = str(error.value)
    assert "delete" in message.lower() and str(path) in message and "automatically" in message
    assert message.count(str(path)) == 1
    if damaged != path:
        assert str(damaged) not in message
    path.unlink()
    assert not other.requested(old, new)
    with pytest.raises(folders.FolderChoiceRequired):
        folders.choose_data_folder(old, new, desktop=True)


@pytest.mark.parametrize("problem", ["directory", "hardlink", "database", "redirected"])
def test_a_link_library_or_directory_is_never_a_reset_instruction(pair, problem, monkeypatch):
    old, new = pair
    path = folders.choice_file(old, new)
    if problem == "directory":
        path.mkdir()
    elif problem == "hardlink":
        path.hardlink_to(old / "inventory.sqlite3")
    elif problem == "database":
        path.write_bytes((old / "inventory.sqlite3").read_bytes())
    else:
        path.write_bytes(b"invalid")
        monkeypatch.setattr(file_locations, "_CHECK_FINAL_PATH", True)
        monkeypatch.setattr(
            file_locations, "_opened_path", lambda _fd, _path: path.parent / "other"
        )
    with pytest.raises(folders.DataFolderStartupError) as error:
        playback_bridge.default_directory()
    assert "delete" not in str(error.value).lower()


def test_the_question_says_how_to_reconsider_a_saved_choice(pair, monkeypatch):
    old, new = pair
    for folder in pair:
        _add(folder)
    monkeypatch.setattr(writer_lease, "live_holder_record", lambda _: None)
    with pytest.raises(folders.FolderChoiceRequired) as problem:
        folders.choose_data_folder(old, new, desktop=True)
    path = folders.choice_file(old, new)
    prompt = choice_prompt(problem.value)
    assert str(path) in prompt and "delete" in prompt.lower() and "automatically" in prompt
    assert not path.exists()
    folders.remember_data_folder(old, new, new)
    assert folders.choose_data_folder(old, new).path == new
    path.unlink()
    with pytest.raises(folders.FolderChoiceRequired):
        folders.choose_data_folder(old, new, desktop=True)


def test_cancel_does_not_suggest_another_program_is_running(pair, monkeypatch):
    old, new = pair
    _add(old)
    assert folders.choose_data_folder(old, new).path == old
    _add(new)
    other.respond(other.inspect_other(old, new), ask=True)
    assert other.ask_if_free(old, new, lambda _: None)
    monkeypatch.setattr(writer_lease, "live_holder_record", lambda _: None)
    assert other.requested(old, new)
    notice = other.home_notice(old, new).lower()
    assert "start beatneat again" in notice and "close" not in notice


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("starter", ["api", "mcp", "playback"])
def test_an_unreadable_library_has_a_way_out(pair, monkeypatch, side, starter):
    old, new = pair
    bad = pair[side]
    (bad / "inventory.sqlite3").write_bytes(b"unreadable")
    _add(pair[1 - side])
    paths = tuple(
        platform_paths.AppPaths(p, p / "cache", p / "logs", p / "inventory.sqlite3") for p in pair
    )
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: paths)
    with pytest.raises(folders.DataFolderStartupError) as error:
        if starter == "playback":
            playback_bridge.default_directory()
        else:
            folder_startup.prepare_folder(["automation", starter])
    message = str(error.value)
    assert str(bad) in message
    assert all(word in message.lower() for word in ("repair", "rename", "move"))
    assert not folders.choice_file(old, new).exists()


@pytest.mark.parametrize("desktop", [False, True])
def test_no_history_or_settings_keeps_playback_and_an_older_reader_in_step(pair, desktop):
    old, new = pair
    path = folders.choice_file(old, new)
    assert folders.inspect_data_folder(old, new).path == new
    assert not path.exists()
    choice = folders.choose_data_folder(old, new, desktop=desktop)
    assert choice.path == new and playback_bridge.default_directory() == new.parent
    # The 0.8.66 reader accepts the settings/default choice plus a fresh 32-digit nonce.
    prefix = b"current:one_settings:"
    saved = path.read_bytes()
    assert saved.startswith(prefix) and len(saved) == len(prefix) + 32
    assert all(c in b"0123456789abcdef" for c in saved[len(prefix) :])
    assert file_locations.read_library_choice(path, old, new) == (new, "one_settings", saved)


def test_home_still_notices_songs_added_to_the_other_empty_library(pair):
    old, new = pair
    assert folders.choose_data_folder(old, new).path == new
    assert other.home_notice(old, new) is None
    _add(old)
    assert folders.choose_data_folder(old, new).path == new
    item = other.home_notice(old, new)
    assert isinstance(item, other.OtherLibrary) and item.songs == 1
    assert str(old) in item.text
