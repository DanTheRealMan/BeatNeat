"""Folder preferences use the scanned path. Never walk, resolve or open a library."""

from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=32)
def _index(entries: tuple[str, ...]) -> dict[Path, str | None]:
    return {
        Path(entry.removeprefix("!")): None if entry.startswith("!") else entry for entry in entries
    }


def trusted_folder(source: Path, entries: Sequence[str]) -> str | None:
    """Return the closest applicable trust root, independent of list order and intake."""
    if not entries:
        return None
    rules = _index(tuple(entries))
    for folder in source.parents:
        if folder in rules:
            return rules[folder]
    return None


def research_version(version: str, path: Path, entries: Sequence[str]) -> str:
    """Stamp only the affected songs. Preserve the policy suffix used by written twins."""
    if not trusted_folder(path, entries):
        return version
    prefix, *policies = version.rsplit("-", 3)
    return "-".join((prefix, "trusted", *policies))
