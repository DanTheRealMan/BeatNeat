"""Remove plugin sandbox: the AppContainer profiles and the runtime folder the app made.

On Windows each plugin's first start creates an AppContainer profile of its own
(``MP3Cleaner.PluginHost.<16 hex digits>``, and ``MP3Cleaner.PluginHost`` for the plugin host's
own checks) and the first plugin start a runtime folder, ``<data folder>/plugins/host``: a copy
of Python and the plugin host that the AppContainers may read. Settings > Plugins > Installed
plugins > **Remove plugin sandbox…**, ``system.plugins.sandbox.preview`` and
``system.plugins.sandbox.remove``, and the installer's uninstall remove exactly these:

* :func:`inventory` lists them (read-only): every registered profile named
  :data:`PROFILE_PREFIX` or ``PROFILE_PREFIX.<anything>``, never another program's, and the
  runtime folder with its size;
* :func:`preview` says so in plain words, with a ``confirmation_id`` (the SHA-256 of what it
  listed);
* :func:`remove` removes them when the confirmation is the preview's (an uninstaller passes
  ``confirmation_id=None``) and says what it removed and what it could not.

Nothing else changes: installed plugins, their permissions, the plugin folder and the database
stay as they are, and the next plugin start makes its profile and the runtime folder again.
Linux and macOS have no profiles; there only a runtime folder, if one exists, is removed.

The tests replace :data:`PROFILE_PREFIX` with a namespace of their own (``tests/conftest.py``),
so a test never removes a profile the app made on the computer running it.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

# The profiles' name prefix (``plugin_sandbox_windows.PROFILE_NAME``); tests replace it.
PROFILE_PREFIX: str = "MP3Cleaner.PluginHost"
RUNTIME_PARTS: Final = ("plugins", "host")
REMOVE_ATTEMPTS: Final = 8


class SandboxRemovalRefused(ValueError):
    """A removal this host will not make, in plain words."""


def runtime_folder(data_dir: Path) -> Path:
    """The plugin-host runtime folder beneath the data folder ``data_dir``."""

    return data_dir.joinpath(*RUNTIME_PARTS)


def _ours(name: str, prefix: str) -> bool:
    # Windows keeps a profile's name (its moniker) in lower case.
    name, prefix = name.casefold(), prefix.casefold()
    return name == prefix or name.startswith(prefix + ".")


def _profiles(prefix: str, platform: str) -> tuple[str, ...]:
    if platform != "win32" or sys.platform != "win32":
        return ()
    from beatneat.application import plugin_sandbox_windows as windows

    return tuple(sorted(name for name in windows.registered_profiles() if _ours(name, prefix)))


def profiles(*, prefix: str | None = None, platform: str | None = None) -> tuple[str, ...]:
    """The plugin AppContainer profiles registered for this user (none off Windows)."""

    return _profiles(prefix or PROFILE_PREFIX, platform or sys.platform)


def _size(folder: Path) -> int:
    total = 0
    for root, _folders, files in os.walk(folder):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                continue
    return total


@dataclass(frozen=True, slots=True)
class SandboxInventory:
    """What Remove plugin sandbox would remove."""

    platform: str
    profiles: tuple[str, ...]
    runtime_folder: Path
    runtime_exists: bool
    runtime_bytes: int

    @property
    def empty(self) -> bool:
        return not self.profiles and not self.runtime_exists

    @property
    def confirmation_id(self) -> str:
        binding = {
            "profiles": list(self.profiles),
            "runtime_folder": str(self.runtime_folder),
            "runtime_exists": self.runtime_exists,
        }
        text = json.dumps(binding, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(f"plugin-sandbox\n{text}".encode()).hexdigest()

    def document(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "profiles": list(self.profiles),
            "runtime_folder": str(self.runtime_folder),
            "runtime_exists": self.runtime_exists,
            "runtime_bytes": self.runtime_bytes,
        }


def _checked(folder: Path) -> Path:
    if tuple(folder.parts[-2:]) != RUNTIME_PARTS:
        raise SandboxRemovalRefused(
            "Only the data folder's plugins\\host folder is the plugin sandbox's runtime folder."
        )
    return folder


def inventory(
    folder: Path, *, prefix: str | None = None, platform: str | None = None
) -> SandboxInventory:
    """The plugin profiles registered for this user and the runtime folder ``folder``."""

    folder = _checked(folder)
    system = platform or sys.platform
    exists = folder.is_dir()
    return SandboxInventory(
        platform=system,
        profiles=_profiles(prefix or PROFILE_PREFIX, system),
        runtime_folder=folder,
        runtime_exists=exists,
        runtime_bytes=_size(folder) if exists else 0,
    )


def _megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):,.1f} MB"


def _profiles_text(count: int) -> str:
    return f"{count} plugin sandbox profile{'' if count == 1 else 's'}"


def summary(found: SandboxInventory) -> str:
    """What removing ``found`` does, in plain words."""

    if found.empty:
        return "There is no plugin sandbox to remove: no plugin has started on this computer."
    parts = []
    if found.profiles:
        parts.append(f"{_profiles_text(len(found.profiles))} (Windows AppContainer profiles)")
    if found.runtime_exists:
        parts.append(
            f"the plugin-host runtime folder {found.runtime_folder} "
            f"({_megabytes(found.runtime_bytes)})"
        )
    return (
        "Removes "
        + " and ".join(parts)
        + ". Installed plugins, their permissions and your library do not change; the next "
        "plugin start makes them again."
    )


def preview(
    folder: Path, *, prefix: str | None = None, platform: str | None = None
) -> dict[str, Any]:
    """``system.plugins.sandbox.preview``: what Remove plugin sandbox would remove."""

    found = inventory(folder, prefix=prefix, platform=platform)
    return {
        **found.document(),
        "empty": found.empty,
        "summary": summary(found),
        "confirmation_id": found.confirmation_id,
        "media_changed": False,
    }


def _writable(function: Callable[..., Any], path: str, _error: BaseException) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        return
    function(path)


def remove_tree(folder: Path) -> str | None:
    """Delete ``folder`` (read-only files too, a few tries while a file is still in use); the
    reason when it could not be deleted."""

    reason: str | None = None
    for attempt in range(REMOVE_ATTEMPTS):
        if not folder.exists():
            return None
        try:
            shutil.rmtree(folder, onexc=_writable)
        except OSError as exc:
            reason = exc.strerror or type(exc).__name__
        if not folder.exists():
            return None
        time.sleep(0.25 * (attempt + 1))
    return reason or "a file in it is still in use"


def _delete_profile(name: str) -> bool:
    from beatneat.application import plugin_sandbox_windows as windows

    return bool(windows.delete_profile(name))


def remove(
    folder: Path,
    *,
    confirmation_id: str | None,
    prefix: str | None = None,
    platform: str | None = None,
) -> dict[str, Any]:
    """``system.plugins.sandbox.remove``: remove what the preview listed (an uninstaller passes
    ``confirmation_id=None`` and removes what there is)."""

    found = inventory(folder, prefix=prefix, platform=platform)
    if confirmation_id is not None and confirmation_id != found.confirmation_id:
        raise SandboxRemovalRefused(
            "The plugin sandbox changed since the preview (a plugin started, or something was "
            "removed). Preview again."
        )
    removed: list[str] = []
    failed: list[str] = []
    for name in found.profiles:
        try:
            deleted = _delete_profile(name)
        except OSError:
            deleted = False
        (removed if deleted else failed).append(name)
    runtime_error = remove_tree(found.runtime_folder) if found.runtime_exists else None
    runtime_removed = found.runtime_exists and runtime_error is None
    parts = []
    if removed:
        parts.append(_profiles_text(len(removed)))
    if runtime_removed:
        parts.append(
            f"the runtime folder {found.runtime_folder} ({_megabytes(found.runtime_bytes)})"
        )
    message = ("Removed " + " and ".join(parts) + ".") if parts else "There was nothing to remove."
    if failed:
        message += f" {_profiles_text(len(failed))} could not be removed: {', '.join(failed)}."
    if runtime_error is not None:
        message += (
            f" The runtime folder could not be removed ({runtime_error}); close BeatNeat's "
            "other windows and servers and try again."
        )
    return {
        "removed": not failed and runtime_error is None,
        "removed_profiles": removed,
        "failed_profiles": failed,
        "runtime_folder": str(found.runtime_folder),
        "runtime_removed": runtime_removed,
        "runtime_bytes": found.runtime_bytes if runtime_removed else 0,
        "runtime_error": runtime_error,
        "message": message,
        "media_changed": False,
    }


__all__ = [
    "PROFILE_PREFIX",
    "SandboxInventory",
    "SandboxRemovalRefused",
    "inventory",
    "preview",
    "profiles",
    "remove",
    "remove_tree",
    "runtime_folder",
    "summary",
]
