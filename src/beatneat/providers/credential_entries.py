"""Saved keys in the operating system's credential store, under BeatNeat's name (0.9.1).

BeatNeat 0.9.0 and earlier saved every key under the app's former name (``mp3-cleaner``). Keys are
now saved under ``beatneat``, and nobody has to enter one again:

* **A read** looks under the BeatNeat name, then under the former one. A key found only there is
  used at once and copied. The copy counts when reading it back gives the same text; anything else
  is taken away again and the former entry keeps working. An error is never read as "no key".
* **The former entry stays,** so an earlier version still works after going back. Replacing a key
  updates it too (or removes it when it can't be changed), so it never holds an outdated key.
* **Clearing a key** removes both entries, the former one first: a clear that stops halfway
  leaves the current key in place, never an old one that would come back.

Every change is made while holding one lock file beside the database, for all of the user's
BeatNeat processes. Without it, a copy could land on a key another process saved a moment earlier,
and the Windows backend of ``keyring`` could lose one of two entries written to the same service at
the same time. A read never waits for the lock: it uses the key it found and a later read copies it.

No key, and no text of the store's own errors, is ever put in a log line or an exception here.
"""

from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Final, Protocol, cast

from beatneat.file_locations import _lock_handle

CREDENTIAL_SERVICE: Final = "beatneat"
PLUGIN_SIGNING_SERVICE: Final = "BeatNeat plugin signing"
# The services of 0.9.0 and earlier. Their entries are read, kept up to date and cleared, and a
# saved settings reference may still name the first one.
EARLIER_SERVICES: Final = {
    CREDENTIAL_SERVICE: "mp3-cleaner",
    PLUGIN_SIGNING_SERVICE: "MP3 Cleaner plugin signing",
}
LOCK_NAME: Final = "credentials.lock"
LOCK_SECONDS: Final = 5.0
UNAVAILABLE: Final = "Credential store is unavailable."
BUSY: Final = "Another BeatNeat window or server is changing a saved key now. Try again."

_LOGGER = logging.getLogger(__name__)
_HELD = threading.local()
# Entries this process could not copy: they are read under the former name until it ends, without
# another attempt (and, on some systems, another prompt) at every read.
_NOT_COPIED: set[tuple[str, str]] = set()
_COPYING = True


class CredentialResolutionError(RuntimeError):
    """A sanitized failure to access the configured credential store."""


class CredentialStorageError(RuntimeError):
    """A sanitized failure to write to the configured credential store."""


class CredentialBackend(Protocol):
    """The part of the ``keyring`` module used here (tests give a fake)."""

    def get_password(self, service_name: str, username: str) -> str | None: ...

    def set_password(self, service_name: str, username: str, password: str) -> None: ...

    def delete_password(self, service_name: str, username: str) -> None: ...


def default_backend() -> CredentialBackend:
    """The operating system's credential store (the ``keyring`` package)."""

    import keyring

    return cast(CredentialBackend, keyring)


def current_service(service: str) -> str:
    """The service a settings reference means: the former app name is BeatNeat's own."""

    return CREDENTIAL_SERVICE if service == EARLIER_SERVICES[CREDENTIAL_SERVICE] else service


# -- one change at a time -------------------------------------------------------------------------


def lock_path() -> Path | None:
    """The lock file in the data folder, or None while that folder does not exist.

    The folder is never created here: which library opens depends on the folders that exist."""

    from beatneat.platform_paths import platform_data_dir

    try:
        folder = platform_data_dir()
        return folder / LOCK_NAME if folder.is_dir() else None
    except (OSError, RuntimeError):  # no folder, or two libraries and no choice between them yet
        return None


@contextlib.contextmanager
def exclusive(seconds: float = LOCK_SECONDS) -> Iterator[bool]:
    """One change of the saved keys at a time, across this user's processes and threads.

    True while the lock is held, False when there is no file to lock; ``CredentialStorageError``
    when another process still holds it after ``seconds``. A nested use keeps the outer lock, and
    closing the file releases it, even after a crash."""

    if getattr(_HELD, "held", False):
        yield True
        return
    path = lock_path()
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = None if path is None else os.open(path, flags, 0o600)
    except OSError:
        descriptor = None
    if descriptor is None:
        yield False
        return
    try:
        held = _locked(descriptor, time.monotonic() + seconds)
        _HELD.held = held
        try:
            yield held
        finally:
            _HELD.held = False
    finally:
        os.close(descriptor)


def _locked(descriptor: int, deadline: float) -> bool:
    """Wait for the lock: False where this disk has no locks, an error when it stays taken."""

    while True:
        try:
            _lock_handle(descriptor, exclusive=True)
        except OSError as error:
            taken = isinstance(error, BlockingIOError) or getattr(error, "winerror", None) == 33
            if not taken:
                return False
        else:
            return True
        if time.monotonic() >= deadline:
            raise CredentialStorageError(BUSY)
        time.sleep(0.02)


# -- one entry ------------------------------------------------------------------------------------


def _get(store: CredentialBackend, service: str, username: str) -> str | None:
    """The stored text, or None when there is none (or only blanks)."""

    try:
        value = store.get_password(service, username)
    except Exception:
        failed = True
    else:
        failed = False
    if failed:  # outside the handler, so the store's own error is not attached either
        raise CredentialResolutionError(UNAVAILABLE)
    return value if value and value.strip() else None


def _set(store: CredentialBackend, service: str, username: str, value: str) -> bool:
    """Whether the store accepted the value."""

    try:
        store.set_password(service, username, value)
    except Exception:
        return False
    return True


def _delete(store: CredentialBackend, service: str, username: str) -> bool:
    """True when an entry was removed, False when there was none; an error when it remains."""

    from keyring.errors import PasswordDeleteError

    try:
        store.delete_password(service, username)
    except PasswordDeleteError:
        refused = False
    except Exception:
        refused = True
    else:
        return True
    if not refused:
        # "Not found" for most stores; some answer the same way when they refuse.
        try:
            refused = store.get_password(service, username) is not None
        except Exception:
            refused = True
    if refused:
        raise CredentialStorageError(UNAVAILABLE)
    return False


def copy_earlier_entries(enabled: bool) -> None:
    """Whether a key found only under the former name is copied: not in Safe Mode, which saves
    nothing. It is read either way."""

    global _COPYING
    _COPYING = enabled


def read_entry(
    service: str, username: str, *, backend: CredentialBackend | None = None
) -> str | None:
    """The saved key, copied to the BeatNeat name when only the former one has it."""

    store = backend or default_backend()
    value = _get(store, service, username)
    earlier = EARLIER_SERVICES.get(service)
    if value is not None or earlier is None:
        return value
    value = _get(store, earlier, username)
    if value is None or not _COPYING or (service, username) in _NOT_COPIED:
        return value
    try:
        with exclusive(seconds=0) as held:
            if not held:
                return value
            # Another process may have copied, replaced or cleared the key since.
            current = _get(store, service, username)
            if current is not None:
                return current
            value = _get(store, earlier, username)
            if value is not None:
                _copy(store, service, username, value)
            return value
    except (CredentialStorageError, CredentialResolutionError):
        # Another process changes a key now, or the store went away after answering. A key that
        # was just replaced may be there already; otherwise the one found above is still good.
        with contextlib.suppress(CredentialResolutionError):
            return _get(store, service, username) or value
        return value


def _copy(store: CredentialBackend, service: str, username: str, value: str) -> None:
    """Write the key under the BeatNeat name and read it back, or leave nothing there."""

    _set(store, service, username, value)
    remains = True
    with contextlib.suppress(CredentialResolutionError):
        kept = _get(store, service, username)
        if kept == value:
            return
        remains = kept is not None
    _NOT_COPIED.add((service, username))
    if remains:
        with contextlib.suppress(CredentialStorageError):
            _delete(store, service, username)
            remains = False
    if remains:
        _LOGGER.warning(
            "A saved key may have been copied incompletely, and the copy could not be removed. "
            "If an account stops working, enter its key again in Settings."
        )
    else:
        _LOGGER.warning(
            "A saved key could not be copied to the BeatNeat name. Its earlier entry stays in use."
        )


def write_entry(
    service: str, username: str, value: str, *, backend: CredentialBackend | None = None
) -> None:
    """Save a key under the BeatNeat name, and keep a former entry from going out of date."""

    store = backend or default_backend()
    with exclusive():
        try:
            before = _get(store, service, username)
        except CredentialResolutionError:
            before = None
            unknown = True
        else:
            unknown = False
        if not _set(store, service, username, value):
            if not unknown:
                _put_back(store, service, username, before)
            raise CredentialStorageError(UNAVAILABLE)
        _NOT_COPIED.discard((service, username))
        earlier = EARLIER_SERVICES.get(service)
        if earlier is None:
            return
        try:
            if _get(store, earlier, username) is None:
                return
        except CredentialResolutionError:
            pass
        if _set(store, earlier, username, value):
            return
        try:
            _delete(store, earlier, username)
        except CredentialStorageError:
            _LOGGER.warning(
                "A key was replaced, but its entry for BeatNeat 0.9.0 and earlier could not be "
                "changed. This version uses the new key."
            )


def _put_back(store: CredentialBackend, service: str, username: str, before: str | None) -> None:
    """After a refused save: the entry as it was, when the store changed it all the same."""

    with contextlib.suppress(CredentialResolutionError, CredentialStorageError):
        if _get(store, service, username) == before:
            return
        if before is None:
            _delete(store, service, username)
        else:
            _set(store, service, username, before)


def remove_entry(service: str, username: str, *, backend: CredentialBackend | None = None) -> bool:
    """Clear a key under both names; whether there was one. An error leaves the current entry."""

    store = backend or default_backend()
    earlier = EARLIER_SERVICES.get(service)
    with exclusive():
        had_earlier = earlier is not None and _delete(store, earlier, username)
        had_current = _delete(store, service, username)
        _NOT_COPIED.discard((service, username))
    return had_earlier or had_current


__all__ = [
    "BUSY",
    "CREDENTIAL_SERVICE",
    "EARLIER_SERVICES",
    "LOCK_NAME",
    "PLUGIN_SIGNING_SERVICE",
    "UNAVAILABLE",
    "CredentialBackend",
    "CredentialResolutionError",
    "CredentialStorageError",
    "copy_earlier_entries",
    "current_service",
    "default_backend",
    "exclusive",
    "lock_path",
    "read_entry",
    "remove_entry",
    "write_entry",
]
