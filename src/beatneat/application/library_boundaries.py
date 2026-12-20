"""Resolve explicit, available library boundaries for media mutations."""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from beatneat.config import UserSettings
from beatneat.db.repositories import RootRecord


def available_mutation_roots(
    roots: Iterable[RootRecord], settings: UserSettings
) -> tuple[Path, ...]:
    """Return saved scan roots plus an available, configured Plex library mapping.

    The Plex Windows root is an explicit persisted library boundary used to map
    local media to Plex. Treating that exact path as a mutation boundary keeps
    Review, API, and MCP/CLI Apply behavior aligned when a narrower scan scope is
    temporarily selected without weakening containment to an arbitrary parent.
    """

    candidates = [root.path.absolute() for root in roots if root.available]
    plex_root_value = settings.plex_windows_root if settings.plex_enabled else None
    if plex_root_value:
        plex_root = Path(plex_root_value).expanduser().absolute()
        try:
            plex_root_available = plex_root.is_dir()
        except OSError:
            plex_root_available = False
        if plex_root_available:
            candidates.append(plex_root)

    unique: dict[str, Path] = {}
    for candidate in candidates:
        unique.setdefault(os.path.normcase(str(candidate)), candidate)
    return tuple(unique.values())


def containing_mutation_root(
    source: Path,
    roots: Iterable[RootRecord],
    settings: UserSettings,
) -> Path | None:
    """Return the most specific available configured boundary containing *source*."""

    absolute_source = source.absolute()
    containing = tuple(
        root
        for root in available_mutation_roots(roots, settings)
        if absolute_source.is_relative_to(root)
    )
    return max(containing, key=lambda path: len(path.parts), default=None)
