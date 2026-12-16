"""The installer's bridge into an installed version (runs with that version's own Python).

``python -m beatneat.installer.bridge COMMAND`` reads one JSON document on stdin and prints
one line ``MP3C-BRIDGE: {...}`` on stdout. Everything it does goes through the app's own code:
settings and library folders through the automation service's ``settings.update`` and
``library.roots.*`` (the same validation as Settings), credentials through
``providers.credentials`` (the keyring path Settings' Store Key Securely uses), the database
through ``db.engine.create_database`` (it migrates to the newest schema, as a first start does).

A secret arrives on stdin (``{"secret": ...}``), never on the command line, and is never
printed: no command echoes it, and its result says only whether it was stored.

Commands: ``status``, ``db-check``, ``apply-settings``, ``ai-apps`` (what connected AI apps may do),
``settings-get``, ``store-credential``,
``credential-exists``, ``delete-credential``, ``qt-check``, ``speech-check``,
``speech-download``, ``mood-models`` (its download reports ``MP3C-PROGRESS`` lines on stderr).
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from beatneat.data_folders import (
    ensure_data_folder,
    ensure_folder_location,
    library_reader,
    verify_file_location,
)

MARKER: Final = "MP3C-BRIDGE: "
# Progress lines on stderr: seconds since the interpreter started this module, then the phase.
# A check that times out is reported with the last phase it reached.
PHASE: Final = "MP3C-PHASE: "
# 0.8.59: a long command's progress on stderr, one JSON object a line: ``done`` and ``total``
# (bytes for a download) and ``item`` (the file), so the installer shows bytes, a percentage
# and the time left while it runs.
PROGRESS: Final = "MP3C-PROGRESS: "
# At most this often (seconds), and always for the last byte.
PROGRESS_SECONDS: Final = 0.25
_STARTED: Final = time.perf_counter()


def phase(label: str) -> float:
    elapsed = time.perf_counter() - _STARTED
    print(f"{PHASE}{elapsed:.2f} {label}", file=sys.stderr, flush=True)
    return elapsed


def progress_reporter(
    *, clock: Callable[[], float] = time.monotonic, write: Callable[[str], None] | None = None
) -> Callable[[int, int, str], None]:
    """A ``(done, total, item)`` callback that prints :data:`PROGRESS` lines, at most every
    :data:`PROGRESS_SECONDS` (the first and the last always)."""

    last_at = [float("-inf")]
    last_item = [""]

    def emit(text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    out = write or emit

    def report(done: int, total: int, item: str) -> None:
        now = clock()
        if done < total and item == last_item[0] and now - last_at[0] < PROGRESS_SECONDS:
            return
        last_at[0], last_item[0] = now, item
        out(PROGRESS + json.dumps({"done": int(done), "total": int(total), "item": str(item)}))

    return report


def _paths() -> Any:
    from beatneat.config import AppPaths

    paths = AppPaths.from_platform()
    verify_file_location(paths.database_path)
    return paths


def _status(_: dict[str, Any]) -> dict[str, Any]:
    from beatneat import __version__
    from beatneat.db.writer_lease import live_holder

    paths = _paths()
    database = Path(paths.database_path)
    return {
        "version": __version__,
        "data_dir": str(paths.data_dir),
        "database_exists": database.is_file(),
        "live_holder": live_holder(database) if database.is_file() else None,
    }


def _db_check(payload: dict[str, Any]) -> dict[str, Any]:
    """Open at the newest schema. Creation records first start, never an installer hint."""

    from importlib import resources

    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from beatneat.db.engine import create_database

    paths = _paths()
    database = Path(paths.database_path)
    created = not database.is_file()
    ensure_data_folder(database.parent)
    engine = create_database(database)
    try:
        config = Config()
        config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
        heads = sorted(ScriptDirectory.from_config(config).get_heads())
        with engine.connect() as connection:
            current = sorted(MigrationContext.configure(connection).get_current_heads())
    finally:
        engine.dispose()
    return {
        "created": created,
        "revision": current[0] if len(current) == 1 else ",".join(current),
        "heads": heads,
        "at_head": current == heads,
    }


def _service() -> Any:
    from beatneat.automation.service import AutomationService

    paths = _paths()
    ensure_data_folder(paths.data_dir)
    ensure_folder_location(paths.cache_dir)
    return AutomationService.open(paths)


def _clear_validation_restart(payload: dict[str, Any]) -> dict[str, Any]:
    """Retire only the installer's stopped validation server's restart reservation."""

    import socket

    from beatneat.application.upgrade_reservation import (
        API_SERVER_KIND,
        UpgradeReservationStore,
    )
    from beatneat.db.engine import create_database
    from beatneat.db.writer_lease import WriterLease

    paths = _paths()
    store = UpgradeReservationStore(paths.data_dir)
    observed = store.current()
    process_id = payload.get("process_id")
    if (
        observed is None
        or observed.identifier != payload.get("reservation_id")
        or observed.kind != API_SERVER_KIND
        or type(process_id) is not int
        or process_id <= 0
        or observed.holder.rsplit(":", 2)[:2] != [socket.gethostname(), str(process_id)]
        or not Path(paths.database_path).is_file()
    ):
        raise ValueError("The restart reservation does not match the validation server.")
    engine = create_database(paths.database_path)
    lease = WriterLease(engine, kind="guided installer validation")

    def verify_reservation() -> str | None:
        if store.current() != observed:
            return "The validation server's restart reservation changed."
        return None

    lease.before_acquire = verify_reservation
    try:
        if not lease.acquire():
            raise ValueError("The installer could not take the database writer lease.")
        try:
            if not store.clear(observed):
                raise ValueError("The validation server's restart reservation changed.")
        finally:
            lease.release()
    finally:
        engine.dispose()
    return {"cleared": True}


def _settings_get(payload: dict[str, Any]) -> dict[str, Any]:
    keys = [str(key) for key in payload.get("keys", [])]
    service = _service()
    try:
        settings = service.invoke("settings.get", {})
        roots = service.invoke("library.roots.list", {})
    finally:
        service.close()
    values = {key: settings.get(key) for key in keys} if keys else dict(settings)
    return {"values": values, "roots": [_root_path(item) for item in roots.get("items", [])]}


def _root_path(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("path", ""))
    return str(item)


def _apply_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """Save ``changes`` and add or remove library folders; return what was there before."""

    changes = dict(payload.get("changes", {}))
    add_roots = [str(path) for path in payload.get("add_roots", [])]
    remove_roots = [str(path) for path in payload.get("remove_roots", [])]
    service = _service()
    try:
        before = service.invoke("settings.get", {})
        previous = {key: before.get(key) for key in changes}
        effective = {key: value for key, value in changes.items() if before.get(key) != value}
        warnings: list[str] = []
        if effective:
            saved = service.invoke("settings.update", {"changes": effective})
            warnings = [str(item) for item in saved.get("warnings", []) or []]
        existing = {
            os.path.normcase(_root_path(item))
            for item in service.invoke("library.roots.list", {}).get("items", [])
        }
        added: list[str] = []
        for root in add_roots:
            absolute = str(Path(root).expanduser().absolute())
            if os.path.normcase(absolute) in existing:
                continue
            service.invoke("library.roots.add", {"path": absolute, "recursive": True})
            added.append(absolute)
        removed: list[str] = []
        for root in remove_roots:
            result = service.invoke("library.roots.remove", {"path": root})
            if result.get("removed"):
                removed.append(str(result.get("path", root)))
    finally:
        service.close()
    return {
        "previous": previous,
        "changed": sorted(effective),
        "added_roots": added,
        "removed_roots": removed,
        "warnings": warnings,
    }


def _ai_apps(payload: dict[str, Any]) -> dict[str, Any]:
    """Store whether connected AI apps may apply changes, or put back what was there (0.8.67).
    Without either, only say what is stored."""

    from beatneat.application.ai_app_access import (
        read_stored_choice,
        restore_stored_choice,
        save_ai_app_access,
    )

    service = _service()
    try:
        with service.session_factory.begin() as session:
            previous = read_stored_choice(session)
            if "restore" in payload:
                restore_stored_choice(session, payload["restore"])
            elif "may_apply" in payload:
                save_ai_app_access(
                    session, payload["may_apply"] is True, why=payload.get("why", "chosen")
                )
    finally:
        service.close()
    return {"previous": previous}


def _store_credential(payload: dict[str, Any]) -> dict[str, Any]:
    from beatneat.providers.credentials import SecureCredentialResolver, store_keyring_secret

    reference = str(payload["reference"])
    secret = str(payload.get("secret") or "")
    existed = SecureCredentialResolver().resolve(reference) is not None
    store_keyring_secret(reference, secret)
    return {"stored": True, "existed": existed, "reference": reference}


def _credential_exists(payload: dict[str, Any]) -> dict[str, Any]:
    from beatneat.providers.credentials import SecureCredentialResolver

    reference = str(payload["reference"])
    return {"exists": SecureCredentialResolver().resolve(reference) is not None}


def _delete_credential(payload: dict[str, Any]) -> dict[str, Any]:
    from beatneat.providers.credentials import delete_keyring_secret

    return {"deleted": delete_keyring_secret(str(payload["reference"]))}


_DEBUG = {"enabled": False}


def payload_debug() -> bool:
    return _DEBUG["enabled"]


def qt_platform_request(
    environ: Mapping[str, str], platform: str = sys.platform
) -> tuple[str | None, str | None]:
    """What the Qt check asks Qt for, and the plugin it must get (0.8.58); (None, None): what
    the environment names.

    Qt ends a program none of whose platform plugins starts, and when that program has no
    console (the installer starts this check with no window) it first shows its own message
    box, named after the program ("python"), which waits for a click: an unattended setup sat
    on it. On Windows with nothing named, the check asks for the windows plugin with offscreen
    behind it, so a windows plugin that does not start becomes the check's reported failure."""

    if platform == "win32" and not environ.get("QT_QPA_PLATFORM"):
        return "windows;offscreen", "windows"
    return None, None


def _qt_check(payload: dict[str, Any]) -> dict[str, Any]:
    _DEBUG["enabled"] = bool(payload.get("debug"))
    note = ""
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        note = "no display: checked with the offscreen platform"
    request, required = qt_platform_request(os.environ)
    if request is not None:
        os.environ["QT_QPA_PLATFORM"] = request
    if payload_debug():
        # Qt's own account of the plugin search and the platform start, on stderr; the
        # installer shows its last line when the check does not answer.
        os.environ["QT_DEBUG_PLUGINS"] = "1"
        os.environ["QT_LOGGING_RULES"] = "qt.qpa.*=true"
        # Without a console (the installer starts it with no window) Qt sends its messages to
        # the debugger, not to stderr.
        os.environ["QT_FORCE_STDERR_LOGGING"] = "1"
    phase(f"platform asked for: {os.environ.get('QT_QPA_PLATFORM') or 'the default'}")
    phase("importing PySide6")
    from PySide6.QtCore import QLibraryInfo
    from PySide6.QtGui import QGuiApplication

    imported = phase("PySide6 imported; creating QGuiApplication (the platform plugin)")
    application = QGuiApplication(["mp3-cleaner-setup-check"])
    try:
        platform = application.platformName()
    finally:
        application.quit()
    loaded = phase(f"platform plugin '{platform}' loaded")
    if required is not None and platform != required:
        raise RuntimeError(
            f"Qt's {required} platform plugin did not start (Qt fell back to {platform}); "
            "the setup log has Qt's own messages"
        )
    plugins = QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)
    return {
        "platform": platform,
        "plugins": str(plugins),
        "note": note,
        "timings": {"import": round(imported, 2), "plugin": round(loaded - imported, 2)},
    }


def _speech_check(payload: dict[str, Any]) -> dict[str, Any]:
    import importlib

    from beatneat.application.content_speech import cached_model_folder, huggingface_cache

    modules = {}
    for name in ("faster_whisper", "ctranslate2"):
        phase(f"importing {name}")
        module = importlib.import_module(name)
        modules[name] = str(getattr(module, "__version__", "?"))
    phase("speech modules imported")
    model = str(payload.get("model") or "large-v3")
    folder = cached_model_folder(model)
    return {
        "modules": modules,
        "model": model,
        "model_cached": folder is not None,
        "cache_directory": str(huggingface_cache().resolve()),
    }


def _speech_download(payload: dict[str, Any]) -> dict[str, Any]:
    from beatneat.application.content_speech import huggingface_cache
    from beatneat.installer.speech_model import stage_model

    model = str(payload.get("model") or "large-v3")
    stage = Path(payload["stage"])
    return stage_model(model, huggingface_cache().resolve(), stage)


def _download_retention(_: dict[str, Any]) -> dict[str, Any]:
    from contextlib import closing

    from beatneat.db import sqlite_library
    from beatneat.db.settings_repository import USER_SETTINGS_KEY
    from beatneat.installer import DEFAULT_DOWNLOAD_RETENTION_DAYS, MAX_DOWNLOAD_RETENTION_DAYS

    database = Path(_paths().database_path)
    if not database.is_file():
        return {"days": DEFAULT_DOWNLOAD_RETENTION_DAYS}
    uri = f"{database.resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite_library.connect(uri, uri=True, timeout=2)) as connection:
            row = connection.execute(
                "SELECT json_extract(value, '$.installer_download_retention_days') "
                "FROM app_settings WHERE key = ?",
                (USER_SETTINGS_KEY,),
            ).fetchone()
    except sqlite_library.error_types(OSError):
        # Keep existing staging if the current local policy cannot be read.
        return {"days": None}
    days = row[0] if row else None
    if type(days) is int and 1 <= days <= MAX_DOWNLOAD_RETENTION_DAYS:
        return {"days": days}
    return {"days": DEFAULT_DOWNLOAD_RETENTION_DAYS}


def _mood_models(payload: dict[str, Any]) -> dict[str, Any]:
    from beatneat.audio.mood_detector import MODELS_DIRECTORY, installed_mood_model_root
    from beatneat.audio.mood_signal import mood_addon_available
    from beatneat.installer.layout import InstallLayout
    from beatneat.installer.mood_models import install_models, mood_assets
    from beatneat.installer.mood_transfer import checked_attempt, interrupted, report_progress
    from beatneat.installer.pinned_download import inspect_saved_download
    from beatneat.providers.http import ProviderHttpError, ProviderResponseError

    if not mood_addon_available():
        raise ValueError("The pinned local mood runtime is incomplete.")
    reuse = payload.get("reuse_venv")
    folder = installed_mood_model_root()
    venv = folder.parent
    attempt_path = payload.get("attempt")
    attempt = None
    download_root = None
    if isinstance(attempt_path, str):
        layout = InstallLayout(venv.parents[2])
        if layout.venv(venv.parent.name) != venv or not layout.marker.is_file():
            raise ValueError("The model download must belong to the current setup.")
        attempt = checked_attempt(venv, Path(attempt_path))
        download_root = layout.model_downloads

    def is_cancelled() -> bool:
        return attempt is not None and interrupted(attempt)

    phase("verifying or acquiring the official local mood models")
    # 0.8.59's MP3C-PROGRESS lines on stderr, and (0.8.60) the setup attempt's progress file.
    printed = progress_reporter()
    recorded = report_progress(attempt) if attempt is not None else None

    def progress(done: int, total: int, sent: int, seconds: float) -> None:
        printed(done, total, "Mood models")
        if recorded is not None:
            recorded(done, total, sent, seconds)

    try:
        mode = install_models(
            folder,
            offline=payload.get("offline") is True,
            reuse=Path(reuse) / MODELS_DIRECTORY if isinstance(reuse, str) else None,
            download_root=download_root,
            is_cancelled=is_cancelled if attempt is not None else None,
            progress=progress,
            retention_days=_download_retention({})["days"] if attempt is not None else None,
        )
    except ProviderHttpError as error:
        if error.failure_kind == "cancelled" and is_cancelled():
            if download_root is not None:
                preview = inspect_saved_download(download_root, mood_assets(), retention_days=None)
                return {"interrupted": True, "saved": preview.saved, "total": preview.total}
            return {"interrupted": True}
        raise ValueError("The official Mood model download did not finish.") from error
    except ProviderResponseError as error:
        raise ValueError("The official Mood model response failed verification.") from error
    return {"verified": True, "transfer": mode}


COMMANDS: Final[dict[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
    "status": _status,
    "db-check": _db_check,
    "clear-validation-restart": _clear_validation_restart,
    "settings-get": _settings_get,
    "apply-settings": _apply_settings,
    "ai-apps": _ai_apps,
    "store-credential": _store_credential,
    "credential-exists": _credential_exists,
    "delete-credential": _delete_credential,
    "qt-check": _qt_check,
    "speech-check": _speech_check,
    "speech-download": _speech_download,
    "mood-models": _mood_models,
    "installer-download-retention": _download_retention,
}


def _data_families() -> tuple[Path, Path]:
    from beatneat.platform_paths import platform_data_families

    legacy, current = platform_data_families()
    return legacy.data_dir, current.data_dir


def _invoke(command: str, payload: dict[str, Any]) -> dict[str, Any]:
    writers = {"db-check", "clear-validation-restart", "apply-settings", "ai-apps"}
    readers = {"status", "settings-get", "installer-download-retention", "mood-models"}
    if command in writers or command in readers:
        with library_reader(*_data_families(), create=command in writers):
            return COMMANDS[command](payload)
    return COMMANDS[command](payload)


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1 or arguments[0] not in COMMANDS:
        print(f"usage: bridge {{{','.join(COMMANDS)}}}", file=sys.stderr)
        return 2
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    try:
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise ValueError("the bridge's input must be a JSON object")
        sent_at = payload.pop("sent_at", None)
        started_after = (
            round(time.time() - float(sent_at), 2) if isinstance(sent_at, (int, float)) else None
        )
        phase(
            f"{arguments[0]} started"
            + (f" ({started_after} s after it was asked)" if started_after is not None else "")
        )
        result = _invoke(arguments[0], payload)
        if started_after is not None:
            result = {**result, "started_after": started_after}
    except Exception as exc:  # reported to the installer, which decides
        message = str(exc).strip() or type(exc).__name__
        print(MARKER + json.dumps({"ok": False, "error": f"{type(exc).__name__}: {message}"}))
        return 1
    print(MARKER + json.dumps({"ok": True, **result}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
