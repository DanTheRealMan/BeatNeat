"""The approved MusicBrainz release as it may appear in an album folder."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from beatneat.domain.naming import NamingError, sanitize_windows_segment
from beatneat.domain.naming_parts import EDITION_LIMIT, PRIMARY_TYPES, SPECIAL_TYPES


@dataclass(frozen=True, slots=True)
class ReleaseNames:
    """Evidence for one song, with the release ID kept even when its labels are missing."""

    release_id: str | None = None
    edition: str | None = None
    release_type: str | None = None
    too_long: bool = False


def _release_type(entry: Mapping[str, object]) -> str | None:
    kinds = entry.get("secondary_types", [])
    if not isinstance(kinds, list) or not all(isinstance(value, str) for value in kinds):
        return None
    known = {value.strip().casefold() for value in kinds}
    for name in SPECIAL_TYPES:
        if name.casefold() in known:
            return name
    primary = entry.get("primary_type")
    if isinstance(primary, str):
        return next(
            (name for name in PRIMARY_TYPES if name.casefold() == primary.strip().casefold()), None
        )
    return None


def release_names(release_id: str, entry: Mapping[str, object]) -> ReleaseNames:
    """Keep a complete short comment. Never derive a name from the title or the country."""

    kind = _release_type(entry)
    comment = entry.get("disambiguation")
    if isinstance(comment, str):
        single_line = " ".join(comment.split())
        clean = "".join(c for c in single_line if c.isprintable()).strip()
        if clean.strip(" ."):
            try:
                name = sanitize_windows_segment(clean)
            except NamingError:  # Above the Windows component limit.
                return ReleaseNames(release_id, None, kind, True)
            if len(name) > EDITION_LIMIT:
                return ReleaseNames(release_id, None, kind, True)
            if name.strip("_"):
                return ReleaseNames(release_id, name, kind)
    return ReleaseNames(release_id, None, kind)
