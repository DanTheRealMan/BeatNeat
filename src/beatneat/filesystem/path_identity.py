"""One file named two ways: a mapped network drive and its UNC path (0.7.54, shared in 0.7.55).

The metadata transaction journals the path the Library spells (``M:\\Music\\...``), while the
artwork (cover) transaction journals the resolved path (``\\\\nas\\music\\Music\\...``) of the
same file. Every rule that follows a file through the journal across both kinds of write
compares paths through ``path_key``: the credits audit's lineage (0.7.54) and, since 0.7.55, the
superseded rules for interrupted Applies and cover Applies.

0.7.98 part B: a ``paths`` selection is matched through :func:`selection_keys`, never
through ``Path.resolve()``: on Windows ``resolve()`` turns a mapped drive's path into its UNC path,
which matched no Library path, so ``library.stale_frames.audit`` and ``.rewrite.preview`` returned
nothing for real album-written files while their ``limit`` / ``offset`` pages worked.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from beatneat.db.repositories import normalize_path

type DriveRoots = tuple[tuple[str, str], ...]


def absolute_path_spelling(path: str | Path) -> Path:
    """Expand and normalize a path without replacing a mapped drive or other alias."""

    return Path(os.path.normpath(Path(path).expanduser().absolute()))


@lru_cache(maxsize=1)
def mapped_drive_roots() -> DriveRoots:
    """(casefolded UNC root, drive root) of each mapped network drive (Windows), cached."""

    if os.name != "nt" or not hasattr(os, "listdrives"):
        return ()
    roots: list[tuple[str, str]] = []
    for drive in os.listdrives():
        try:
            real = os.path.realpath(drive)
        except OSError:
            continue
        if real.startswith("\\\\") and not real.casefold().startswith(drive.casefold()):
            roots.append((real.rstrip("\\").casefold() + "\\", drive))
    return tuple(roots)


def mapped_share_spelling(path: Path, roots: DriveRoots) -> Path:
    """Give a comparison the backing share of a known drive without changing the saved path."""

    for share, drive in roots:
        if path.anchor.casefold() == drive.casefold():
            return Path(share) / path.relative_to(path.anchor)
    return path


def drive_spelling(path: str | Path, roots: DriveRoots | None = None) -> str:
    """0.8.61: ``path`` with a UNC prefix under a mapped drive replaced by the drive
    (``\\\\nas\\share\\Recovery`` -> ``M:\\Recovery``), otherwise unchanged and not normalized
    (``roots`` defaults to this computer's mapped drives; they are looked up only for a UNC
    spelling)."""

    text = str(path)
    if not text.startswith(("\\\\", "//")):
        return text
    folded = text.replace("/", "\\").casefold()
    for unc_root, drive in mapped_drive_roots() if roots is None else roots:
        if folded.rstrip("\\") == unc_root.rstrip("\\"):
            return drive
        if folded.startswith(unc_root):
            return drive + text[len(unc_root) :]
    return text


def path_key(path: str | Path, roots: DriveRoots | None = None) -> str:
    """A path as the inventory spells it: a UNC path under a mapped drive becomes the drive's
    spelling, then normalized (``roots`` defaults to this computer's mapped drives)."""

    text = str(path)
    folded = text.casefold()
    for unc_root, drive in mapped_drive_roots() if roots is None else roots:
        if folded.startswith(unc_root):
            text = drive + text[len(unc_root) :]
            break
    return normalize_path(Path(text))


def library_key(path: str | Path, roots: DriveRoots | None = None) -> str:
    """0.7.98 part B: :func:`path_key` for a UNC spelling (the only one a mapped
    drive can stand for), else the plain normalized path: the mapped drives are looked up (each
    drive's final path is a network request the first time) only when a UNC path is given."""

    text = str(path)
    if text.startswith(("\\\\", "//")):
        return path_key(text, roots)
    return normalize_path(Path(text))


def selection_keys(paths: Iterable[str | Path], roots: DriveRoots | None = None) -> frozenset[str]:
    """0.7.98 part B: the inventory keys of a ``paths`` selection: each path made
    absolute (never resolved: a mapped drive stays a drive), a UNC spelling under a mapped drive
    turned into the drive's, then normalized (case, separators, ``..``)."""

    return frozenset(library_key(os.path.expanduser(str(path)), roots) for path in paths)


__all__ = [
    "DriveRoots",
    "absolute_path_spelling",
    "drive_spelling",
    "library_key",
    "mapped_drive_roots",
    "mapped_share_spelling",
    "path_key",
    "selection_keys",
]
