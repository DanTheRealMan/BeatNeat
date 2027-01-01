"""Where the next start has to look for hidden folders that a stopped program left (0.9.12).

On Linux and macOS, a file that BeatNeat takes away waits in a private folder of its own until it
is checked once more. Before 0.9.12 only the running program knew the name of that folder, so a
stop in between left it, and nothing found it again. Now a note says where it will be before it is
made, and goes when the folder is gone. A scan notes the folders with such a name that it passes.

Each note is one small file beside the library's database. In the database, a note would have to
wait for the change that is being written there right now.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from threading import RLock
from typing import Final

from beatneat.logging import diagnostic_event

FOLDER_NAME: Final = "hidden-folders"
_MAX_BYTES: Final = 256 * 1024
_folder: Path | None = None


@dataclass(frozen=True, slots=True)
class WorkFolderNote:
    """One hidden folder. ``file``: the name of the file it was made for, with its size and time.
    Empty when nobody but a scan saw the folder. ``told``: the person knows of it."""

    place: Path
    file: str = ""
    size: int = 0
    modified_ns: int = 0
    told: bool = False
    recorded: bool = False
    inaccessible: bool = False


def keep_beside(database: Path | None) -> None:
    """The program that writes this library keeps its notes beside it. None: a library in memory,
    which keeps none."""

    global _folder
    _folder = None if database is None else database.parent / FOLDER_NAME


# Sightings never carry a file identity. Keep them separate from durable removal notes.
_SCAN: Final = "sightings"
_DAMAGED: Final = _SCAN + ".damaged"
_lock = RLock()
# The original first two groups remain in place. A completed Activity row and a
# delivered start notice are separate facts. Neither grants authority over a file.
_Notice = tuple[bool, bool, bool]  # told, recorded, inaccessible
_NEW = (False, False, False)
_GROUPS: Final[tuple[_Notice, ...]] = (
    (True, True, False),
    _NEW,
    (False, True, False),
    (False, True, True),
    (True, True, True),
)
_active: ContextVar[dict[str, _Notice] | None] = ContextVar("work_folder_sightings", default=None)


def _load(folder: Path) -> dict[str, _Notice]:
    try:
        data = (folder / _SCAN).read_bytes()
    except FileNotFoundError:
        return {}
    checksum, _, body = data.partition(b"\n")
    if sha256(body).hexdigest().encode() != checksum:
        raise ValueError("Damaged folder list")
    names = body.decode("utf8", "surrogatepass").split("\0")
    group = 0
    places = {}
    for name in names:
        if not name:
            group += 1
        elif group < len(_GROUPS):
            places[name] = _GROUPS[group]
        else:
            raise ValueError("Damaged folder list")
    if not group:
        raise ValueError("Damaged folder list")
    return places


def _load_or_begin_again(folder: Path) -> dict[str, _Notice]:
    """The list, or a new one when it is damaged; the damaged one is set aside. The list only says
    where to look, and a scan finds the folders again: no start and no scan fails for it.
    OSError: it can't be read now and stays as it is."""

    try:
        return _load(folder)
    except ValueError:
        diagnostic_event("hidden_folder_list_damaged")
        with suppress(OSError):
            (folder / _SCAN).replace(folder / _DAMAGED)
        return {}


def _save(folder: Path, places: dict[str, _Notice]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    # NUL-separated lists with an empty name between them. Neither an empty
    # path nor NUL occurs in a directory listing. Never interpret names as file notes.
    groups: dict[_Notice, list[str]] = {state: [] for state in _GROUPS}
    for path, state in places.items():
        groups[state].append(path)
    names = []
    for group, paths in enumerate(groups.values()):
        if group:
            names.append("")
        names.extend(paths)
    body = "\0".join(names).encode("utf8", "surrogatepass")
    fresh = folder / (_SCAN + ".new")
    fresh.write_bytes(sha256(body).hexdigest().encode() + b"\n" + body)
    fresh.replace(folder / _SCAN)


@contextmanager
def scan() -> Iterator[Callable[[str], None]]:
    """One write for the entire scan, including an early stop. No file authority here."""
    folder = _folder
    paths: list[str] = []
    try:
        yield paths.append
    finally:
        if paths and folder is not None:
            with _lock, suppress(OSError):  # not now: the next scan passes them again
                seen = _load_or_begin_again(folder)
                size = len(seen)
                for path in paths:
                    seen.setdefault(path, _NEW)
                if size != len(seen):
                    _save(folder, seen)


@contextmanager
def settling() -> Iterator[None]:
    """The single writer settles sightings together. A stop only repeats a notice."""
    folder = _folder
    if folder is None:
        yield
        return
    with _lock:
        readable = True
        try:
            places = _load_or_begin_again(folder)
        except OSError as error:  # the next start looks there; notes of held files are read below
            diagnostic_event("hidden_folder_list_unreadable", reason=type(error).__name__)
            places, readable = {}, False
        before = places.copy()
        token = _active.set(places)
        try:
            yield
        finally:
            _active.reset(token)
            if readable and places != before:
                with suppress(OSError):  # not now: the next start names them once more
                    _save(folder, places)


def write(note: WorkFolderNote) -> None:
    """Keep this note, safe on the disk. OSError: it could not be kept."""

    if _folder is None:
        return
    active = _active.get()
    if not note.file and active is not None and str(note.place) in active:
        active[str(note.place)] = (note.told, note.recorded or note.told, note.inaccessible)
        return
    _folder.mkdir(parents=True, exist_ok=True)
    path = _file(_folder, note.place)
    fresh = path.with_suffix(".new")
    with fresh.open("w", encoding="utf-8") as stream:
        json.dump({**asdict(note), "place": str(note.place)}, stream)
        if note.file:
            stream.flush()
            os.fsync(stream.fileno())
    fresh.replace(path)
    if note.file and os.name != "nt":  # the name of a new file is safe only with its folder
        descriptor = os.open(_folder, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def forget(place: Path) -> None:
    """The folder is gone."""

    active = _active.get()
    if active is not None:
        active.pop(str(place), None)
    if _folder is not None:
        with suppress(OSError):
            _file(_folder, place).unlink(missing_ok=True)


def found(place: Path) -> None:
    """A scan passed this folder, or a conversion could not take it away. The next start looks at
    it. A note that is there already says more."""

    if _folder is not None:
        with suppress(OSError):
            if str(place) not in (_active.get() or {}) and not _file(_folder, place).exists():
                write(WorkFolderNote(place))


def notes() -> list[WorkFolderNote]:
    """The folders to look at, the innermost first."""

    if _folder is None:
        return []
    active = _active.get()
    places = active if active is not None else _load(_folder)
    kept = list(_read(_folder))
    individual = {str(note.place) for note in kept}
    if active is not None:
        for path in individual:
            active.pop(path, None)
    kept.extend(
        WorkFolderNote(Path(path), told=told, recorded=recorded, inaccessible=inaccessible)
        for path, (told, recorded, inaccessible) in places.items()
        if path not in individual
    )
    return sorted(kept, key=lambda note: (-len(note.place.parts), str(note.place)))


def _file(folder: Path, place: Path) -> Path:
    return folder / f"{sha256(os.fsencode(place)).hexdigest()[:32]}.json"


def _read(folder: Path) -> Iterator[WorkFolderNote]:
    try:
        paths = sorted(folder.iterdir())
    except OSError:
        return
    for path in paths:
        if path.name in {_SCAN, _SCAN + ".new", _DAMAGED}:
            continue
        try:
            with path.open("rb") as stream:
                saved = json.loads(stream.read(_MAX_BYTES))
            note = WorkFolderNote(
                Path(saved["place"]),
                str(saved["file"]),
                int(saved["size"]),
                int(saved["modified_ns"]),
                saved["told"] is True,
                saved.get("recorded", saved["told"]) is True,
                saved.get("inaccessible") is True,
            )
        except OSError:
            continue  # not readable now: the next start looks again
        except (ValueError, TypeError, KeyError, RecursionError):
            note = None
        if note is None or path != _file(folder, note.place):
            # A stop while the note was written. The folder is made only after that.
            with suppress(OSError):
                path.unlink()
        else:
            yield note


__all__ = [
    "FOLDER_NAME",
    "WorkFolderNote",
    "forget",
    "found",
    "keep_beside",
    "notes",
    "scan",
    "settling",
    "write",
]
