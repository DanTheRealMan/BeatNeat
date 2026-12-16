"""Platform path identity, without importing settings, providers or database code."""

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import PlatformDirs

from beatneat import DATA_FOLDER_NAME, __version__
from beatneat.data_folders import DataFolderStartupError as DataFolderStartupError
from beatneat.data_folders import choose_data_folder, moved_library

APP_AUTHOR = "DanTheRealMan"
PATH_VERSION = f"v{__version__.split('.')[0]}"
DATABASE_FILE_NAME = "inventory.sqlite3"
_LEGACY_APPLICATION = DATA_FOLDER_NAME
_BEATNEAT_APPLICATION = "BeatNeat"
# Launchers must be switched together before allowing this data move.
DATA_CUTOVER_ENABLED = False
_ADMITTED_PATHS: "AppPaths | None" = None
_HAS_RETAINED_ROOT = False
_BLOCKED_OLD_NAME = False
_EMPTY_LEGACY = False
_AUTOMATIC_FOLDERS: tuple[Path, Path] | None = None
_MOVED_ROOTS: tuple[Path, Path] | None = None


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Versioned locations for user data, cache, logs and the inventory database."""

    data_dir: Path
    cache_dir: Path
    log_dir: Path
    database_path: Path

    @classmethod
    def _from_dirs(cls, dirs: PlatformDirs) -> "AppPaths":
        data_dir = Path(dirs.user_data_dir)
        return cls(
            data_dir,
            Path(dirs.user_cache_dir),
            Path(dirs.user_log_dir),
            data_dir / DATABASE_FILE_NAME,
        )

    @classmethod
    def from_platform(cls) -> "AppPaths":
        """Return OS-appropriate paths without creating directories."""
        if _ADMITTED_PATHS is not None:
            return _ADMITTED_PATHS
        legacy, current = platform_data_families()
        selected = choose_data_folder(legacy.data_dir, current.data_dir, remember=False)
        return legacy if selected.path == legacy.data_dir else current

    @classmethod
    def from_base(cls, base: Path) -> "AppPaths":
        """Return deterministic test paths without touching the filesystem."""
        root = base / APP_AUTHOR / _LEGACY_APPLICATION / PATH_VERSION
        return cls(
            root / "data",
            root / "cache",
            root / "logs",
            root / "data" / DATABASE_FILE_NAME,
        )


def _platform_dirs() -> PlatformDirs:
    return PlatformDirs(_LEGACY_APPLICATION, APP_AUTHOR, version=PATH_VERSION)


def platform_data_families() -> tuple[AppPaths, AppPaths]:
    """Return the legacy and BeatNeat layouts, in that order, without opening either."""
    return (
        AppPaths._from_dirs(_platform_dirs()),
        AppPaths._from_dirs(PlatformDirs(_BEATNEAT_APPLICATION, APP_AUTHOR, version=PATH_VERSION)),
    )


def admit_platform_paths(
    paths: AppPaths, *, retained_root: bool, blocked_old_name: bool = False, automatic: bool = False
) -> None:
    """Bind all later path reads in this launch to the same admitted family."""
    global _ADMITTED_PATHS, _HAS_RETAINED_ROOT, _MOVED_ROOTS, _BLOCKED_OLD_NAME, _EMPTY_LEGACY
    global _AUTOMATIC_FOLDERS
    if _ADMITTED_PATHS is not None and paths != _ADMITTED_PATHS:
        raise DataFolderStartupError("The selected data folder changed during startup.")
    old, new = platform_data_families()
    _MOVED_ROOTS = None
    _EMPTY_LEGACY = False
    existing_directory = paths == new and old.data_dir.is_dir()
    if paths == new and moved_library(old.data_dir, new.data_dir):
        _MOVED_ROOTS = old.data_dir, new.data_dir
        _EMPTY_LEGACY = existing_directory
    elif (
        paths == old
        and not os.path.lexists(new.data_dir)
        and moved_library(new.data_dir, old.data_dir, returned=True)
    ):
        # After Move back, later receipts can still name the new folder. A
        # second library at that name must never be redirected into this one.
        _MOVED_ROOTS = new.data_dir, old.data_dir
    _ADMITTED_PATHS = paths
    _HAS_RETAINED_ROOT = retained_root
    _BLOCKED_OLD_NAME = blocked_old_name
    _AUTOMATIC_FOLDERS = (old.data_dir, new.data_dir) if automatic else None


def automatic_folders() -> tuple[Path, Path] | None:
    """Only a desktop admitted on an automatic choice has another library to inspect."""
    if _ADMITTED_PATHS is None:
        return None
    return _AUTOMATIC_FOLDERS


def library_location_notice(*, reported_by_server: bool = False) -> str:
    """Explain the protective file without reading its text or publishing local paths."""
    if _BLOCKED_OLD_NAME or reported_by_server:
        return (
            "Your library is in the BeatNeat folder, and a file at the old location "
            "keeps earlier versions from starting an empty library."
        )
    return ""


def retained_legacy_data_root() -> bool:
    return DATA_CUTOVER_ENABLED and _HAS_RETAINED_ROOT


def has_admitted_paths() -> bool:
    return _ADMITTED_PATHS is not None


def platform_data_dir() -> Path:
    return AppPaths.from_platform().data_dir


def platform_cache_dir() -> Path:
    """Return the folder where the start-up window reads the last start's timings."""
    return AppPaths.from_platform().cache_dir


def platform_database_path() -> Path:
    return AppPaths.from_platform().database_path


def managed_path(value: Path) -> Path:
    """Translate a recorded application path only in a proven, admitted moved library."""
    if _ADMITTED_PATHS is None or _MOVED_ROOTS is None or not value.is_absolute():
        return value
    former, active = _MOVED_ROOTS
    if _ADMITTED_PATHS.data_dir != active or ".." in value.parts:
        return value
    try:
        relative = value.relative_to(former)
    except ValueError:
        return value
    # Never reinterpret a live second library or follow a link into another tree.
    try:
        if (former.is_dir() and not _EMPTY_LEGACY) or former.is_symlink() or former.is_junction():
            return value
        candidate = active
        for part in relative.parts:
            candidate /= part
            if candidate.is_symlink() or candidate.is_junction():
                return value
        return candidate
    except OSError:
        return value
