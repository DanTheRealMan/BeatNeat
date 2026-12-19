"""The API tokens under BeatNeat's name: every program ends up with the same one.

Tokens here are made up, and the store is in memory or in the test's own folder.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from tests.memory_keyring import MemoryKeyring

from beatneat.automation import access, drain_client
from beatneat.automation.access import (
    FULL_TOKEN_KEY,
    PLAYBACK_TOKEN_KEY,
    KeyringTokenStore,
    configured_full_token_reader,
    resolve_api_tokens,
)
from beatneat.config import UserSettings
from beatneat.providers import credential_entries

ROOT = Path(__file__).resolve().parents[3]
TOKEN = "synthetic-saved-api-token-0001"
PLAYBACK = "synthetic-saved-playback-token-0002"
NEW = ("beatneat", FULL_TOKEN_KEY)
OLD = ("mp3-cleaner", FULL_TOKEN_KEY)


@pytest.fixture
def store(
    isolate_credential_store: MemoryKeyring, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> MemoryKeyring:
    monkeypatch.setattr(credential_entries, "lock_path", lambda: tmp_path / "credentials.lock")
    monkeypatch.setattr(access, "token_store_factory", KeyringTokenStore)
    monkeypatch.setattr(drain_client, "token_store_factory", KeyringTokenStore)
    return isolate_credential_store


def _client_token(tmp_path: Path) -> str:
    """What the desktop uses when it reads the credential store instead of the token file."""

    return drain_client.resolve_target(
        connection_file=tmp_path / "absent" / "automation-api.json", environment={}
    ).token


def _refuse(store: MemoryKeyring, *calls: tuple[str, str]) -> None:
    def check(action: str, service: str, _username: str) -> None:
        if (action, service) in calls or (action, "*") in calls:
            raise RuntimeError(f"refused {TOKEN}")

    store.refuse = check


@pytest.mark.parametrize("desktop_first", [True, False])
def test_the_saved_tokens_move_and_the_server_and_the_desktop_keep_them(
    store: MemoryKeyring, tmp_path: Path, desktop_first: bool
) -> None:
    store.entries = {OLD: TOKEN, ("mp3-cleaner", PLAYBACK_TOKEN_KEY): PLAYBACK}
    if desktop_first:
        assert _client_token(tmp_path) == TOKEN

    tokens = resolve_api_tokens(UserSettings(), environment={})

    assert (tokens.full, tokens.full_source) == (TOKEN, "credential_store")
    assert (tokens.playback, tokens.playback_source) == (PLAYBACK, "credential_store")
    assert tokens.warnings == ()
    assert _client_token(tmp_path) == TOKEN
    assert store.entries == {
        OLD: TOKEN,
        NEW: TOKEN,
        ("mp3-cleaner", PLAYBACK_TOKEN_KEY): PLAYBACK,
        ("beatneat", PLAYBACK_TOKEN_KEY): PLAYBACK,
    }
    reader = configured_full_token_reader(tokens)
    assert reader is not None and reader() == TOKEN


def test_a_store_that_takes_no_copy_still_gives_every_program_the_saved_token(
    store: MemoryKeyring, tmp_path: Path
) -> None:
    store.entries = {OLD: TOKEN}
    _refuse(store, ("set", "*"), ("delete", "*"))

    tokens = resolve_api_tokens(
        UserSettings(automation_playback_token_enabled=False), environment={}
    )

    assert (tokens.full, tokens.full_source) == (TOKEN, "credential_store")
    assert _client_token(tmp_path) == TOKEN


@pytest.mark.parametrize("service", ["beatneat", "mp3-cleaner"])
def test_a_token_that_cannot_be_read_is_never_replaced(store: MemoryKeyring, service: str) -> None:
    """Writing a new one then would give this server another token than the desktop has."""

    entry = NEW if service == "beatneat" else OLD
    store.entries = {entry: TOKEN}

    def locked_for_a_moment(action: str, called: str, _username: str) -> None:
        if (action, called) == ("get", service) and store.calls.count(("get", *entry)) == 1:
            raise RuntimeError(f"locked {TOKEN}")

    store.refuse = locked_for_a_moment

    tokens = resolve_api_tokens(
        UserSettings(automation_playback_token_enabled=False), environment={}
    )

    assert tokens.full_source == "ephemeral" and tokens.full != TOKEN
    assert store.entries == {entry: TOKEN}
    assert any("lasts for this run" in warning for warning in tokens.warnings)
    assert not any(TOKEN in warning or tokens.full in warning for warning in tokens.warnings)


def test_a_server_uses_the_token_another_one_stored_a_moment_earlier(
    store: MemoryKeyring,
) -> None:
    def other_server(action: str, _service: str, username: str) -> None:
        if (action, username) == ("get", FULL_TOKEN_KEY) and store.calls.count(("get", *OLD)) == 1:
            store.entries[NEW] = TOKEN

    store.refuse = other_server
    tokens = resolve_api_tokens(
        UserSettings(automation_playback_token_enabled=False), environment={}
    )

    assert tokens.full == store.entries[NEW]


_STORE = '''
import hashlib, os, sys, time
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

FOLDER = Path(os.environ["TEST_KEYRING_FOLDER"])


class FolderKeyring(KeyringBackend):
    """One file per entry in the test's folder; slow, so two programs really overlap."""

    priority = 1

    def _file(self, service, username):
        return FOLDER / hashlib.sha256(f"{service}/{username}".encode()).hexdigest()

    def get_password(self, service, username):
        time.sleep(0.01)
        try:
            return self._file(service, username).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    def set_password(self, service, username, password):
        time.sleep(0.01)
        with self._file(service, username).open("w", encoding="utf-8") as stream:
            stream.write(password)

    def delete_password(self, service, username):
        raise PasswordDeleteError("not found")
'''

_PROGRAM = """
import hashlib, sys, time
from pathlib import Path

from beatneat.automation.access import resolve_api_tokens
from beatneat.config import UserSettings
from beatneat.providers import credential_entries

folder, name = Path(sys.argv[1]), sys.argv[2]
credential_entries.lock_path = lambda: folder / "credentials.lock"
settings = UserSettings(automation_playback_token_enabled=False)
(folder / f"ready-{name}").touch()
while not (folder / "start").exists():
    time.sleep(0.001)
tokens = resolve_api_tokens(settings, environment={})
print(tokens.full_source, hashlib.sha256(tokens.full.encode()).hexdigest())
"""


@pytest.mark.parametrize("saved", [True, False])
def test_programs_that_start_together_agree_on_one_token(tmp_path: Path, saved: bool) -> None:
    """Real processes: the saved token moves once, or exactly one new token is made."""

    import time

    entries = tmp_path / "entries"
    entries.mkdir()
    (tmp_path / "folder_keyring.py").write_text(_STORE, encoding="utf-8")
    environment = os.environ | {
        "PYTHONPATH": os.pathsep.join((str(tmp_path), str(ROOT / "src"))),
        "PYTHON_KEYRING_BACKEND": "folder_keyring.FolderKeyring",
        "TEST_KEYRING_FOLDER": str(entries),
    }
    if saved:
        seed = (
            "import keyring; store = keyring.get_keyring(); "
            "assert 'folder_keyring' in type(store).__module__; "
            f"keyring.set_password('mp3-cleaner', {FULL_TOKEN_KEY!r}, {TOKEN!r})"
        )
        subprocess.run([sys.executable, "-c", seed], env=environment, check=True, timeout=120)
    programs = [
        subprocess.Popen(
            [sys.executable, "-c", textwrap.dedent(_PROGRAM), str(tmp_path), str(number)],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for number in range(3)
    ]
    try:
        deadline = time.monotonic() + 120
        while len(list(tmp_path.glob("ready-*"))) < len(programs):
            assert time.monotonic() < deadline, "the programs did not start"
            assert all(program.poll() is None for program in programs)
            time.sleep(0.02)
        (tmp_path / "start").touch()
        answers = [program.communicate(timeout=120) for program in programs]
    finally:
        for program in programs:
            if program.poll() is None:
                program.kill()
    assert [program.returncode for program in programs] == [0] * 3, json.dumps(answers)
    sources, digests = zip(*(output.split() for output, _errors in answers), strict=True)
    assert len(set(digests)) == 1
    assert sorted(sources) == (
        ["credential_store"] * 3 if saved else ["credential_store"] * 2 + ["generated"]
    )
    # One entry for each name in use, all with that token.
    import hashlib

    stored = {hashlib.sha256(path.read_bytes()).hexdigest() for path in entries.iterdir()}
    assert stored == set(digests)
    assert len(list(entries.iterdir())) == (2 if saved else 1)
