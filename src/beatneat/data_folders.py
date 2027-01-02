"""The shared data-folder decision for BeatNeat and setup, before third-party imports.

Only the two-folder case needs SQLite, and only until a choice has been recorded.
A choice never moves a file, merges libraries or authorizes a database update.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import AbstractContextManager, closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.file_locations import (
    DAMAGED_LIBRARY_HELP,
    _directory,
    _verify_open,
    location_lock,
    read_library_choice,
)
from beatneat.file_locations import DataFolderStartupError as DataFolderStartupError
from beatneat.file_locations import ensure_folder_location as ensure_folder_location
from beatneat.file_locations import verify_file_location as verify_file_location

if TYPE_CHECKING:
    import sqlite3

_DATABASE = "inventory.sqlite3"
_SIDECARS = ("-wal", "-shm", "-journal")


@dataclass(frozen=True, slots=True)
class FolderChoice:
    path: Path
    notice: str = ""
    blocked_old_name: bool = False
    automatic: str = ""


@dataclass(frozen=True, slots=True)
class FolderSummary:
    path: Path
    songs: int
    last_change: str
    reason: str = ""


class FolderChoiceRequired(DataFolderStartupError):
    def __init__(self, legacy: FolderSummary, current: FolderSummary) -> None:
        self.legacy = legacy
        self.current = current
        problem = next((item for item in (legacy, current) if item.reason), None)
        if problem:
            super().__init__(f"BeatNeat cannot open {problem.path}. {problem.reason}")
        else:
            super().__init__(
                f"Both folders contain music or changes ({legacy.path} and {current.path}) "
                "— Open BeatNeat once to choose."
            )


def permission_note(database: Path) -> Path:
    """The file beside a database that names the permissions that count in it now.

    It is not part of a backup. Whoever puts another database in this place takes it away first:
    that database can name permissions that the person took back since. Then BeatNeat asks again.
    """

    return database.with_name(f"{database.name}-permissions.json")


def ensure_data_folder(path: Path) -> None:
    """Check existing database files as well as an exclusive new neighbor."""
    for suffix in ("", *_SIDECARS):
        verify_file_location(path / (_DATABASE + suffix))
    ensure_folder_location(path)


def choice_file(legacy: Path, current: Path) -> Path:
    try:
        parent = Path(os.path.commonpath((legacy, current)))
    except ValueError as exc:
        raise DataFolderStartupError("The data folders need a shared parent.") from exc
    if (
        not parent.is_absolute()
        or parent in (legacy, current, parent.parent)
        or ".." in legacy.parts
        or ".." in current.parts
    ):
        raise DataFolderStartupError("The data folders need two different locations.")
    return parent / f".beatneat-{current.name}-data-folder"


def _history_notice(selected: Path, other: Path) -> str:
    return (
        f"BeatNeat opened {selected} because it contains your songs or earlier changes. "
        f"The other folder at {other} was left untouched."
    )


def _remembered(legacy: Path, current: Path) -> FolderChoice | None:
    answer = read_library_choice(choice_file(legacy, current), legacy, current)
    if answer is None:
        return None
    selected, reason, _ = answer
    if not _directory(selected):
        raise DataFolderStartupError(
            f"The saved library folder is missing at {selected}. "
            "Restore the folder before opening BeatNeat."
        )
    other = current if selected == legacy else legacy
    notice = _history_notice(selected, other) if reason == "one_history" else ""
    return FolderChoice(selected, notice, automatic=reason)


def remember_data_folder(legacy: Path, current: Path, selected: Path, *, reason: str = "") -> None:
    """Publish one choice, never an arbitrary path or message. A competing choice wins intact."""
    if selected not in (legacy, current) or not _directory(selected):
        raise DataFolderStartupError(f"The selected library folder is unavailable at {selected}.")
    path = choice_file(legacy, current)
    previous = _remembered(legacy, current)
    if previous is None:
        _old_name_is_blocked(legacy, current)
        payload = b"legacy" if selected == legacy else b"current"
        if reason:
            if reason not in {"one_history", "one_settings"}:
                raise DataFolderStartupError("Unknown library choice reason.")
            payload += b":" + reason.encode("ascii") + b":" + os.urandom(16).hex().encode("ascii")
        _publish_choice(path, payload)
        previous = _remembered(legacy, current)
    if previous is None or previous.path != selected:
        raise DataFolderStartupError("Another start chose a different library. Reopen BeatNeat.")


@contextmanager
def _staged_file(path: Path, payload: bytes) -> Iterator[Path]:
    """Flush a private neighbor before publishing. Only clean up the file we created."""
    stage = path.with_name(f".beatneat-choice-{os.urandom(16).hex()}")
    identity = None
    try:
        fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            identity = os.fstat(fd)
            _verify_open(fd, stage)
            stream.write(payload)
            stream.flush()
            os.fsync(fd)
        if not os.path.samestat(identity, stage.lstat()):
            raise DataFolderStartupError("A file recording the library location changed.")
        yield stage
    finally:
        with suppress(OSError):
            if identity is not None and os.path.samestat(identity, stage.lstat()):
                stage.unlink()


def _publish_choice(path: Path, payload: bytes) -> None:
    try:
        with _staged_file(path, payload) as stage:
            try:
                if os.name == "nt":
                    stage.rename(path)  # On Windows this refuses an existing name.
                else:
                    os.link(stage, path)
            except FileExistsError:
                pass  # Only an identical concurrent choice is acceptable below.
    except OSError as exc:
        raise DataFolderStartupError(f"BeatNeat cannot save the library choice at {path}.") from exc


def moved_library(legacy: Path, current: Path, *, returned: bool = False) -> bool:
    """Recognize the future mover's identity. Never follow a path supplied by the file."""
    import json

    marker = current / ".beatneat-library.json"
    try:
        info = marker.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4096 or info.st_nlink != 1:
            return False
        with marker.open("rb") as stream:
            _verify_open(stream.fileno(), marker)
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return False
            document = json.loads(stream.read(4097))
        if not isinstance(document, dict):
            return False
        identifier = document.get("id")
        if not (
            type(document.get("schema")) is int
            and document["schema"] == 1
            and document.get("former_family") == "legacy"
            and document.get("version") == current.name == legacy.name
            and isinstance(identifier, str)
            and len(identifier) == 32
            and all(char in "0123456789abcdef" for char in identifier)
        ):
            return False
        if returned:
            proof = current / ".beatneat-moved-back"
            info = proof.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != 32:
                return False
            with proof.open("rb") as stream:
                _verify_open(stream.fileno(), proof)
                if not os.path.samestat(info, os.fstat(stream.fileno())) or (
                    stream.read(33) != identifier.encode("ascii")
                ):
                    return False
        database = current / _DATABASE
        info = database.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size < 100:
            return False
        with database.open("rb") as stream:
            _verify_open(stream.fileno(), database)
            if not (
                os.path.samestat(info, os.fstat(stream.fileno()))
                and stream.read(16) == b"SQLite format 3\x00"
            ):
                return False
        try:
            old = legacy.lstat()
        except FileNotFoundError:
            return True
        if stat.S_ISREG(old.st_mode):
            return True
        if not stat.S_ISDIR(old.st_mode) or getattr(legacy, "is_junction", lambda: False)():
            return False
        # An older program could have made an empty database in the gap between
        # the future mover's two renames. A saved preference alone proves nothing.
        observed = _observe(legacy)
        return observed.database and not observed.history and not observed.summary.reason
    except (OSError, ValueError, RecursionError, DataFolderStartupError):
        # An unreadable identity is never evidence of a move.
        return False


def move_notice(current: Path) -> bytes:
    """One exact, non-executable file for both the move and crash recovery."""
    return (
        f"Your library has moved to {current}. Start BeatNeat.\n"
        "Do not delete this file. An earlier version could start an empty "
        "library here.\n"
    ).encode()


def exact_notice(path: Path, current: Path) -> bool:
    expected = move_notice(current)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != len(expected):
        return False
    with path.open("rb") as stream:
        _verify_open(stream.fileno(), path)
        return os.path.samestat(info, os.fstat(stream.fileno())) and (
            stream.read(len(expected) + 1) == expected
        )


def _finish_exchange(legacy: Path, current: Path) -> None:
    """A Linux exchange may stop just before moving out or just after moving back.

    Only set aside the prepared text at the new name if the original library is
    verifiably in its old place. Never resume a move on somebody's behalf.
    """
    try:
        if (
            not exact_notice(current, current)
            or legacy.is_junction()
            or not moved_library(current, legacy)
        ):
            return
        from beatneat.installer.mood_models import publish_directory

        kept = current.with_name(f".beatneat-returned-{os.urandom(16).hex()}")
        publish_directory(current, kept)
        if exact_notice(kept, current):
            kept.unlink()
    except FileNotFoundError:
        # No prepared text, or another reader already put it aside.
        return


def _close_old_name(legacy: Path, current: Path) -> None:
    """Close a crash gap at a proven moved library. Never replace anything at either name."""
    try:
        try:
            found = legacy.lstat()
        except FileNotFoundError:
            pass
        else:
            if stat.S_ISDIR(found.st_mode):
                _finish_exchange(legacy, current)
            return
        if not moved_library(legacy, current):
            return
        ensure_data_folder(current)
        ensure_folder_location(legacy.parent)
        from beatneat.installer.mood_models import publish_directory

        # A reader can itself stop or run out of space here. A short write at
        # the final name would permanently prevent a verified Move back.
        with _staged_file(legacy, move_notice(current)) as stage:
            if not exact_notice(stage, current):
                raise DataFolderStartupError("BeatNeat could not verify the new location note.")
            try:
                publish_directory(stage, legacy)
            except FileExistsError:
                # Another reader closed the gap or an old launcher recreated its folder.
                # The normal selector still inspects both histories in the latter case.
                return
            verify_file_location(legacy)
    except (OSError, ValueError, AttributeError) as exc:
        raise DataFolderStartupError(
            f"BeatNeat could not protect the original library location at {legacy}."
        ) from exc


def _old_name_is_blocked(legacy: Path, current: Path) -> bool:
    """A future installer can leave a plain file at the old name to prevent re-creation.

    Never interpret its contents as a path. Without the existing new database this is an
    interrupted transition, not a fresh installation.
    """
    try:
        try:
            info = legacy.lstat()
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(info.st_mode):
            return False
        verify_file_location(legacy)
        database = current / _DATABASE
        existing = database.lstat()
        if stat.S_ISREG(existing.st_mode) and existing.st_size:
            verify_file_location(database)
            return True
    except OSError as exc:
        raise DataFolderStartupError(
            f"BeatNeat could not verify the library folders at {legacy} and {current}."
        ) from exc
    raise DataFolderStartupError(
        f"The old folder is blocked and no database was found at {current}."
    )


def choose_data_folder(
    legacy: Path, current: Path, *, desktop: bool = False, remember: bool = True
) -> FolderChoice:
    """The existing folder wins. Only two coexisting libraries need a stored choice."""
    if _old_name_is_blocked(legacy, current):
        return FolderChoice(current, blocked_old_name=True)
    has_legacy, has_current = _directory(legacy), _directory(current)
    if not has_legacy:
        return FolderChoice(current)
    if not has_current:
        return FolderChoice(legacy)
    saved = _remembered(legacy, current)
    if saved is not None:
        return saved
    old = _observe(legacy)
    new = _observe(current)
    if old.summary.reason or new.summary.reason or (old.history and new.history):
        raise FolderChoiceRequired(old.summary, new.summary)
    if old.history or new.history:
        selected, other = (legacy, current) if old.history else (current, legacy)
        reason = "one_history"
        notice = _history_notice(selected, other)
    elif old.settings != _NO_DATE and new.settings != _NO_DATE:
        if desktop:
            raise FolderChoiceRequired(old.summary, new.summary)
        return FolderChoice(current)
    else:
        # A single set of settings wins. With neither, publish the same automatic
        # form for the default so older playback clients can follow this choice
        # and Home can still notice songs added to the other library later.
        selected = legacy if old.settings != _NO_DATE else current
        reason = "one_settings"
        notice = ""
    if remember:
        remember_data_folder(legacy, current, selected, reason=reason)
    return FolderChoice(selected, notice, automatic=reason)


def inspect_data_folder(legacy: Path, current: Path) -> FolderChoice:
    """Report the family a launch would use without publishing an automatic choice."""
    return choose_data_folder(legacy, current, remember=False)


# Only file and decision journals count. A created schema, automatic jobs, cache entries,
# activity logs and the database identity inserted into app_settings do not.
_JOURNALS = {
    "mutation_journal": "updated_at",
    "inventory_path_history": "recorded_at",
    "review_decisions": "decided_at",
    "reviewer_decisions": "decided_at",
    **{
        table: "occurred_at"
        for table in (
            "approval_restore_events",
            "artist_image_events",
            "artist_name_events",
            "artwork_transaction_events",
            "audio_repair_events",
            "bulk_file_transaction_events",
            "companion_creation_events",
            "duplicate_recovery_events",
            "duplicate_user_data_events",
            "file_transaction_events",
            "filename_rename_events",
            "format_conversion_events",
            "lossless_conversion_events",
            "mp2_container_events",
            "plex_nfo_events",
            "rename_user_data_events",
            "reviewer_decision_events",
            "riff_mp3_repair_events",
        )
    },
}
_NO_DATE = datetime.min.replace(tzinfo=UTC)
_RETRIES = 10


@dataclass(frozen=True, slots=True)
class _Observation:
    summary: FolderSummary
    history: bool = False
    settings: datetime = _NO_DATE
    database: bool = False


def _date(value: object) -> datetime:
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value, UTC)
    if not isinstance(value, str):
        return _NO_DATE
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)


def _read(db: sqlite3.Connection, folder: Path) -> _Observation:
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("BEGIN")
    tables = {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND sql NOT LIKE 'CREATE VIRTUAL%'"
        )
    }
    if "inventory_records" not in tables:
        raise ValueError("Unknown database")
    if "alembic_version" in tables:
        revisions = db.execute("SELECT version_num FROM alembic_version LIMIT 2").fetchall()
        if len(revisions) != 1:
            raise ValueError("Unknown schema")
        revision = revisions[0][0]
        versions = Path(__file__).with_name("db") / "migrations" / "versions"
        if (
            not isinstance(revision, str)
            or not revision.replace("_", "").isalnum()
            or not (versions / f"{revision}.py").is_file()
        ):
            raise ValueError("Unknown schema")
    songs, discovered = db.execute(
        "SELECT count(*), max(discovered_at) FROM inventory_records"
    ).fetchone()
    last = _date(discovered)
    history = bool(songs)
    for table, column in _JOURNALS.items():
        if table in tables:
            # Both identifiers are fixed above, never supplied by the database.
            row = db.execute(
                f"SELECT count(*), max({column}) FROM {table}"  # nosec B608
            ).fetchone()
            if row[0]:
                history = True
                last = max(last, _date(row[1]))
    settings = _NO_DATE
    if not history and "app_settings" in tables:
        row = db.execute(
            "SELECT updated_at FROM app_settings WHERE key='user-settings-v1'"
        ).fetchone()
        if row is not None:
            settings = _date(row[0])
            last = settings
    when = last.strftime("%Y-%m-%d %H:%M:%S UTC") if last != _NO_DATE else "Unknown"
    return _Observation(FolderSummary(folder, songs, when), history, settings, database=True)


class _Busy(Exception):
    pass


class _PendingRollback(Exception):
    pass


def _snapshot(folder: Path) -> tuple[int, int, int, int] | None:
    """Do not let an immutable read mistake a stale main file for an empty library."""
    result = None
    for suffix in ("", *_SIDECARS):
        path = folder / (_DATABASE + suffix)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Not a regular database")
        verify_file_location(path)
        if not suffix:
            result = info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
        elif result is None:
            raise _Busy
        elif suffix == "-journal" and info.st_size:
            raise _PendingRollback
    return result


def _observe(folder: Path) -> _Observation:
    import sqlite3
    import time

    path = folder / _DATABASE
    reason = "The library changed during the check. Try again."
    for attempt in range(_RETRIES + 1):
        if attempt:
            time.sleep(0.2)
        try:
            initial = _snapshot(folder)
            if initial is None:
                return _Observation(FolderSummary(folder, 0, "No changes"))
            # Normal read-only access sees committed WAL frames, even when SQLite must
            # rebuild a lost shared-memory index. Never treat a live WAL as immutable.
            with path.open("rb") as stream:
                header = stream.read(20)
            uri = path.as_uri()
            if uri.startswith("file://") and not uri.startswith("file:///"):
                uri = "file:////" + uri[7:]  # UNC path with an empty URI authority.
            uri += "?mode=ro"
            if header[18:20] == b"\x02\x02" and not any(
                path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-journal")
            ):
                uri += "&immutable=1"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
                observed = _read(db, folder)
            if _snapshot(folder) == initial:
                return observed
        except _PendingRollback:
            reason = (
                "This library has pending changes. Open it in the program that last "
                "used it, close that program normally and try again."
            )
            break
        except _Busy:
            continue
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                reason = "Another program holds this library. Close it and try again."
                continue
            reason = f"The library could not be read. {DAMAGED_LIBRARY_HELP}"
            break
        except (sqlite3.Error, ValueError, OSError, OverflowError):
            reason = f"The library is unreadable or has an unknown format. {DAMAGED_LIBRARY_HELP}"
            break
    return _Observation(FolderSummary(folder, -1, "Unknown", reason))


@contextmanager
def _library_lock(
    legacy: Path, current: Path, *, exclusive: bool, create: bool = True
) -> Iterator[None]:
    lock = choice_file(legacy, current).with_suffix(".lock")
    with location_lock(lock, exclusive=exclusive, create=create):
        if not exclusive and create:
            _close_old_name(legacy, current)
        yield


def library_reader(
    legacy: Path, current: Path, *, create: bool = True
) -> AbstractContextManager[None]:
    """Admit concurrent readers. This lock grants no authority to write the library."""
    return _library_lock(legacy, current, exclusive=False, create=create)
