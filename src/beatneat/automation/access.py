"""Who may call the running automation API, and how clients find it (0.7.54).

Measured during a long write batch: ``library.play.status`` answered in 0.03 s, but a client could
not tell "busy" from "down", the bearer token existed only in an operator's temporary file, and
there was one full-access token. This module holds:

* **Tokens.** The full-access token is ``--token``, else ``BEATNEAT_API_TOKEN``, else a stable
  generated token kept in the OS credential store (Windows Credential Manager through ``keyring``,
  service ``beatneat``, user ``automation-api-token``), so clients survive restarts. A
  playback-only token (user ``automation-api-playback-token``, or
  ``BEATNEAT_API_PLAYBACK_TOKEN``) is issued beside it when the setting
  ``automation_playback_token_enabled`` is on. A credential store that cannot be used leaves an
  ephemeral token for this server run (said so on stderr, never printing the token).
* **One token for every program** (0.9.1). The token of 0.9.0 and earlier (service
  ``mp3-cleaner``) is copied, never replaced by a new one. Of two servers that start at the same
  moment without a token, one stores it and the other uses that one. A store that can't be read
  may hold a token other programs use, so nothing is written to it then.
* **Scopes.** ``full`` may call everything; ``playback`` only the operations in
  ``SCOPE_OPERATIONS["playback"]`` (play, stop, pause, resume, status, Plex track links, the
  readiness endpoints and the read-only status). A further scope is one more entry there.
* **Publication.** The server writes each token to a file only the signed-in user can read
  (``publish_secret_file``: on Windows a protected DACL granting the current user alone, set when
  the file is created and read back before it counts; elsewhere mode 0600), and a connection file
  ``automation-api.json`` (URL, process, token files, client retry window) beside it. If the
  permission cannot be set or verified, nothing is written. Tokens are never logged.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import logging
import os
import secrets
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from beatneat import __version__, data_folders, platform_paths
from beatneat.config import UserSettings
from beatneat.environment_names import environment_value
from beatneat.providers import credential_entries

_LOGGER = logging.getLogger(__name__)

type TokenScope = Literal["full", "playback"]
type TokenSource = Literal["argument", "environment", "credential_store", "generated", "ephemeral"]

FULL_TOKEN_KEY: Final = "automation-api-token"
PLAYBACK_TOKEN_KEY: Final = "automation-api-playback-token"
TOKEN_ENVIRONMENT: Final = "BEATNEAT_API_TOKEN"
PLAYBACK_TOKEN_ENVIRONMENT: Final = "BEATNEAT_API_PLAYBACK_TOKEN"
TOKEN_FILE_NAME: Final = "automation-api-token.txt"
PLAYBACK_TOKEN_FILE_NAME: Final = "automation-api-playback-token.txt"
CONNECTION_FILE_NAME: Final = "automation-api.json"
CONNECTION_SCHEMA: Final = "mp3-cleaner-automation-connection-v1"
MINIMUM_TOKEN_LENGTH: Final = 8

# The catalog operations each limited scope may call (generic route and MCP-equivalents).
SCOPE_OPERATIONS: Final[Mapping[str, frozenset[str]]] = {
    "playback": frozenset(
        {
            "library.play",
            "library.play.stop",
            "library.play.pause",
            "library.play.resume",
            "library.play.status",
            "plex.track.links",
            "system.status",
            "system.activity",
        }
    ),
}
# The typed HTTP routes (method, route template) each limited scope may call.
SCOPE_ROUTES: Final[Mapping[str, frozenset[tuple[str, str]]]] = {
    "playback": frozenset(
        {
            ("POST", "/v1/library/play"),
            ("POST", "/v1/library/play/stop"),
            ("POST", "/v1/library/play/pause"),
            ("POST", "/v1/library/play/resume"),
            ("GET", "/v1/library/play/status"),
            ("POST", "/v1/plex/track-links"),
            ("GET", "/v1/status/busy"),
            ("GET", "/v1/system/status"),
            ("GET", "/v1/system/activity"),
        }
    ),
}


class TokenPublicationError(RuntimeError):
    """A token file could not be written with a user-only permission; nothing was written."""


class TokenStore(Protocol):
    """Where generated tokens persist between server runs."""

    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...


class KeyringTokenStore:
    """The OS credential store (Windows Credential Manager) through ``keyring``."""

    def get(self, key: str) -> str | None:
        value = credential_entries.read_entry(credential_entries.CREDENTIAL_SERVICE, key)
        return value.strip() if value else None

    def set(self, key: str, value: str) -> None:
        credential_entries.write_entry(credential_entries.CREDENTIAL_SERVICE, key, value)


# Tests replace this factory; production uses the OS credential store.
token_store_factory: Callable[[], TokenStore] = KeyringTokenStore


@dataclass(frozen=True, slots=True)
class ApiTokens:
    """The tokens one API server accepts, and where each came from (never the values)."""

    full: str
    full_source: TokenSource
    playback: str | None = None
    playback_source: TokenSource | None = None
    warnings: tuple[str, ...] = ()

    def scope_of(self, presented: str) -> TokenScope | None:
        """The scope of a presented token (constant-time comparisons), or None."""

        scope: TokenScope | None = None
        if hmac.compare_digest(presented.encode(), self.full.encode()):
            scope = "full"
        if self.playback is not None and hmac.compare_digest(
            presented.encode(), self.playback.encode()
        ):
            scope = scope or "playback"
        return scope

    def describe(self) -> dict[str, object]:
        return {
            "full_token_source": self.full_source,
            "playback_token": self.playback is not None,
            "playback_token_source": self.playback_source,
        }


def _usable_token(value: str | None) -> str | None:
    return value if value is not None and len(value) >= MINIMUM_TOKEN_LENGTH else None


def generate_token() -> str:
    """A new random bearer token (256 bits, URL-safe)."""

    return secrets.token_urlsafe(32)


def resolve_api_tokens(
    settings: UserSettings,
    *,
    explicit: str | None = None,
    environment: Mapping[str, str] | None = None,
    store: TokenStore | None = None,
) -> ApiTokens:
    """The full and playback tokens of a starting API server (see the module docstring)."""

    env = os.environ if environment is None else environment
    warnings: list[str] = []
    resolved_store = store
    if resolved_store is None:
        try:
            resolved_store = token_store_factory()
        except Exception:
            resolved_store = None

    def stored(key: str, label: str) -> tuple[str, TokenSource]:
        if resolved_store is None:
            warnings.append(f"no credential store; the {label} token lasts for this run")
            return generate_token(), "ephemeral"
        token = generate_token()
        try:
            existing = _usable_token(resolved_store.get(key))
            if existing is None:
                with credential_entries.exclusive():
                    # Another server may have stored its token since: both use that one.
                    existing = _usable_token(resolved_store.get(key))
                    if existing is None:
                        resolved_store.set(key, token)
                        return token, "generated"
            return existing, "credential_store"
        except Exception:
            # A store that can't be read may hold the token other programs use: never replace it.
            warnings.append(
                f"the credential store is unavailable; the {label} token lasts for this run"
            )
            return token, "ephemeral"

    full_from_environment = (environment_value(TOKEN_ENVIRONMENT, environment=env) or "").strip()
    full: str
    full_source: TokenSource
    if explicit is not None and explicit.strip():
        full, full_source = explicit.strip(), "argument"
    elif full_from_environment:
        full, full_source = full_from_environment, "environment"
    else:
        full, full_source = stored(FULL_TOKEN_KEY, "API")
    if len(full) < MINIMUM_TOKEN_LENGTH:
        raise ValueError("The API token must contain at least eight characters.")
    playback: str | None = None
    playback_source: TokenSource | None = None
    if settings.automation_playback_token_enabled:
        playback_from_environment = (
            environment_value(PLAYBACK_TOKEN_ENVIRONMENT, environment=env) or ""
        ).strip()
        if playback_from_environment:
            playback, playback_source = playback_from_environment, "environment"
        else:
            playback, playback_source = stored(PLAYBACK_TOKEN_KEY, "playback")
        if len(playback) < MINIMUM_TOKEN_LENGTH or hmac.compare_digest(
            playback.encode(), full.encode()
        ):
            raise ValueError("The playback token must be at least eight characters and differ.")
    return ApiTokens(full, full_source, playback, playback_source, tuple(warnings))


def configured_full_token_reader(tokens: ApiTokens) -> Callable[[], str | None] | None:
    """How a running server reads its configured full-access token again (0.8.62 hardening).

    Review in a browser ends every browser session when the configured token changes while the
    server runs. Only a token from the credential store can change then: the reader answers the
    store's current value (None when none, or one too short to be accepted, is stored) and
    raises when the store cannot be read. A token from ``--token``, the environment or an
    ephemeral one is fixed for the process's life: None, nothing to read. The value is never
    logged or kept.
    """

    if tokens.full_source not in {"credential_store", "generated"}:
        return None

    def read() -> str | None:
        value = token_store_factory().get(FULL_TOKEN_KEY)
        value = value.strip() if value else None
        return value if value and len(value) >= MINIMUM_TOKEN_LENGTH else None

    return read


def scope_allows_operation(scope: TokenScope, operation: str) -> bool:
    return scope == "full" or operation in SCOPE_OPERATIONS.get(scope, frozenset())


def scope_allows_route(scope: TokenScope, method: str, route: str) -> bool:
    return scope == "full" or (method.upper(), route) in SCOPE_ROUTES.get(scope, frozenset())


# -- token files ----------------------------------------------------------------------------------


def default_token_directory() -> Path:
    """Keep discovery files beside the versioned directory of the selected library."""
    return platform_paths.platform_data_dir().parent


def token_file_path(settings: UserSettings) -> Path:
    if settings.automation_token_file:
        return Path(settings.automation_token_file)
    return default_token_directory() / TOKEN_FILE_NAME


def playback_token_file_path(settings: UserSettings) -> Path:
    if settings.automation_playback_token_file:
        return Path(settings.automation_playback_token_file)
    return default_token_directory() / PLAYBACK_TOKEN_FILE_NAME


def connection_file_path(settings: UserSettings) -> Path:
    """Beside the playback token file when that is published, else beside the API token."""

    anchor = (
        playback_token_file_path(settings)
        if settings.automation_playback_token_enabled
        else token_file_path(settings)
    )
    return anchor.parent / CONNECTION_FILE_NAME


@dataclass(frozen=True, slots=True)
class PublishedFiles:
    token_file: Path | None
    playback_token_file: Path | None
    connection_file: Path | None
    refused: tuple[str, ...] = ()

    def describe(self) -> dict[str, object]:
        return {
            "token_file": None if self.token_file is None else str(self.token_file),
            "playback_token_file": (
                None if self.playback_token_file is None else str(self.playback_token_file)
            ),
            "connection_file": None if self.connection_file is None else str(self.connection_file),
            "refused": list(self.refused),
        }


def publish_api_access(
    settings: UserSettings,
    tokens: ApiTokens,
    *,
    host: str,
    port: int,
    started_at: datetime | None = None,
    restart: Mapping[str, Any] | None = None,
) -> PublishedFiles:
    """Write the enabled token files and the connection file, each readable by the user only.

    A file whose permission cannot be set is not written (its reason is in ``refused``; the
    server still runs and its other files are still published). ``restart`` (0.8.20;
    ``automation/server_restart.describe_process``): how the server was started, so a desktop
    that drained it can start it again when it closes.
    """

    refused: list[str] = []
    token_file: Path | None = None
    playback_file: Path | None = None
    if settings.automation_token_file_enabled:
        path = token_file_path(settings)
        try:
            publish_secret_file(path, tokens.full + "\n", waits=True)
            token_file = path
        except TokenPublicationError as exc:
            refused.append(f"API token file: {exc}")
    if tokens.playback is not None:
        path = playback_token_file_path(settings)
        try:
            publish_secret_file(path, tokens.playback + "\n", waits=True)
            playback_file = path
        except TokenPublicationError as exc:
            refused.append(f"playback token file: {exc}")
    connection: Path | None = None
    if token_file is not None or playback_file is not None:
        path = connection_file_path(settings)
        document = {
            "schema": CONNECTION_SCHEMA,
            "url": f"http://{_url_host(host)}:{port}",
            "host": host,
            "port": port,
            "pid": os.getpid(),
            "started_at": (started_at or datetime.now(UTC)).isoformat(),
            "application_version": __version__,
            "token_file": None if token_file is None else str(token_file),
            "playback_token_file": None if playback_file is None else str(playback_file),
            "client_retry_seconds": settings.automation_client_retry_seconds,
            "health": "/health",
            "busy": "/v1/status/busy",
        }
        if restart is not None:
            document["restart"] = dict(restart)
        try:
            content = json.dumps(document, indent=2, sort_keys=True) + "\n"
            publish_secret_file(path, content, waits=True)
            connection = path
        except TokenPublicationError as exc:
            refused.append(f"connection file: {exc}")
    for reason in refused:
        _LOGGER.warning("automation api: not published: %s", reason)
    return PublishedFiles(token_file, playback_file, connection, tuple(refused))


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def publish_secret_file(path: Path, content: str | bytes, *, waits: bool = False) -> None:
    """Write ``content`` to ``path`` so that only the current user can read it, or nothing.

    The file is created under a temporary name already carrying the restrictive permission
    (Windows: a protected DACL with one ACE, full control for the current user's SID; POSIX:
    mode 0600), filled, flushed, renamed over ``path`` and its permission read back; any failure
    removes what was written and raises ``TokenPublicationError``. ``waits``: up to two seconds
    for a program that has the old file open (not on the window's own thread).
    """

    target = Path(path)
    try:
        data_folders.ensure_folder_location(target.parent)
        data_folders.verify_file_location(target)
    except OSError as exc:
        raise TokenPublicationError("its folder could not be created") from exc
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    data = content.encode("utf-8") if isinstance(content, str) else content
    try:
        if os.name == "nt":
            _windows_write_user_only(temporary, data)
        else:
            _posix_write_user_only(temporary, data)
        _replace(temporary, target, _READER_DELAYS if waits and os.name == "nt" else ())
        if not file_is_user_only(target):
            raise TokenPublicationError("its user-only permission could not be verified")
    except TokenPublicationError:
        _remove_quietly(temporary)
        _remove_quietly(target)
        raise
    except OSError as exc:
        _remove_quietly(temporary)
        why = type(exc).__name__
        if waits and os.name == "nt" and isinstance(exc, PermissionError):
            why += "; perhaps another program has it open"
        raise TokenPublicationError(f"it could not be written ({why})") from exc


# 0.9.11: the same short waits as ``filesystem_safety.wait_for_tag_access``.
_READER_DELAYS: Final = (0.05, 0.10, 0.20, 0.40, 0.60, 0.65)


def _replace(temporary: Path, target: Path, delays: tuple[float, ...]) -> None:
    """Windows refuses to replace a file that a program has open, also one that only reads it. A
    server published its address only once, so its clients kept the old one until it restarted."""

    for delay in (*delays, None):
        data_folders.verify_file_location(temporary)
        try:
            os.replace(temporary, target)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def file_is_user_only(path: Path) -> bool:
    """Whether only the current user may access ``path`` (its DACL / mode, read back)."""

    if os.name == "nt":
        return _windows_dacl_sddl(path) == _user_only_sddl()
    info = path.stat()
    owner = os.getuid()  # type: ignore[attr-defined,unused-ignore]
    return (info.st_mode & 0o077) == 0 and info.st_uid == owner


def _remove_quietly(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


def _posix_write_user_only(path: Path, data: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)  # type: ignore[attr-defined,unused-ignore]
        os.write(descriptor, data)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _user_only_sddl() -> str:
    """A protected DACL with one ACE: full control for the current user's SID."""

    return f"D:P(A;;FA;;;{_windows_user_sid()})"


# -- Windows security descriptors (ctypes, no extra dependency) ------------------------------------

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = (
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", wintypes.LPVOID),
            ("bInheritHandle", wintypes.BOOL),
        )

    _TOKEN_QUERY = 0x0008
    _TOKEN_USER_CLASS = 1
    _SDDL_REVISION_1 = 1
    _GENERIC_WRITE = 0x40000000
    _CREATE_NEW = 1
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    _SE_FILE_OBJECT = 1
    _DACL_SECURITY_INFORMATION = 0x00000004

    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.GetCurrentProcess.argtypes = ()
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.LocalFree.restype = wintypes.HLOCAL
    _kernel32.LocalFree.argtypes = (wintypes.HLOCAL,)
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    _kernel32.WriteFile.restype = wintypes.BOOL
    _kernel32.WriteFile.argtypes = (
        wintypes.HANDLE,
        ctypes.c_char_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    )
    _kernel32.FlushFileBuffers.restype = wintypes.BOOL
    _kernel32.FlushFileBuffers.argtypes = (wintypes.HANDLE,)
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    _advapi32.GetTokenInformation.restype = wintypes.BOOL
    _advapi32.GetTokenInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    _advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    _advapi32.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    )
    _advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.GetNamedSecurityInfoW.argtypes = (
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    )
    _advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = (
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(wintypes.ULONG),
    )

    def _windows_check(result: object, what: str) -> None:
        if not result:
            raise TokenPublicationError(f"{what} failed (Windows error {ctypes.get_last_error()})")

    def _windows_user_sid() -> str:
        """The current process user's SID as text (S-1-5-21-...)."""

        token = wintypes.HANDLE()
        _windows_check(
            _advapi32.OpenProcessToken(
                _kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)
            ),
            "OpenProcessToken",
        )
        try:
            needed = wintypes.DWORD()
            _advapi32.GetTokenInformation(token, _TOKEN_USER_CLASS, None, 0, ctypes.byref(needed))
            buffer = ctypes.create_string_buffer(needed.value)
            _windows_check(
                _advapi32.GetTokenInformation(
                    token, _TOKEN_USER_CLASS, buffer, needed, ctypes.byref(needed)
                ),
                "GetTokenInformation",
            )
            sid_pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
            text = wintypes.LPWSTR()
            _windows_check(
                _advapi32.ConvertSidToStringSidW(sid_pointer, ctypes.byref(text)),
                "ConvertSidToStringSidW",
            )
            try:
                return str(text.value)
            finally:
                _kernel32.LocalFree(ctypes.cast(text, wintypes.HLOCAL))
        finally:
            _kernel32.CloseHandle(token)

    def _windows_write_user_only(path: Path, data: bytes) -> None:
        descriptor = ctypes.c_void_p()
        _windows_check(
            _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                _user_only_sddl(), _SDDL_REVISION_1, ctypes.byref(descriptor), None
            ),
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
        )
        try:
            attributes = _SecurityAttributes(
                ctypes.sizeof(_SecurityAttributes), descriptor.value, False
            )
            handle = _kernel32.CreateFileW(
                str(path),
                _GENERIC_WRITE,
                0,
                ctypes.byref(attributes),
                _CREATE_NEW,
                _FILE_ATTRIBUTE_NORMAL,
                None,
            )
            if handle is None or handle == _INVALID_HANDLE_VALUE:
                raise TokenPublicationError(
                    f"CreateFileW failed (Windows error {ctypes.get_last_error()})"
                )
            try:
                written = wintypes.DWORD()
                _windows_check(
                    _kernel32.WriteFile(handle, data, len(data), ctypes.byref(written), None),
                    "WriteFile",
                )
                if written.value != len(data):
                    raise TokenPublicationError("WriteFile wrote fewer bytes than requested")
                _windows_check(_kernel32.FlushFileBuffers(handle), "FlushFileBuffers")
            finally:
                _kernel32.CloseHandle(handle)
        finally:
            _kernel32.LocalFree(descriptor.value)

    def _windows_dacl_sddl(path: Path) -> str:
        """The DACL of ``path`` in SDDL (``D:P(...)``), read back from the file system."""

        descriptor = ctypes.c_void_p()
        status = _advapi32.GetNamedSecurityInfoW(
            str(path),
            _SE_FILE_OBJECT,
            _DACL_SECURITY_INFORMATION,
            None,
            None,
            None,
            None,
            ctypes.byref(descriptor),
        )
        if status != 0:
            raise TokenPublicationError(f"GetNamedSecurityInfoW failed (Windows error {status})")
        try:
            text = wintypes.LPWSTR()
            _windows_check(
                _advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                    descriptor,
                    _SDDL_REVISION_1,
                    _DACL_SECURITY_INFORMATION,
                    ctypes.byref(text),
                    None,
                ),
                "ConvertSecurityDescriptorToStringSecurityDescriptorW",
            )
            try:
                return str(text.value)
            finally:
                _kernel32.LocalFree(ctypes.cast(text, wintypes.HLOCAL))
        finally:
            _kernel32.LocalFree(descriptor.value)

else:

    def _windows_user_sid() -> str:
        raise TokenPublicationError("Windows security descriptors are not available here")

    def _windows_write_user_only(path: Path, data: bytes) -> None:
        raise TokenPublicationError("Windows security descriptors are not available here")

    def _windows_dacl_sddl(path: Path) -> str:
        raise TokenPublicationError("Windows security descriptors are not available here")


def read_token_file(path: Path) -> str | None:
    """A published token (stripped), or None when the file is missing or empty."""

    try:
        data_folders.verify_file_location(path)
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None
