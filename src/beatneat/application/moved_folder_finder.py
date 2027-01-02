"""Which library folders are missing, and where their songs may be now.

A few songs of each saved folder are looked for by name and size, never opened. The places that
are tried: the other saved folders, the same place on every other drive that answers, and the
folders beside the old one. What is found here is a suggestion. Only the comparison of every song
(``moved_folder_compare``) says that a folder moved.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.application.moved_folder_compare import check_places
from beatneat.application.moved_folder_listing import OldPlace, look_at_old_place
from beatneat.application.moved_folder_values import Rewriter
from beatneat.application.volume_reachability import volume_answers, volume_root
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import ABSENT_AT_SCAN_REASONS, normalize_path
from beatneat.db.moved_folders import inside

LOOKED_FOR: Final = 24
# A place with fewer of the songs than this isn't worth naming.
_ENOUGH: Final = 0.5
_BESIDE: Final = 200

_A_SONG: Final = text(
    "SELECT path,size_bytes FROM inventory_records WHERE id>=:id AND id<=:last "
    "AND +normalized_path>=:start AND +normalized_path<:end AND (status<>'unavailable' "
    "OR coalesce(error_message,'') IN (SELECT value FROM json_each(:absent))) "
    "ORDER BY id LIMIT 1"
)


@dataclass(frozen=True, slots=True)
class PossiblePlace:
    folder: str
    found: int
    looked_for: int


@dataclass(frozen=True, slots=True)
class MissingFolder:
    """A saved library folder without its songs."""

    folder: str
    state: OldPlace
    places: tuple[PossiblePlace, ...]

    def document(self) -> dict[str, Any]:
        return {
            "folder": self.folder,
            "state": self.state,
            # Only disconnected, or gone for good? BeatNeat can't tell.
            "may_be_disconnected": self.state in ("unsure", "out_of_reach"),
            "places": [
                {"folder": place.folder, "found": place.found, "looked_for": place.looked_for}
                for place in self.places
            ],
        }


def connected_drives() -> tuple[Path, ...]:
    """The roots of the drives of this computer, without asking whether they answer."""

    if os.name == "nt":
        return tuple(Path(drive) for drive in os.listdrives())
    return tuple(
        place
        for above in ("/media", "/mnt", "/run/media", "/Volumes")
        for place in _folders(Path(above))
    )


def missing_folders(
    sessions: SessionFactory,
    settings: UserSettings,
    *,
    answers: Callable[[Path], bool] | None = None,
    drives: Callable[[], Sequence[Path]] | None = None,
    find_places: bool = True,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> list[MissingFolder]:
    """The saved folders whose songs are not there, each with the places that have them."""

    with sessions() as session:
        roots = [
            Path(path)
            for path in session.scalars(
                text("SELECT path FROM scan_roots WHERE recursive=1 ORDER BY normalized_path")
            )
        ]
        samples = {root: _some_songs(session, normalize_path(root)) for root in roots}
    missing = []
    connected: Sequence[Path] | None = None
    if answers is None:
        answers = volume_answers
    for root, songs in samples.items():
        if is_cancelled():
            break
        if not songs:
            continue
        there = answers(volume_root(root))
        if there and any(os.path.lexists(path) for path in songs):
            continue
        state, _still = look_at_old_place(
            root,
            root / "?",
            frozenset(normalize_path(path) for path in songs),
            include_hidden=settings.scan_hidden_folders,
            is_cancelled=is_cancelled,
            answers=_always if there else _never,
        )
        if state == "still_there":
            continue
        if not find_places:
            missing.append(MissingFolder(str(root), state, ()))
            continue
        if connected is None:
            connected = (drives or connected_drives)()
        places = [
            place
            for candidate in _candidates(root, roots, connected, answers)
            if not is_cancelled() and (place := _look(root, candidate, songs)) is not None
        ]
        places.sort(key=lambda place: (-place.found, place.folder))
        missing.append(MissingFolder(str(root), state, tuple(places)))
    return missing


def _always(_drive: Path) -> bool:
    return True


def _never(_drive: Path) -> bool:
    return False


def _some_songs(session: Session, key: str) -> dict[str, int]:
    """A few songs of the folder over all of its records: path and size."""

    start, end = inside(key)
    first, last = session.execute(
        text(
            "SELECT min(id),max(id) FROM inventory_records "
            "WHERE normalized_path>=:start AND normalized_path<:end"
        ),
        {"start": start, "end": end},
    ).one()
    if first is None:
        return {}
    found: dict[str, int] = {}
    step = max(1, (last - first + 1) // LOOKED_FOR)
    for number in range(first, last + 1, step):
        row = session.execute(
            _A_SONG,
            {
                "id": number,
                "last": last,
                "start": start,
                "end": end,
                "absent": json.dumps(ABSENT_AT_SCAN_REASONS),
            },
        ).first()
        if row is None:
            break
        found[str(row[0])] = int(row[1])
    return found


def _candidates(
    root: Path, roots: Iterable[Path], drives: Iterable[Path], answers: Callable[[Path], bool]
) -> list[Path]:
    """Where the folder may be now, each place once. Drives that don't answer are left out."""

    volume = volume_root(root)
    below = root.relative_to(volume) if root.is_relative_to(volume) else Path(root.name)
    others = [drive for drive in drives if normalize_path(drive) != normalize_path(volume)]
    tried = [*roots]
    for drive in others:
        if answers(drive):
            tried.extend((drive / below, drive / root.name))
    if answers(volume):
        tried.extend(islice(_folders(root.parent), _BESIDE))
        tried.extend(place / root.name for place in islice(_folders(root.parent.parent), _BESIDE))
    known = {normalize_path(root)}
    places = []
    for place in tried:
        key = normalize_path(place)
        if key in known or not place.is_dir():
            continue
        known.add(key)
        places.append(place)
    return places


def _folders(place: Path) -> list[Path]:
    try:
        with os.scandir(place) as entries:
            return [Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def _look(root: Path, place: Path, songs: dict[str, int]) -> PossiblePlace | None:
    try:
        check_places(str(root), str(place))
    except ValueError:
        return None
    rewriter = Rewriter(str(root), str(place))
    found = 0
    for path, size in songs.items():
        try:
            found += os.stat(str(rewriter.path(path))).st_size == size
        except OSError:
            continue
    enough = found >= max(1, _ENOUGH * len(songs))
    return PossiblePlace(str(place), found, len(songs)) if enough else None


__all__ = [
    "LOOKED_FOR",
    "MissingFolder",
    "PossiblePlace",
    "connected_drives",
    "missing_folders",
]
