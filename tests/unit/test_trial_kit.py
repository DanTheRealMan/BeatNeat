"""The trial kit's parts on their own: what the walls allow, the lock, set-up, reset, checklist."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
from html import escape
from pathlib import Path

import pytest
from scripts.trial import (
    answers,
    checklist,
    demo_music,
    isolation,
    lock,
    reset,
    servers,
    setup,
    start,
    window,
)
from scripts.trial.answers import MadeUpInternet

from beatneat.config import AppPaths
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import (
    PlexVerificationRepository,
    UserSettingsRepository,
    plex_configuration_digest,
    plex_configuration_signature,
)
from beatneat.ui.tool_catalog import TOOLS_BY_KEY

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A made-up folder in the place of the real BeatNeat's: no test names the real one."""

    folder = tmp_path / "Real"
    monkeypatch.setenv(isolation.ENV_REAL, str(folder))
    return folder


@pytest.fixture
def walls(tmp_path: Path) -> isolation.Walls:
    data = tmp_path / "trial" / "data"
    (data / "logs").mkdir(parents=True)
    return isolation.Walls(data, ROOT, ports=(40_001, isolation.REAL_SERVER_PORT))


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A trial folder with a small file in place of the demo library."""

    place = tmp_path / "kit"
    song = place / start.DATA / "home" / "Music" / "song.mp3"
    song.parent.mkdir(parents=True)
    song.write_bytes(b"as made")
    (place / start.DATA / "logs").mkdir()
    (place / setup.CONFIGURATION).write_text('{"worktree": "x", "low_rights": false}')
    return place


# -- the walls' rules ------------------------------------------------------------------------------


def test_the_trial_offers_no_drives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from beatneat.application import moved_folder_finder
    from beatneat.providers import http

    monkeypatch.setattr(moved_folder_finder, "connected_drives", lambda: ("outside",))
    monkeypatch.setattr(moved_folder_finder, "volume_answers", lambda _root: False)
    monkeypatch.setenv(isolation.ENV_DATA, str(tmp_path))
    monkeypatch.setattr(isolation, "active", lambda: SimpleNamespace(data=tmp_path))
    monkeypatch.setattr(http.UrllibTransport, "send", http.UrllibTransport.send)
    monkeypatch.setattr(http.RateLimiter, "acquire", http.RateLimiter.acquire)
    answers.install(tmp_path)
    assert moved_folder_finder.connected_drives() == ()
    assert moved_folder_finder.volume_answers(moved_folder_finder.volume_root(tmp_path))
    assert not moved_folder_finder.volume_answers(Path("Another volume"))


def test_the_trial_writes_in_its_data_folder_only(walls: isolation.Walls, tmp_path: Path) -> None:
    walls.check_write(walls.data / "home" / "song.mp3")
    for outside in (tmp_path / "beside.txt", ROOT / "README.md", str(walls.data) + "-other/a"):
        with pytest.raises(isolation.TrialRefused):
            walls.check_write(outside)
    walls.check_read(ROOT / "README.md")
    with pytest.raises(isolation.TrialRefused):
        walls.check_read(tmp_path / "beside.txt")
    assert len(walls.refused) == 4
    assert "beside.txt" in (walls.data / "logs" / "refused.txt").read_text(encoding="utf-8")


def test_the_real_folders_stay_closed_even_below_a_readable_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    real = data / "local" / "Real"
    monkeypatch.setenv(isolation.ENV_REAL, str(real))
    walls = isolation.Walls(data, ROOT)
    assert not walls.may_read(real / "inventory.sqlite3")
    assert not walls.may_look(real)
    assert isolation.is_real(real / "v0")
    assert isolation.is_real(data)  # it holds the real folder
    assert not isolation.is_real(tmp_path / "database")


def test_connections_go_to_the_made_up_servers_only(walls: isolation.Walls) -> None:
    walls.check_address(("127.0.0.1", 40_001))
    for address in (
        ("127.0.0.1", isolation.REAL_SERVER_PORT),
        ("127.0.0.1", 40_002),
        ("192.0.2.10", 40_001),
        ("musicbrainz.example", 443),
        "a pipe",
    ):
        with pytest.raises(isolation.TrialRefused):
            walls.check_address(address)
    with pytest.raises(isolation.TrialRefused):
        walls.check_address(("0.0.0.0", 40_001), listening=True)


def test_programs_are_the_audio_tools_and_the_kits_own_helpers(walls: isolation.Walls) -> None:
    python = sys.executable
    walls.check_program([python, str(isolation.KIT / "servers.py")])
    walls.check_program(["ffprobe", "-v", "error"])
    for command in (
        [python, "-m", "beatneat"],
        [python, "-m", "beatneat", "automation", "api"],
        [python, "-c", "pass"],
        ["cmd.exe", "/c", "echo"],
        ["ffmpeg", "-i", str(walls.data.parent / "outside.mp3")],
    ):
        with pytest.raises(isolation.TrialRefused):
            walls.check_program(command)


def test_a_trial_process_gets_a_small_environment(tmp_path: Path) -> None:
    base = {"PATH": "p", "PLEX_TOKEN": "secret", "BEATNEAT_X": "1", "LOCALAPPDATA": "real"}
    environment = isolation.trial_environment(tmp_path, ROOT, base=base)
    assert environment["PATH"] == "p"
    assert not {"PLEX_TOKEN", "BEATNEAT_X", "LOCALAPPDATA"} & set(environment)
    assert environment["PYTHONPATH"].split(os.pathsep)[0] == str(isolation.CHILD_START)


# -- one trial, set-up, reset ----------------------------------------------------------------------


def test_one_trial_at_a_time(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = folder / start.DATA
    with lock.held(data):
        with pytest.raises(lock.TrialOpen), lock.held(data):
            pass
        assert start.start(folder, window=True) == start.ALREADY_OPEN
        assert "already open" in capsys.readouterr().out
        assert reset.main([str(folder)]) == 1
    with lock.held(data):
        pass


def test_reset_puts_the_first_state_back(folder: Path) -> None:
    data = folder / start.DATA
    song = data / "home" / "Music" / "song.mp3"
    reset.keep_first_state(folder)
    assert not (folder / reset.PRISTINE / "logs").exists()
    song.write_bytes(b"changed")
    (song.parent / "new.mp3").write_bytes(b"new")
    (data / "local").mkdir()
    reset.reset(folder)
    assert song.read_bytes() == b"as made"
    assert sorted(path.name for path in data.iterdir()) == ["home", "logs", "temp", lock.LOCK]
    assert [path.name for path in song.parent.iterdir()] == ["song.mp3"]


def test_an_unfinished_demo_library_does_not_open(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / start.DATA / start.UNFINISHED).touch()
    assert start.start(folder, window=True) == start.NOT_PROVEN
    assert "Reset trial.cmd" in capsys.readouterr().out


def test_a_failed_check_says_which_line_failed(folder: Path) -> None:
    proof = folder / start.DATA / "logs" / "proof.txt"
    proof.write_text("[OK] Folders: fine\n[NO] Network: a way out\n", encoding="utf-8")
    text = start.reason(folder, start.NOT_PROVEN)
    assert "[NO] Network: a way out" in text
    assert "Folders" not in text


def test_set_up_refuses_a_folder_with_something_else(tmp_path: Path, real: Path) -> None:
    setup.check_place(tmp_path / "new")
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "letter.txt").touch()
    for place in (tmp_path / "mine", real / "trial", Path("relative")):
        with pytest.raises(ValueError):
            setup.check_place(place)


def test_set_up_writes_the_start_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup, "python_of", lambda worktree: worktree / "python.exe")
    setup.write_files(tmp_path, ROOT, low=True)
    assert json.loads((tmp_path / setup.CONFIGURATION).read_text()) == {
        "worktree": str(ROOT),
        "low_rights": True,
    }
    command = (tmp_path / setup.START).read_bytes().decode()
    assert command.count("\r\n") == 3
    assert f'start "" "{ROOT / "python.exe"}" -I "{isolation.KIT / "start.py"}" "%~dp0."' in command
    assert str(isolation.KIT / "reset.py") in (tmp_path / setup.RESET).read_text()


def test_a_port_in_use_is_not_shared() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        assert not servers.is_free(port)
    assert servers.is_free(port)


def test_a_tested_plex_stays_tested_when_its_port_had_to_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))
    paths.database_path.parent.mkdir(parents=True, exist_ok=True)
    data = tmp_path / "data"
    first = {"plex": 41_001, "jellyfin": 41_002, "kodi": 41_003, "jriver": 41_004}
    window.connect_settings(data, first)
    factory = create_session_factory(create_database(paths.database_path))

    def tested(*, answer: bool = False) -> bool:
        with factory.begin() as session:
            setup_now = plex_configuration_signature(UserSettingsRepository(session).load())
            tests = PlexVerificationRepository(session)
            if answer:
                tests.save_digest(plex_configuration_digest(setup_now))
            return tests.load_digest() == plex_configuration_digest(setup_now)

    window.connect_settings(data, first | {"plex": 42_001})
    assert not tested()  # nobody pressed Test & Discover yet
    assert tested(answer=True)
    window.connect_settings(data, first | {"plex": 43_001})
    assert tested()


def test_the_parts_that_start_the_trial_load_nothing_of_beatneat() -> None:
    names = "checklist, isolation, lock, low_rights, reset, setup, start"
    code = (
        f"import sys; sys.path.insert(0, {str(ROOT)!r}); from scripts.trial import {names}; "
        "print([m for m in sys.modules if m.startswith(('beatneat', 'PySide6', 'keyring'))])"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert done.stdout.strip() == "[]", done.stderr


# -- the checklist ---------------------------------------------------------------------------------


def test_every_tool_is_on_the_checklist_once() -> None:
    covered = [key for tool in checklist.TOOLS for key in tool.keys]
    missing = set(TOOLS_BY_KEY) - set(covered)
    assert not missing, f"Add {sorted(missing)} to scripts/trial/checklist.py"
    assert len(covered) == len(set(covered))


def test_the_checklist_is_one_page_with_a_place_for_notes() -> None:
    page = checklist.page()
    assert "http" not in page.replace("https://", "http://").replace("http-equiv", "")
    ids = re.findall(r' id="([^"]+)"', page)
    assert len(ids) == len(set(ids))
    for tool in checklist.TOOLS:
        assert 2 <= len(tool.steps) <= 6, tool.name
        assert f'<textarea id="{tool.key}-note"' in page
        assert page.count(f'name="{tool.key}-1"') == 2


def test_the_checklist_distinguishes_renames_and_only_offers_writable_genres() -> None:
    page = checklist.page()
    assert "Clean stops" in page and "3 possible renames" in page and "5 missing files" in page
    assert "4 of 7 songs" in page and "Write the four" in page


def test_the_checklist_begins_with_what_is_new() -> None:
    """The owner tried the copy before: that is what he looks for first."""

    page = checklist.page()
    assert page.index('<section id="new">') < page.index("<section data-tool=")
    for name, text in checklist.NEW:
        assert f"<b>{escape(name)}.</b> {escape(text)}</li>" in page
    # A tick or a note is for a step of a tool, not for a line of news.
    news = page[page.index('<section id="new">') :]
    assert "data-keep" not in news[: news.index("</section>")]


# -- the made-up internet --------------------------------------------------------------------------


def test_the_alphabet_trial_identifies_both_spellings_before_lookup() -> None:
    from scripts.trial.demo_database import IDENTIFIED

    names = {"Вера Лунёва", "Vera Luneva"}  # noqa: RUF001 - both writing systems
    songs = [song for song in demo_music.FILES if song.artist in names]
    assert len(songs) == 6
    assert all(song.folder in IDENTIFIED and song.known for song in songs)


def test_the_made_up_internet_knows_the_demo_and_nothing_else(tmp_path: Path) -> None:
    internet = MadeUpInternet(tmp_path)
    album = demo_music.ALBUMS[0]
    root = "https://musicbrainz.org/ws/2"
    status, _headers, body = internet.answer("GET", f"{root}/release/{album.release_id}", None)
    assert status == 200
    assert json.loads(body)["title"] == album.title
    unknown = "00000000-0000-4000-8000-000000000000"
    assert internet.answer("GET", f"https://coverartarchive.org/release/{unknown}", None)[0] == 404
    assert internet.answer("GET", "https://example.org/", None)[0] == 404
