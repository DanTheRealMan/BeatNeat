"""Saved keys move from the app's former name to BeatNeat's without anyone losing one.

Every key here is made up and lives in the in-memory store ``tests/conftest.py`` installs.
"""

from __future__ import annotations

import logging
import threading
import traceback
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from keyring.errors import PasswordDeleteError
from tests.memory_keyring import MemoryKeyring

from beatneat.providers import credential_entries
from beatneat.providers.credentials import (
    ACOUSTID_USER_KEY_REFERENCE,
    CredentialResolutionError,
    CredentialStorageError,
    SecureCredentialResolver,
    delete_keyring_secret,
    keyring_target,
    store_keyring_secret,
)

NEW = ("beatneat", "plex")
OLD = ("mp3-cleaner", "plex")
REFERENCE = "keyring:beatneat/plex"
SAVED_REFERENCE = "keyring:mp3-cleaner/plex"
FIRST = "synthetic-first-key-0001"
SECOND = "synthetic-second-key-0002"
THIRD = "synthetic-third-key-0003"
DATA_FOLDER_LOCK = credential_entries.lock_path


class StoreRefused(RuntimeError):
    """What a credential store raises when it refuses; its text repeats a key on purpose."""

    def __init__(self) -> None:
        super().__init__(f"refused {FIRST} {SECOND}")


@pytest.fixture
def store(isolate_credential_store: MemoryKeyring) -> MemoryKeyring:
    return isolate_credential_store


@pytest.fixture(autouse=True)
def lock_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / credential_entries.LOCK_NAME
    monkeypatch.setattr(credential_entries, "lock_path", lambda: path)
    return path


@pytest.fixture(autouse=True)
def nothing_is_told(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """No log line of any level may hold a key."""

    with caplog.at_level(logging.DEBUG):
        yield
    for key in (FIRST, SECOND, THIRD):
        assert key not in caplog.text


def read(reference: str = REFERENCE) -> str | None:
    return SecureCredentialResolver().resolve(reference)


def refuse(store: MemoryKeyring, *calls: tuple[str, str]) -> None:
    """The store refuses each (action, service); every service with ``*``."""

    def check(action: str, service: str, _username: str) -> None:
        if (action, service) in calls or (action, "*") in calls:
            raise StoreRefused

    store.refuse = check


def restart() -> None:
    """What a process remembers about entries it could not copy ends with it."""

    credential_entries._NOT_COPIED.clear()


# -- names ----------------------------------------------------------------------------------------


def test_a_new_key_is_saved_under_the_beatneat_name_only(store: MemoryKeyring) -> None:
    store_keyring_secret(REFERENCE, f" {FIRST} ")

    assert store.entries == {NEW: FIRST}
    assert read() == FIRST


def test_a_reference_saved_by_an_earlier_version_means_the_same_key(store: MemoryKeyring) -> None:
    assert keyring_target(SAVED_REFERENCE) == keyring_target(REFERENCE) == NEW
    assert keyring_target("keyring:mp3-cleaner/acoustid-user") == keyring_target(
        ACOUSTID_USER_KEY_REFERENCE
    )
    assert keyring_target("keyring:my-own-vault/plex") == ("my-own-vault", "plex")

    store_keyring_secret(SAVED_REFERENCE, FIRST)

    assert store.entries == {NEW: FIRST}
    assert read(SAVED_REFERENCE) == read(REFERENCE) == FIRST


def test_a_key_someone_keeps_under_their_own_service_is_left_alone(store: MemoryKeyring) -> None:
    store.entries = {("my-own-vault", "plex"): FIRST, OLD: SECOND}

    assert read("keyring:my-own-vault/plex") == FIRST
    store_keyring_secret("keyring:my-own-vault/plex", THIRD)
    assert delete_keyring_secret("keyring:my-own-vault/plex") is True

    assert store.entries == {OLD: SECOND}


# -- the copy -------------------------------------------------------------------------------------


def test_an_earlier_key_is_copied_checked_and_stays(store: MemoryKeyring) -> None:
    store.entries = {OLD: FIRST}

    assert read() == FIRST
    assert store.entries == {OLD: FIRST, NEW: FIRST}
    write = store.calls.index(("set", *NEW))
    assert ("get", *NEW) in store.calls[write + 1 :], "the copy was not read back"

    store.calls.clear()
    assert read() == FIRST
    assert store.calls == [("get", *NEW)], "a copied key needs one read"


def test_the_beatneat_entry_wins_over_a_different_earlier_one(store: MemoryKeyring) -> None:
    store.entries = {OLD: FIRST, NEW: SECOND}

    assert read() == SECOND
    assert store.entries == {OLD: FIRST, NEW: SECOND}


def test_no_key_under_either_name_is_no_key(store: MemoryKeyring) -> None:
    assert read() is None
    store.entries = {NEW: "  ", OLD: FIRST}
    assert read() == FIRST, "an empty entry is not a key"


@pytest.mark.parametrize("service", ["beatneat", "mp3-cleaner"])
def test_a_locked_store_is_an_error_not_a_missing_key(store: MemoryKeyring, service: str) -> None:
    """Reading the earlier entry after an error could bring an old key back."""

    store.entries = {OLD: FIRST} if service == "mp3-cleaner" else {OLD: FIRST, NEW: SECOND}
    refuse(store, ("get", service))

    with pytest.raises(CredentialResolutionError, match="unavailable") as caught:
        read()

    _tells_nothing(caught.value)
    assert all(action == "get" for action, _service, _name in store.calls)


def test_a_read_only_store_keeps_the_earlier_key_in_use(
    store: MemoryKeyring, caplog: pytest.LogCaptureFixture
) -> None:
    store.entries = {OLD: FIRST}
    refuse(store, ("set", "*"), ("delete", "*"))

    assert [read() for _ in range(3)] == [FIRST] * 3

    assert store.entries == {OLD: FIRST}
    assert store.calls.count(("set", *NEW)) == 1, "one attempt for each start of the app"
    assert "earlier entry stays in use" in caplog.text
    store.refuse = None
    restart()
    assert read() == FIRST
    assert store.entries == {OLD: FIRST, NEW: FIRST}


def test_a_copy_that_arrives_damaged_is_taken_away_again(
    store: MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.entries = {OLD: FIRST}
    save = store.set_password
    monkeypatch.setattr(store, "set_password", lambda s, n, key: save(s, n, key[:5]))

    assert read() == FIRST
    assert store.entries == {OLD: FIRST}
    assert read() == FIRST


def test_a_copy_the_store_wrote_and_then_refused_is_used_or_removed(store: MemoryKeyring) -> None:
    """Halfway: the write arrives, then every later answer fails."""

    store.entries = {OLD: FIRST}

    def fail_after_the_write(action: str, _service: str, _username: str) -> None:
        if any(call[0] == "set" for call in store.calls[:-1]):
            raise StoreRefused

    store.refuse = fail_after_the_write
    assert read() == FIRST

    store.refuse = None
    restart()
    assert read() == FIRST


def test_without_a_data_folder_the_earlier_key_is_used_and_nothing_is_written(
    store: MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.entries = {OLD: FIRST}
    monkeypatch.setattr(credential_entries, "lock_path", lambda: None)

    assert read() == FIRST
    assert store.entries == {OLD: FIRST}

    store_keyring_secret(REFERENCE, SECOND)
    assert read() == SECOND


def test_safe_mode_uses_an_earlier_key_without_copying_it(store: MemoryKeyring) -> None:
    """Safe Mode saves nothing; the next ordinary start copies the key."""

    store.entries = {OLD: FIRST}
    credential_entries.copy_earlier_entries(False)
    assert read() == FIRST
    assert store.entries == {OLD: FIRST}

    credential_entries.copy_earlier_entries(True)
    assert read() == FIRST
    assert store.entries == {OLD: FIRST, NEW: FIRST}


# -- replacing ------------------------------------------------------------------------------------


def test_replacing_a_key_updates_the_earlier_entry_so_going_back_works(
    store: MemoryKeyring,
) -> None:
    store.entries = {OLD: FIRST}

    store_keyring_secret(REFERENCE, SECOND)

    assert store.entries == {NEW: SECOND, OLD: SECOND}


def test_an_earlier_entry_that_cannot_be_updated_is_removed(store: MemoryKeyring) -> None:
    store.entries = {OLD: FIRST, NEW: FIRST}
    refuse(store, ("set", "mp3-cleaner"))

    store_keyring_secret(REFERENCE, SECOND)

    assert store.entries == {NEW: SECOND}


def test_a_stale_earlier_entry_never_wins(
    store: MemoryKeyring, caplog: pytest.LogCaptureFixture
) -> None:
    store.entries = {OLD: FIRST, NEW: FIRST}
    refuse(store, ("set", "mp3-cleaner"), ("delete", "mp3-cleaner"))

    store_keyring_secret(REFERENCE, SECOND)

    assert store.entries == {OLD: FIRST, NEW: SECOND}
    assert "This version uses the new key" in caplog.text
    restart()
    assert read() == SECOND


@pytest.mark.parametrize("entries", [{OLD: FIRST}, {OLD: FIRST, NEW: FIRST}, {}])
def test_a_refused_save_changes_nothing_and_says_so(
    store: MemoryKeyring, entries: dict[tuple[str, str], str]
) -> None:
    store.entries = dict(entries)
    refuse(store, ("set", "*"))

    with pytest.raises(CredentialStorageError, match="unavailable") as caught:
        store_keyring_secret(REFERENCE, SECOND)

    _tells_nothing(caught.value)
    assert store.entries == entries


@pytest.mark.parametrize("entries", [{OLD: FIRST}, {OLD: FIRST, NEW: FIRST}])
def test_a_save_that_fails_after_writing_puts_the_key_back(
    store: MemoryKeyring, monkeypatch: pytest.MonkeyPatch, entries: dict[tuple[str, str], str]
) -> None:
    store.entries = dict(entries)
    save = store.set_password

    def half(service: str, username: str, value: str) -> None:
        save(service, username, value)
        if value == SECOND:
            raise StoreRefused

    monkeypatch.setattr(store, "set_password", half)
    with pytest.raises(CredentialStorageError):
        store_keyring_secret(REFERENCE, SECOND)

    assert store.entries == entries
    assert read() == FIRST


# -- clearing -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entries", "removed"),
    [({OLD: FIRST}, True), ({NEW: FIRST}, True), ({OLD: FIRST, NEW: SECOND}, True), ({}, False)],
)
def test_clearing_removes_both_entries(
    store: MemoryKeyring, entries: dict[tuple[str, str], str], removed: bool
) -> None:
    store.entries = dict(entries)

    assert delete_keyring_secret(REFERENCE) is removed

    assert store.entries == {}
    assert read() is None


@pytest.mark.parametrize("answer", [StoreRefused, PasswordDeleteError])
def test_a_clear_that_stops_halfway_never_brings_an_old_key_back(
    store: MemoryKeyring, answer: type[Exception]
) -> None:
    """Some stores answer "not found" when they refuse, so absence is checked."""

    store.entries = {OLD: FIRST, NEW: SECOND}
    refused = {"mp3-cleaner"}

    def check(action: str, service: str, _username: str) -> None:
        if action == "delete" and service in refused:
            raise answer()

    store.refuse = check
    with pytest.raises(CredentialStorageError, match="unavailable") as caught:
        delete_keyring_secret(REFERENCE)
    _tells_nothing(caught.value)
    assert read() == SECOND

    refused.clear()
    refused.add("beatneat")
    with pytest.raises(CredentialStorageError):
        delete_keyring_secret(REFERENCE)
    assert store.entries == {NEW: SECOND}, "what is left is the current key, not the old one"

    refused.clear()
    assert delete_keyring_secret(REFERENCE) is True
    assert store.entries == {}


# -- two programs at once -------------------------------------------------------------------------


def _before_the_lock(monkeypatch: pytest.MonkeyPatch, action: Callable[[], None]) -> None:
    """Another program acts after a read found the earlier key and before it holds the lock."""

    exclusive = credential_entries.exclusive

    def late(seconds: float = credential_entries.LOCK_SECONDS) -> AbstractContextManager[bool]:
        monkeypatch.setattr(credential_entries, "exclusive", exclusive)
        action()
        return exclusive(seconds)

    monkeypatch.setattr(credential_entries, "exclusive", late)


def test_a_copy_never_lands_on_a_key_saved_meanwhile(
    store: MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desktop finds only the earlier key; before it copies, the key is replaced."""

    store.entries = {OLD: FIRST}

    def replace() -> None:
        store_keyring_secret(REFERENCE, SECOND)
        store.entries[OLD] = FIRST  # as if its update had failed too

    _before_the_lock(monkeypatch, replace)
    assert read() == SECOND
    assert store.entries[NEW] == SECOND


def test_a_copy_never_brings_back_a_key_cleared_meanwhile(
    store: MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.entries = {OLD: FIRST}

    _before_the_lock(monkeypatch, lambda: assert_removed(REFERENCE))
    assert read() is None
    assert store.entries == {}


def assert_removed(reference: str) -> None:
    assert delete_keyring_secret(reference) is True


def test_a_read_does_not_wait_while_another_program_changes_a_key(store: MemoryKeyring) -> None:
    store.entries = {OLD: FIRST}
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with credential_entries.exclusive() as locked:
            assert locked
            held.set()
            done.wait(30)

    other = threading.Thread(target=hold)
    other.start()
    try:
        assert held.wait(30)
        assert read() == FIRST
        assert store.entries == {OLD: FIRST}, "no copy without the lock"
        with (
            pytest.raises(CredentialStorageError, match="Try again"),
            credential_entries.exclusive(seconds=0),
        ):
            raise AssertionError("two holders")
    finally:
        done.set()
        other.join(30)
    assert read() == FIRST
    assert store.entries == {OLD: FIRST, NEW: FIRST}


def test_the_lock_is_free_again_after_an_error(lock_file: Path) -> None:
    with pytest.raises(RuntimeError, match="stop"), credential_entries.exclusive():
        with credential_entries.exclusive(seconds=0) as nested:
            assert nested
        raise RuntimeError("stop")
    with credential_entries.exclusive(seconds=0) as held:
        assert held
    assert lock_file.read_bytes() == b"", "the lock file holds nothing"


def test_the_lock_never_creates_a_data_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Which library opens depends on the folders that exist."""

    from beatneat import platform_paths

    folder = tmp_path / "BeatNeat" / "v0"
    monkeypatch.setattr(credential_entries, "lock_path", DATA_FOLDER_LOCK)
    monkeypatch.setattr(platform_paths, "platform_data_dir", lambda: folder)
    assert credential_entries.lock_path() is None
    with credential_entries.exclusive() as held:
        assert held is False
    assert not folder.parent.exists()
    folder.mkdir(parents=True)
    assert credential_entries.lock_path() == folder / credential_entries.LOCK_NAME

    def undecided() -> Path:
        raise platform_paths.DataFolderStartupError("two libraries")

    monkeypatch.setattr(platform_paths, "platform_data_dir", undecided)
    assert credential_entries.lock_path() is None


def _tells_nothing(error: BaseException) -> None:
    """Neither the error nor anything attached to it repeats the store's own words."""

    text = "".join(traceback.format_exception(error))
    assert FIRST not in text and SECOND not in text
    assert error.__cause__ is None and error.__context__ is None
