"""Keep the bundled SQLite package current in releases (0.7.95).

SQLite is updated as needed, whenever a new version comes out. A source or
uv installation updates the bundled SQLite (``pysqlite3``) by itself (application/sqlite_updates);
a packaged Windows installer cannot, so the release process picks up the newest package:

* ``--check``: compare ``uv.lock``'s ``pysqlite3`` with the newest release on PyPI that has a
  wheel for the Windows installer (CPython 3.12, ``win_amd64``) and the Linux CI runners
  (``manylinux`` x86_64); exit 1 when the lock is behind (``--warn-only``: print a GitHub
  Actions warning and exit 0; CI's quality job runs it that way).
* ``--upgrade``: ``uv lock --upgrade-package pysqlite3`` (and ``uv sync --frozen --all-groups``
  with ``--sync``); ``scripts/build_windows.py`` runs it before PyInstaller, so every installer
  carries the newest bundled SQLite (``--keep-sqlite-package`` there skips it).

0.8.37 (part LA): the sync keeps the speech add-on. ``uv sync`` installs only the extras it is
given and removes the others, so a computer with the add-on (``uv sync --frozen --extra speech``)
lost it at every installer build. ``--sync`` now adds ``--extra speech`` when this environment has
the add-on (``faster_whisper`` can be imported), and leaves it out otherwise.

Usage: ``uv run python scripts/check_sqlite_package.py --check [--warn-only]`` or
``uv run python scripts/check_sqlite_package.py --upgrade [--sync]``.
"""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess  # nosec B404 # runs uv with fixed arguments
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from beatneat.application.sqlite_updates import (  # noqa: E402
    PackageRelease,
    SqliteReleaseChecker,
    SqliteUpdateError,
    platform_accepts,
)
from beatneat.db.sqlite_library import BUNDLED_DISTRIBUTION, parse_version  # noqa: E402

RELEASE_PYTHON = "cp312"
# 0.8.37 (part LA): the optional extra a sync must keep when it is installed (pyproject.toml).
SPEECH_EXTRA = "speech"
SPEECH_MODULE = "faster_whisper"


def speech_add_on_installed() -> bool:
    """Whether this environment has the speech add-on (its module can be found)."""

    return importlib.util.find_spec(SPEECH_MODULE) is not None


def sync_command(uv: str, *, keep_speech: bool) -> list[str]:
    """The ``uv sync`` that refreshes the environment and keeps the speech add-on if present."""

    command = [uv, "sync", "--frozen", "--all-groups"]
    if keep_speech:
        command += ["--extra", SPEECH_EXTRA]
    return command


def release_platforms(tag: str) -> bool:
    """A wheel for the Windows installer or the Linux CI runners."""

    return platform_accepts(tag, system="win32", machine="AMD64") or platform_accepts(
        tag, system="linux", machine="x86_64", glibc="2.35"
    )


def windows_platform(tag: str) -> bool:
    return platform_accepts(tag, system="win32", machine="AMD64")


def locked_version(lock_text: str) -> str | None:
    """The ``pysqlite3`` version ``uv.lock`` pins (``None`` when it pins none)."""

    document = tomllib.loads(lock_text)
    for package in document.get("package", []):
        if isinstance(package, dict) and package.get("name") == BUNDLED_DISTRIBUTION:
            version = package.get("version")
            return version if isinstance(version, str) else None
    return None


def verdict(locked: str | None, release: PackageRelease) -> tuple[bool, str]:
    """(current, message) for the lock against the newest release with a Windows wheel."""

    newest = release.installable_version
    if newest is None:
        return True, f"PyPI lists no {BUNDLED_DISTRIBUTION} release with a Windows wheel."
    if locked is None:
        return False, f"uv.lock pins no {BUNDLED_DISTRIBUTION}; the newest is {newest}."
    if (parse_version(locked) or ()) >= (parse_version(newest) or ()):
        return True, f"uv.lock pins {BUNDLED_DISTRIBUTION} {locked}, the newest release ({newest})."
    return False, (
        f"uv.lock pins {BUNDLED_DISTRIBUTION} {locked}; {newest} is out. Run "
        "`uv run python scripts/check_sqlite_package.py --upgrade --sync` (the Windows build "
        "does this itself)."
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    checker: Callable[[], SqliteReleaseChecker] | None = None,
    runner: Callable[[list[str]], int] | None = None,
    lock_path: Path | None = None,
    speech_installed: Callable[[], bool] = speech_add_on_installed,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--upgrade", action="store_true")
    parser.add_argument("--warn-only", action="store_true")
    parser.add_argument("--sync", action="store_true")
    args = parser.parse_args(argv)
    lock = lock_path or ROOT / "uv.lock"
    run = runner or _run
    if args.upgrade:
        uv = shutil.which("uv") or "uv"
        status = run([uv, "lock", "--upgrade-package", BUNDLED_DISTRIBUTION])
        if status != 0:
            print("uv lock --upgrade-package pysqlite3 failed.", file=sys.stderr)
            return status
        if args.sync:
            status = run(sync_command(uv, keep_speech=speech_installed()))
            if status != 0:
                print("uv sync failed after the upgrade.", file=sys.stderr)
                return status
        print(f"{BUNDLED_DISTRIBUTION} in uv.lock: {locked_version(lock.read_text('utf-8'))}")
        return 0
    make = checker or (
        lambda: SqliteReleaseChecker(python=RELEASE_PYTHON, accepts=windows_platform)
    )
    try:
        release = make().check().package
    except SqliteUpdateError as exc:
        message = f"The SQLite package check could not reach PyPI: {exc}"
        if args.warn_only:
            print(f"::warning::{message}")
            return 0
        print(message, file=sys.stderr)
        return 2
    current, message = verdict(locked_version(lock.read_text("utf-8")), release)
    if current:
        print(message)
        return 0
    if args.warn_only:
        print(f"::warning::{message}")
        return 0
    print(message, file=sys.stderr)
    return 1


def _run(command: list[str]) -> int:
    return subprocess.run(command, cwd=ROOT, check=False).returncode  # nosec B603


if __name__ == "__main__":
    raise SystemExit(main())
