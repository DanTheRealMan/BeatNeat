"""Compare with backup copies: is any music missing from the Library? (0.8.37 part QX).

A music-loss audit, built in and read-only. A backup copy of the Library (a
**mirror**: ``backup_compare_mirror_roots``, by default the genre repair's
``genre_restore_mirror_roots``, each line ``<library root>=<mirror folder>``) holds each file at
the same path relative to its Library root, as it was when the copy was made. Every audio file
of every mirror is matched with the Library file at its relative path:

* the same size (``backup_compare_depth`` ``sizes``), or the same size and SHA-256 (``hashes``):
  **unchanged** (counted);
* the Library file is **empty** (0 bytes) while the mirror copy is not: a ``zero_length``
  finding, always **unexpected** (a copy lost its bytes; no write empties a file);
* another size: **written by the app** when a recorded write, cover write, conversion or repair
  changed that path and the file is still as it was left (counted). ``unaccounted`` decides that:
  its size is the one the Library last recorded, no scan saw it changed outside since, and the
  recorded writes, repairs and conversions lead from the mirror copy's size (or its bytes) to the
  file. Where they don't, its sound must still be the copy's (``application/sound_match``), or
  that of the original in the recovery folder when a repair or a conversion changed the sound.
  Without such an original the song is **not compared**. **Gone before the first
  scan** when it changed before the app first saw the file (its modification time is older than
  the record's first scan) or the app never scanned it; otherwise an **unexpected** ``changed``
  finding;
* no Library file: the app's records are followed (``application/library_history``). They follow
  the song, not its path: another song that got the name later never stands for it, and of a path
  that several songs had, every song must be accounted for (``classify``):
  - a rename or move the app made leads to a Library file that is still whole: **moved by the
    app** (counted); a damaged one is an unexpected finding with its path now (``current_path``);
  - a duplicate's removal: a **poorer duplicate** while the copy it kept is there and proven now,
    by the size and date of its last scan or write, or else by the sound of the whole file
    (``_kept_lost``). A length proves nothing. Without a proof it is **not compared**, and
    **unexpected** when the kept copy is gone, damaged or another song;
  - any other removal (Library Delete, an unreadable file): **removed by the app**. That explains
    a song and never says that it is there: it is counted apart from the all-clear;
  - no removal and the app never saw the path: **gone before the first scan**;
  - no removal although the app saw the file: **unexpected**, and so is a file of a kind the app
    does not read.

**Left out** (0.9.9): a backup folder that does not open, an entry that cannot be read, a link
(never followed) and a file whose Library side is in such a place are findings of their own
(``not_compared``, kind ``unreadable``, with ``unread_path`` and ``problem``). What was not looked
into is never counted as fine. A Library folder without a backup copy is named too
(``no_backup``), and so are the operating system's folders at the top of a drive
(``system_folders``: recycle bins). Only the app's own working copies and a Mac's ``._`` note
files are left out without a word.

A removed file whose managed-recovery copy is still there (its recorded size) and whose path is
free names its removal (``restore_operation_id``): the restore goes through the recovery's own
restore (``library.recovery.restore.preview`` / ``.execute``), which checks and approves it.
Nothing here writes: the mirrors and the Library are only listed (and read for hashes).
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import Any, Final, Literal, NamedTuple

from beatneat import platform_paths
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.library_history import (
    LibraryHistory,
    Removal,
    Trail,
    Write,
    path_key,
    recovery_state,
    time_text,
)
from beatneat.application.sound_match import same_recording, same_sound
from beatneat.audio.media import is_library_directory_name, is_supported_media_path
from beatneat.audio.unsupported_audio import unsupported_audio_format
from beatneat.domain.genre_restore import MirrorRoot, mirror_paths
from beatneat.media_reads import read_slot

type CompareDepth = Literal["sizes", "hashes"]
# The fingerprint of a whole file as it is now (None: it can't be read).
type Fingerprints = Callable[[str], str | None]
# Gives a kept copy's proof by its sound (see ``_by_sound``) under a key of its own: a long pass
# hears many of them side by side.
type Hear = Callable[[object, Callable[[Fingerprints], "Doubt | None"]], "Doubt | None"]
# The worst first: one row stands for a song with several findings.
FINDING_CLASSES: Final = (
    "unexpected",
    "not_compared",
    "before_first_scan",
    "removed_by_app",
    "poorer_duplicate",
)
COUNTED_CLASSES: Final = ("unchanged", "moved_by_app", "written_by_app")
KINDS: Final = ("missing", "changed", "zero_length", "unreadable")
CLASS_LABELS: Final[dict[str, str]] = {
    "unexpected": "Unexpected",
    "not_compared": "Left out",
    "removed_by_app": "Removed by the app",
    "poorer_duplicate": "A poorer duplicate",
    "before_first_scan": "Gone before the first scan",
    "unchanged": "Unchanged",
    "moved_by_app": "Moved or renamed by the app",
    "written_by_app": "Written by the app",
}
KIND_LABELS: Final[dict[str, str]] = {
    "missing": "Missing",
    "changed": "Changed",
    "zero_length": "Empty (0 bytes)",
    "unreadable": "Not checked",
}
_KIND_ORDER: Final = ("missing", "zero_length", "changed", "unreadable")
# What a finding's note says (its own words are the class and the kind).
BOTH_EMPTY_NOTE: Final = "The Library file and its mirror copy are both empty (0 bytes)"
EMPTY_COPY_NOTE: Final = "The mirror copy is empty (0 bytes): there is nothing to compare with"
EMPTY_NOTE: Final = "The Library file is empty (0 bytes); the mirror copy has its bytes"
CHANGED_SINCE_NOTE: Final = "Changed since the write"
SMALLER_NOTE: Final = "Smaller file"
SOUND_NOTE: Final = "Another sound than the mirror copy's"
TAKEN_NOTE: Final = "Gone, and another song has its name now"
OUTSIDE_NOTE: Final = "Changed after the app's first scan, and no write is recorded"
UNSEEN_NOTE: Final = "The app saw this file, and no removal or move is recorded"
OTHER_KIND_NOTE: Final = "The app does not read this kind of file, so nothing explains it"
KEPT_CHANGED_NOTE: Final = "Changed outside BeatNeat"
KEPT_UNPROVEN_NOTE: Final = "Nothing shows that the kept copy still has this song"
UNREAD_FOLDER_NOTE: Final = "The album folder could not be checked."
UNREAD_FILE_NOTE: Final = "The track could not be read."
UNPROVEN_NOTE: Final = "Changed or removed by the app, and nothing shows that it was whole"
# ``problem`` of a link: links are never followed.
LINK: Final = "link"
# ``problem`` of a song that BeatNeat repaired, converted or removed, without its original.
NO_ORIGINAL: Final = "no_original"
# ``problem`` of a removed duplicate: neither the records nor its sound prove the kept copy.
KEPT_UNPROVEN: Final = "kept_unproven"
# How a duplicate was proven whose sound was the same byte for byte
# (``domain/duplicate_copies.PROOF_KINDS``).
_SAME_SOUND: Final = frozenset({"identical_file", "identical_audio"})
# A backup copy with fewer than one file in ten at its place asks whether it is the right folder.
MATCHED_AT_LEAST: Final = 10
# How far two dates of one file can lie apart: some drives keep every other second only.
_DATE_STEP_NS: Final = 2_000_000_000
# How many songs a pass judges before it counts them.
_AT_ONCE: Final = 500
# How many entries of a long list ``let_go`` frees in one step.
_FREED_AT_ONCE: Final = 500
_CHUNK: Final = 1_048_576
_REPARSE_POINT: Final = 0x400
_DIRECTORY: Final = 0x10
# The app's own working copies beside a song carry an operation id in a name that starts with
# "." (``domain/path_limits.bounded_operation_name``, a conversion's ".convert-<id>" folder).
_WORKING_NAME: Final = re.compile(r"\A\.(?:.*[.-])?[0-9a-f]{16,64}(?:[.-]|\Z)", re.IGNORECASE)
# Audio that other players know. BeatNeat reads none of it, and it is compared all the same.
_OTHER_AUDIO: Final = frozenset(
    f".{name}"
    for line in (
        "oga ogx spx mpga mp1 mpa m4r m4v asf 3ga 3gp 3g2 adts aacp alac aa aax aaxc bwf rf64 w64",
        "aifr mpp eac3 ec3 mlp thd truehd dtshd awb gsm voc vox vqf la pac lpac ram 8svx iff sd2",
        "mid midi kar rmi mod xm it s3m mtm umx mo3 sid nsf spc vgm vgz weba",
        # Older names of formats, and what recorders, players and game consoles wrote.
        "m2a mpa2 mp4a f4a f4b adt loas latm a52 ac4 mac fla caff wsd dsd aob pcm l16 bonk rka",
        "oma omg aa3 at3 at9 aea msv dvf dss ds2 ivs qcp evrc smp swa sds nist sph paf sf ircam",
        "xa xwma wem adx hca ast brstm bcstm bfstm lqt ots cust",
        "stm 669 far ult ptm okt med dbm gdm mt2 psm ahx hvl",
        "psf psf2 minipsf minipsf2 usf miniusf ssf minissf gsf minigsf 2sf mini2sf ncsf snsf",
        "ay gbs gym hes kss nsfe rsn s98 sap ym",
    )
    for name in line.split()
)
# The operating system's own folders at the top of a drive: never part of a backup copy.
_SYSTEM_FOLDERS: Final = re.compile(
    r"\A(?:system volume information|\$recycle\.bin|recycler|lost\+found|\.trash-\d+|\.trashes"
    r"|\.spotlight-v100|\.fseventsd|\.documentrevisions-v100|\.temporaryitems)\Z",
    re.IGNORECASE,
)
# An album can have such a name: a real one is hidden and belongs to the system.
_RECYCLER: Final = "recycler"
_HIDDEN_SYSTEM: Final = 0x6
SAME_NAME: Final = "Another file has the same name"
_MAC_NOTE: Final = b"\x00\x05\x16\x07"


@dataclass(frozen=True, slots=True)
class ListedFile:
    relative: str
    size: int
    mtime_ns: int


@dataclass(frozen=True, slots=True)
class Unread:
    """A folder, file or link a listing could not look into."""

    path: str
    folder: bool
    problem: str


def is_working_name(name: str) -> bool:
    """A copy the app makes while it writes (never one of the person's own names)."""

    return _WORKING_NAME.match(name) is not None or not is_library_directory_name(
        name, include_hidden=True
    )


def wanted(name: str) -> bool:
    """An audio file the comparison looks at (a format the Library reads, or other audio).

    A name that starts with "." counts: "...And So On.mp3" is a song."""

    if is_working_name(name):
        return False
    return is_supported_media_path(name) or _other_kind(name)


def _other_kind(name: str) -> bool:
    """Audio the Library does not read, and so has no record of."""

    return unsupported_audio_format(name) is not None or (
        os.path.splitext(name)[1].lower() in _OTHER_AUDIO
    )


def _system_folder(entry: os.DirEntry[str]) -> bool:
    """One of the operating system's folders (of the entries at the top of a drive)."""

    if _SYSTEM_FOLDERS.match(entry.name) is None:
        return False
    return entry.name.lower() != _RECYCLER or (
        _attributes(entry) & _HIDDEN_SYSTEM == _HIDDEN_SYSTEM
    )


def listed_key(relative: str) -> str:
    """How a listing names a file: names that Windows takes for one file are one ("Strasse" and
    "Stra\N{LATIN SMALL LETTER SHARP S}e" are two)."""

    return relative.lower()


def _mac_note(path: str) -> bool:
    """A Mac's "._<song>" file on a foreign drive: notes about the song, no audio."""

    try:
        with open(path, "rb") as stream:
            return stream.read(4) == _MAC_NOTE
    except OSError:
        return False


def list_audio(
    root: Path,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    unread: list[Unread] | None = None,
    system: list[str] | None = None,
) -> dict[str, ListedFile] | None:
    """Every audio file below ``root`` by its relative path (``/``, ``listed_key``), from the
    folder listings alone (links never followed; None when cancelled). What could not be
    looked into is added to ``unread``, a recycle bin at the top of a drive to ``system``."""

    found: dict[str, ListedFile] = {}
    skipped = [] if unread is None else unread
    drive = os.path.ismount(root)
    stack = [root]
    while stack:
        if is_cancelled is not None and is_cancelled():
            return None
        folder = stack.pop()
        try:
            with os.scandir(folder) as iterator:
                entries = list(iterator)
        except OSError as error:
            skipped.append(Unread(str(folder), True, _problem(error)))
            continue
        for entry in entries:
            name = entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    if is_working_name(name):
                        continue
                    if drive and folder == root and _system_folder(entry):
                        if system is not None:
                            system.append(entry.path)
                        continue
                    stack.append(Path(entry.path))
                    continue
                if entry.is_symlink():
                    to_folder = entry.is_dir() or bool(_attributes(entry) & _DIRECTORY)
                    if to_folder or wanted(name):
                        skipped.append(Unread(entry.path, to_folder, LINK))
                    continue
                if not wanted(name) or (name.startswith("._") and _mac_note(entry.path)):
                    continue
                info = entry.stat(follow_symlinks=False)
            except OSError as error:
                if not is_working_name(name):
                    skipped.append(Unread(entry.path, False, _problem(error)))
                continue
            if not stat.S_ISREG(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
            ):
                skipped.append(Unread(entry.path, False, LINK))
                continue
            relative = str(PurePosixPath(*Path(entry.path).relative_to(root).parts))
            key = listed_key(relative)
            if key in found:  # a drive that tells "A" from "a": one name can't stand for both
                skipped.append(Unread(entry.path, False, SAME_NAME))
                continue
            found[key] = ListedFile(relative, info.st_size, info.st_mtime_ns)
    return found


def _attributes(entry: os.DirEntry[str]) -> int:
    return int(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0))


def _problem(error: OSError) -> str:
    return error.strerror or type(error).__name__


@read_slot()
def sha256_of(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(_CHUNK):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


@dataclass(slots=True)
class Finding:
    """One missing, changed or emptied file and what the records say about it."""

    index: int
    kind: str
    klass: str
    library_path: str
    mirror_path: str | None
    mirror_size: int | None
    library_size: int | None
    note: str
    current_path: str | None = None
    kept_path: str | None = None
    removal: dict[str, Any] | None = None
    recovery: str | None = None
    restore_operation_id: str | None = None
    source: str = "comparison"
    unread_path: str | None = None
    problem: str | None = None
    # The size it had before the app changed it, when it was not the copy's song (or not whole)
    # by then.
    size_before: int | None = None

    def document(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "kind": self.kind,
            "class": self.klass,
            "library_path": self.library_path,
            "mirror_path": self.mirror_path,
            "mirror_size": self.mirror_size,
            "library_size": self.library_size,
            "note": self.note,
            "current_path": self.current_path,
            "kept_path": self.kept_path,
            "removal": self.removal,
            "recovery": self.recovery,
            "restore_operation_id": self.restore_operation_id,
            "source": self.source,
            "unread_path": self.unread_path,
            "problem": self.problem,
            "size_before": self.size_before,
        }


@dataclass(slots=True)
class Comparison:
    """What one pass found: the findings, the counted classes and where it stands."""

    findings: list[Finding] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)
    listed: int = 0
    next_offset: int | None = None
    # The backup folders, files and links that could not be looked into (among the findings).
    unread_places: int = 0
    stopped: bool = False
    mirrors: list[dict[str, Any]] = field(default_factory=list)
    start_offset: int = 0
    listing_revision: str | None = None


class _Present:
    """Whether a path key is a Library file now (every Library root's listing), and whether it is
    in a place no listing could look into (``unread``)."""

    def __init__(
        self,
        listings: Mapping[str, Mapping[str, ListedFile]],
        unread: Sequence[Unread] = (),
    ) -> None:
        self._unread = {path_key(item.path): item for item in unread}
        self.keys: dict[str, tuple[str, ListedFile]] = {}
        for root, listing in listings.items():
            for item in listing.values():
                path = str(Path(root).joinpath(*PurePosixPath(item.relative).parts))
                self.keys[path_key(path)] = (path, item)

    def __call__(self, key: str) -> bool:
        return key in self.keys

    def found(self, key: str) -> tuple[str, ListedFile] | None:
        """The file at ``key`` and its path as the folder spells it."""

        return self.keys.get(key)

    def unread(self, key: str) -> Unread | None:
        """The unread place that holds ``key`` (None: every folder above it was listed)."""

        if not self._unread:
            return None
        path = Path(key)
        return next(
            (self._unread[name] for name in (key, *map(str, path.parents)) if name in self._unread),
            None,
        )


class PresentNow(_Present):
    """The same answer for a few paths, from the files themselves (no Library is listed).

    A path key folds case, so a file is looked for at every spelling the records have of it."""

    def __init__(self, history: LibraryHistory, spellings: Iterable[str]) -> None:
        super().__init__({})
        self._history = history
        self._spellings = {path_key(path): path for path in spellings}
        self._looked: dict[str, tuple[str, ListedFile] | Unread | None] = {}

    def __call__(self, key: str) -> bool:
        return self.found(key) is not None

    def _look(self, key: str) -> tuple[str, ListedFile] | Unread | None:
        if key not in self._looked:
            record = self._history.record_of(key)
            known = None if record is None else self._history.record_path.get(record)
            if known is not None and path_key(known) != key:
                known = None
            answer: tuple[str, ListedFile] | Unread | None = None
            for path in (self._spellings.get(key), known, key):
                if path and answer is None:
                    seen = _stat(Path(path))
                    answer = (path, seen) if isinstance(seen, ListedFile) else seen
            self._looked[key] = answer
        return self._looked[key]

    def found(self, key: str) -> tuple[str, ListedFile] | None:
        answer = self._look(key)
        return answer if isinstance(answer, tuple) else None

    def unread(self, key: str) -> Unread | None:
        answer = self._look(key)
        return answer if isinstance(answer, Unread) else None


def _stat(path: Path) -> ListedFile | Unread | None:
    """A file as it is now (None: it is not there; ``Unread``: its folder does not say)."""

    try:
        info = path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        return Unread(str(path), False, _problem(error))
    if not stat.S_ISREG(info.st_mode):
        return None
    return ListedFile(path.name, info.st_size, info.st_mtime_ns)


def _restorable(removal: Removal, state: str, present: _Present) -> str | None:
    if state != "present" or present(path_key(removal.path)):
        return None
    return removal.operation_id


def _much_smaller(size: int, whole: int) -> bool:
    """More than a tenth smaller: more than new tags usually take away."""

    return size * 10 < whole * 9


def _made_smaller(size: int, copy_size: int, steps: Sequence[Write]) -> bool:
    """Whether the app's own writes (newest first) made a file so much smaller than its copy: it
    was whole at the first of them, and no step between them lost a part."""

    if not steps or _much_smaller(size, steps[0].after_size or 0):
        return False
    sizes = {value for step in steps for value in (step.before_size, step.after_size)}
    if copy_size not in sizes and _much_smaller(steps[-1].before_size, copy_size):
        return False
    return not any(
        _much_smaller(later.before_size, earlier.after_size or 0)
        for later, earlier in pairwise(steps)
    )


@dataclass(frozen=True, slots=True)
class Copy:
    """What a Library file is compared with: its mirror copy, or only the size it had."""

    size: int | None = None
    path: str | None = None
    # Its SHA-256, when files are compared by their bytes.
    digest: Callable[[], str | None] | None = None


class Doubt(NamedTuple):
    """Why a file does not stand for its copy. ``unread``: the file that does not open.
    ``size_before``: its size before the app changed it, when it was not whole by then."""

    note: str
    unread: str | None = None
    size_before: int | None = None

    @property
    def undecided(self) -> bool:
        """Nothing says that the song is lost, and nothing that it is there."""

        return self.note in (UNREAD_FILE_NOTE, UNPROVEN_NOTE, KEPT_UNPROVEN_NOTE)


def unaccounted(
    trail: Trail,
    file: ListedFile,
    copy: Copy,
    history: LibraryHistory,
    digest: Callable[[], str | None] | None,
    path: str | None = None,
) -> Doubt | None:
    """Why ``file`` is not as the app left it, or not the song of its ``copy`` (None: the records
    account for it). ``trail`` led to it; ``path``: where it is, when it may be read.

    A recorded write alone proves nothing about the file now. Its size must be the one the
    Library recorded last with no change seen outside since, or the last write's. ``digest``
    reads the file: by hash, its bytes must also be the ones the last write left. And everything
    the app did to it must lead back to the copy: a song that lost a part before BeatNeat renamed,
    repaired or converted it is not whole because BeatNeat left it so (``_not_the_copy``)."""

    known = history.known.get(trail.last)
    as_known = known is not None and known.size == file.size and not known.outside
    steps = history.steps(trail)
    last = steps[0] if steps else None
    as_written = last is not None and last.after_size == file.size
    if (
        last is not None
        and last.remade
        and last.after_size is not None
        and not as_written
        and (copy.path is None or not last.trimmed)
    ):
        # What a repair or a conversion made has its size until the app writes it again,
        # whatever a scan read there later. A cut-off last frame leaves the sound to compare.
        return Doubt(CHANGED_SINCE_NOTE)
    if as_known and digest is None and copy.size in (None, file.size):
        return None
    if not (as_known or as_written) and (known is not None or last is not None):
        return Doubt(CHANGED_SINCE_NOTE)
    if (
        digest is not None
        and last is not None
        and as_written
        and last.after_sha256
        and (
            known is None
            or not as_known
            or last.after_modified_time_ns == known.modified_time_ns
            # Nothing says when it was written. The sound decides, where there is one to compare.
            or (last.after_modified_time_ns is None and copy.path is None)
        )
    ):
        found = digest()
        if found is None:
            return Doubt(UNREAD_FILE_NOTE, path)
        if found != last.after_sha256:
            return Doubt(CHANGED_SINCE_NOTE)
    if copy.size is None:
        return None
    sha256 = None if digest is None else digest()
    if digest is not None and sha256 is None:
        return Doubt(UNREAD_FILE_NOTE, path)
    if copy.path is None or path is None:
        unsure = not steps or _gaps(trail, steps, history, whole=digest is not None)
        return _not_the_size(file.size, sha256, copy, steps, unsure=unsure)
    return _not_the_copy(_State(file.size, sha256, path), copy, steps, whole=digest is not None)


def _gaps(trail: Trail, steps: Sequence[Write], history: LibraryHistory, *, whole: bool) -> bool:
    """Whether the records of a song can miss a size: older writes kept none, and an Undo gave a
    file its old one back."""

    return not history.undone.isdisjoint(trail.keys) or any(
        step.before_size < 0
        or step.after_size is None
        or (whole and not (step.before_sha256 and step.after_sha256))
        for step in steps
    )


class _State(NamedTuple):
    """A song's file at one time: its size, its SHA-256, and a file that has its sound."""

    size: int
    sha256: str | None
    path: str | None


def _follows(step: Write, size: int, sha256: str | None, whole: bool) -> bool:
    """Whether ``step`` left a file of this size (and, for ``whole``, with these bytes)."""

    return step.after_size == size and (
        not whole or (sha256 is not None and step.after_sha256 == sha256)
    )


def _is_copy(size: int, sha256: str | None, copy: Copy, whole: bool) -> bool:
    return size == copy.size and (
        not whole or copy.digest is None or (sha256 is not None and sha256 == copy.digest())
    )


def _not_the_size(
    now: int, sha256: str | None, copy: Copy, steps: Sequence[Write], *, unsure: bool
) -> Doubt | None:
    """The same question when only the size (and the hash) of the copy is left to compare with.
    ``unsure``: the records can have gaps of their own, so a file of about its size is fine."""

    size, whole = now, sha256 is not None
    for step in steps:
        if _is_copy(size, sha256, copy, whole) or not _follows(step, size, sha256, whole):
            break
        size, sha256 = step.before_size, step.before_sha256
    if _is_copy(size, sha256, copy, whole):
        return None
    if not unsure:
        return Doubt(SMALLER_NOTE if size < (copy.size or 0) else CHANGED_SINCE_NOTE)
    if not _much_smaller(now, copy.size or 0) or _made_smaller(now, copy.size or 0, steps):
        return None
    return Doubt(SMALLER_NOTE)


def _not_the_copy(
    state: _State, copy: Copy, steps: Sequence[Write], *, whole: bool, remade: bool = False
) -> Doubt | None:
    """Why the song in ``state`` is not the one of its ``copy`` (None: it is).

    The app's ``steps`` (newest first) lead back from it, each from the size (for ``whole``: the
    bytes) that the one before it left. When they reach the copy, it is the copy's song. Where
    they stop, another program changed the file: then its sound is compared. New tags leave the
    sound as it is; what a conversion made has another one, so its original in the recovery
    folder speaks for it. ``remade``: ``state`` is what a conversion began with."""

    size, sha256, heard = state
    rest = list(steps)
    sounds = [(heard, _trims(rest))]
    while not _is_copy(size, sha256, copy, whole):
        if not rest or not _follows(rest[0], size, sha256, whole):
            break
        step = rest.pop(0)
        size, sha256 = step.before_size, step.before_sha256
        if step.remade and not step.trimmed:
            heard, remade = _original(step), True
            sounds.append((heard, _trims(rest)))
    else:
        return None
    same: bool | None = None
    for sound, trims in sounds:
        same = (
            None
            if sound is None or copy.path is None
            else same_sound(sound, copy.path, whole=whole, trims=trims)
        )
        if same:
            return None
    earlier = next((at for at, step in enumerate(rest) if step.remade and not step.trimmed), None)
    if earlier is not None:
        # Another program changed it after a conversion: its sound says nothing about the copy's.
        step = rest[earlier]
        began = _State(step.before_size, step.before_sha256, _original(step))
        doubt = _not_the_copy(began, copy, rest[earlier + 1 :], whole=whole, remade=True)
        if doubt is not None:
            return doubt
        if _much_smaller(size, step.after_size or 0):
            return Doubt(CHANGED_SINCE_NOTE)
        return Doubt(UNPROVEN_NOTE)
    if same is None and not remade:
        return Doubt(UNREAD_FILE_NOTE, copy.path)
    before = None if size == state.size and not remade else size
    if copy.size is not None and 0 <= size < copy.size:
        return Doubt(SMALLER_NOTE, size_before=before)
    return Doubt(UNPROVEN_NOTE) if same is None else Doubt(SOUND_NOTE, size_before=before)


def _trims(steps: Sequence[Write]) -> tuple[int, ...]:
    """How many bytes the sound can have had more before the repairs of a cut-off last frame."""

    found, total = [0], 0
    for step in steps:
        if step.trimmed:
            total += step.trimmed
            found.append(total)
        elif step.remade:
            break
    return tuple(found)


def _original(step: Write) -> str | None:
    """The recovery copy of the file before a repair or a conversion, while it is there."""

    return _set_aside(step.original, step.before_size)


def _set_aside(copy: str | None, size: int | None) -> str | None:
    """A file in the recovery folder, while it is there with its ``size``."""

    if not copy:
        return None
    path = platform_paths.managed_path(Path(copy))
    try:
        found = path.stat().st_size
    except OSError:
        return None
    return str(path) if size in (None, -1, found) else None


def _same(ours: str, theirs: str, depth: CompareDepth, size: int) -> tuple[bool | None, str | None]:
    """Whether two files of one ``size`` hold the same bytes (None: one of them does not open,
    with its path). By size alone they count as the same."""

    if depth == "sizes" or size == 0:
        return True, None
    first = _sha256(ours)
    if first is None:
        return None, ours
    second = _sha256(theirs)
    if second is None:
        return None, theirs
    return first == second, None


def _not_read(common: Mapping[str, Any], unread: Unread, **values: Any) -> Finding:
    return Finding(
        **{**common, "kind": "unreadable"},
        klass="not_compared",
        note=UNREAD_FOLDER_NOTE if unread.folder else UNREAD_FILE_NOTE,
        unread_path=unread.path,
        problem=unread.problem,
        **values,
    )


def _unproven(common: Mapping[str, Any], path: str, removal: Removal) -> Finding:
    """The app removed a file here, and nothing shows that it was this song."""

    return Finding(
        **{**common, "kind": "unreadable"},
        klass="not_compared",
        note=UNPROVEN_NOTE,
        unread_path=path,
        problem=NO_ORIGINAL,
        removal=removal.document(),
        recovery=recovery_state(removal),
    )


def _damaged(
    common: Mapping[str, Any], path: str, file: ListedFile, why: Doubt, *, moved: bool = True
) -> Finding:
    """A song that is not whole now, or that nothing shows to be (``path``: where it is).
    ``moved``: the app moved it there, or it is a kept copy."""

    return Finding(
        **{
            **common,
            "kind": "unreadable" if why.undecided else "changed" if file.size else "zero_length",
            "library_size": file.size,
        },
        klass="not_compared" if why.undecided else "unexpected",
        note=why.note,
        current_path=path if moved else None,
        unread_path=(why.unread or path) if why.undecided else None,
        problem={UNPROVEN_NOTE: NO_ORIGINAL, KEPT_UNPROVEN_NOTE: KEPT_UNPROVEN}.get(why.note),
        size_before=why.size_before,
    )


def _no_fingerprint(_path: str) -> None:
    """Without a tool for it no two encodings can be compared."""


def _at_once(_key: object, prove: Callable[[Fingerprints], Doubt | None]) -> Doubt | None:
    return prove(_no_fingerprint)


def classify_missing(
    index: int,
    library_path: str,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    present: _Present,
    *,
    depth: CompareDepth = "sizes",
    trail: Trail | None = None,
    hear: Hear = _at_once,
) -> Finding | str:
    """A mirror file whose song is not at its path: a finding or a counted class (``trail``:
    where that song went)."""

    if trail is None:
        trail = history.trails(path_key(library_path), present)[0]
    common: dict[str, Any] = {
        "index": index,
        "kind": "missing",
        "library_path": library_path,
        "mirror_path": mirror_path,
        "mirror_size": mirror.size,
        "library_size": None,
    }
    hidden = present.unread(trail.last)
    if hidden is not None:
        return _not_read(common, hidden)
    now = present.found(trail.last) if trail.here else None
    if now is not None:
        return _moved(common, trail, *now, mirror, mirror_path, history, depth)
    removal = trail.removal
    copy = _copy(mirror, mirror_path, depth)
    if removal is not None and removal.reason == "duplicate" and removal.kept_path:
        return _kept(common, trail, removal, copy, history, present, depth, hear)
    if removal is not None and removal.reason == "deleted":
        other = not_the_one_removed(trail, removal, copy, history, whole=depth == "hashes")
        if other is not None and other.undecided:
            return _unproven(common, library_path, removal)
        if other is not None:
            removal = None  # the song was gone before, and another one was removed here
    if removal is not None:
        return _removed(common, removal, present)
    if not history.was_seen(trail.keys):
        if _other_kind(library_path):
            return Finding(**common, klass="unexpected", note=OTHER_KIND_NOTE)
        return Finding(
            **common,
            klass="before_first_scan",
            note="The app never saw this file: it was gone before the first scan of its folder",
        )
    return Finding(
        **common,
        klass="unexpected",
        note=(TAKEN_NOTE if trail.taken else UNSEEN_NOTE),
    )


def _removed(
    common: Mapping[str, Any], removal: Removal, present: _Present, kept: str | None = None
) -> Finding:
    """A song that BeatNeat removed. That says what became of it, never that it is there."""

    state = recovery_state(removal)
    return Finding(
        **common,
        klass="removed_by_app",
        note={
            "unreadable": f"Removed by the app as unreadable ({removal.detail})",
            "duplicate": "Removed as a duplicate without a recorded kept copy",
        }.get(removal.reason, "Removed by the app (Library Delete)"),
        kept_path=kept,
        removal=removal.document(),
        recovery=state,
        restore_operation_id=_restorable(removal, state, present),
    )


def _kept(
    common: Mapping[str, Any],
    trail: Trail,
    removal: Removal,
    copy: Copy,
    history: LibraryHistory,
    present: _Present,
    depth: CompareDepth,
    hear: Hear,
) -> Finding:
    """A song that was removed as a duplicate. It is there when the copy that was kept is there,
    and proven now: by the records, or else by its sound."""

    kept = history.kept_copies(removal, present)
    last = kept[-1][1]
    state = recovery_state(removal)
    facts: dict[str, Any] = {
        "kept_path": removal.kept_path,
        "removal": removal.document(),
        "recovery": state,
        "restore_operation_id": _restorable(removal, state, present),
    }
    if hidden := present.unread(last.last):
        return _not_read(common, hidden, **facts)
    now = present.found(last.last) if last.here else None
    if now is None:
        if last.removal is not None and last.removal.reason != "duplicate":
            return _removed(common, last.removal, present, removal.kept_path)
        return Finding(
            **common,
            klass="unexpected",
            note="Removed as a duplicate, but the copy it kept is not in the Library",
            **facts,
        )
    other = not_the_one_removed(trail, removal, copy, history, whole=depth == "hashes", sure=True)
    lost = _kept_lost(kept, now, copy, history, other, depth, hear)
    if lost is not None and lost.note == UNSEEN_NOTE:
        return Finding(**common, klass="unexpected", note=UNSEEN_NOTE)
    if lost is not None:
        return replace(_damaged(common, *now, lost), **facts)
    return Finding(
        **common,
        klass="poorer_duplicate",
        note=(
            "Removed as a poorer duplicate; the copy it kept is in the Library"
            + (f" ({removal.detail})" if removal.detail else "")
        ),
        current_path=now[0],
        **facts,
    )


def _moved(
    common: Mapping[str, Any],
    trail: Trail,
    path: str,
    file: ListedFile,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    depth: CompareDepth,
) -> Finding | str:
    """A song the app moved to ``path``: counted when it is still whole there."""

    if file.size == 0 and mirror.size > 0:
        return _damaged(common, path, file, Doubt(EMPTY_NOTE))
    if file.size == mirror.size:
        same, unread = _same(path, mirror_path, depth, file.size)
        if same is None:
            return _damaged(common, path, file, Doubt(UNREAD_FILE_NOTE, unread))
        if same:
            return "moved_by_app"
    why = unaccounted(
        trail, file, _copy(mirror, mirror_path, depth), history, _digest(path, depth), path
    )
    return "moved_by_app" if why is None else _damaged(common, path, file, why)


def _copy(mirror: ListedFile, path: str, depth: CompareDepth) -> Copy:
    return Copy(mirror.size, path, _digest(path, depth))


def _until(steps: Sequence[Write], removal: Removal) -> list[Write]:
    """The steps before a removal. A later file at its place can have the same record."""

    since = time_text(removal.occurred_at)
    return [step for step in steps if step.occurred_at <= since]


def not_the_one_removed(
    trail: Trail,
    removal: Removal,
    copy: Copy,
    history: LibraryHistory,
    *,
    whole: bool,
    sure: bool = False,
) -> Doubt | None:
    """Why the file that the app removed was not the song of its ``copy`` (None: it was, as far as
    the records go; ``sure``: only when they prove it). A path can have had another song by then,
    under the same record."""

    if removal.size_bytes is None or copy.size is None:
        return Doubt(UNPROVEN_NOTE) if sure else None
    steps = _until(history.steps(trail), removal)
    sha256 = removal.sha256 if whole else None
    aside = _set_aside(removal.recovery_path, removal.size_bytes)
    if aside is not None and copy.path is not None:
        state = _State(removal.size_bytes, sha256, aside)
        return _not_the_copy(state, copy, steps, whole=whole and sha256 is not None)
    unsure = not sure and _gaps(trail, steps, history, whole=whole)
    doubt = _not_the_size(removal.size_bytes, sha256, copy, steps, unsure=unsure)
    return None if doubt is None else Doubt(UNPROVEN_NOTE)


# What the files of the song that is compared now hold: each is read whole only once.
_READ: ContextVar[dict[str, str | None] | None] = ContextVar("read", default=None)


@contextmanager
def _one_song() -> Iterator[None]:
    token = _READ.set({})
    try:
        yield
    finally:
        _READ.reset(token)


def _kept_lost(
    kept: Sequence[tuple[Removal, Trail]],
    now: tuple[str, ListedFile],
    copy: Copy,
    history: LibraryHistory,
    other: Doubt | None,
    depth: CompareDepth,
    hear: Hear,
) -> Doubt | None:
    """Why a kept copy does not stand for a backup copy (None: it is proven to). ``kept``: the
    removals that led to it, ``other``: why the removed file was not the backup copy's song."""

    path, file = now
    if file.size == 0 and copy.size:
        return Doubt(EMPTY_NOTE)
    if other is None and all(
        size is not None and history.untouched(trail, removal.occurred_at, size, date, digest)
        for (removal, trail), (size, date, digest) in zip(
            kept,
            [
                *(_as_removed(trail.removal) for _removal, trail in kept[:-1]),
                (file.size, file.mtime_ns, _digest(path, depth)),
            ],
            strict=True,
        )
    ):
        return None
    # The records don't say so: its sound must, as it is now. A length alone proves nothing.
    steps = history.steps(kept[-1][1])
    key = (path, copy.path, *(removal.operation_id for removal, _trail in kept))
    return hear(key, partial(_by_sound, kept, now, copy, steps, other))


@_one_song()
def _by_sound(
    kept: Sequence[tuple[Removal, Trail]],
    now: tuple[str, ListedFile],
    copy: Copy,
    steps: Sequence[Write],
    other: Doubt | None,
    fingerprint: Fingerprints,
) -> Doubt | None:
    """Why the sound of a kept copy is not proven to be the backup copy's (None: it is)."""

    (path, file), theirs = now, str(copy.path)
    state = _State(file.size, _sha256(path), path)
    if state.sha256 is None:
        return Doubt(UNREAD_FILE_NOTE, path)
    why = _not_the_copy(state, Copy(copy.size, theirs, partial(_sha256, theirs)), steps, whole=True)
    if why is None:
        return None
    same: bool | None = False  # copies with the same bytes of sound still have them
    if (
        other is not None
        or why.undecided
        or any(removal.detail not in _SAME_SOUND for removal, _trail in kept)
    ):
        same = same_recording(path, theirs, fingerprint)
    if same:
        return None
    if other is not None and same is False:
        return other if other.undecided else Doubt(UNSEEN_NOTE)
    unsure = same is None or kept[-1][1].unsure
    return Doubt(KEPT_UNPROVEN_NOTE if unsure else KEPT_CHANGED_NOTE)


def _as_removed(
    removal: Removal | None,
) -> tuple[int | None, None, Callable[[], str | None] | None]:
    """The size and the bytes that a file had when BeatNeat removed it."""

    if removal is None:
        return None, None, None
    return removal.size_bytes, None, (lambda: removal.sha256) if removal.sha256 else None


def _digest(path: str, depth: CompareDepth) -> Callable[[], str | None] | None:
    """Reads the file at ``path`` once, however often it is asked for."""

    return None if depth == "sizes" else partial(_sha256, path)


def _sha256(path: str) -> str | None:
    read = _READ.get()
    if read is None:
        return sha256_of(Path(path))
    if path not in read:
        read[path] = sha256_of(Path(path))
    return read[path]


@_one_song()
def classify(
    index: int,
    library_path: str,
    library: ListedFile | None,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    present: _Present,
    *,
    depth: CompareDepth = "sizes",
    hear: Hear = _at_once,
) -> Finding | str:
    """What became of the song of one mirror file: a finding or a counted class. ``hear`` compares
    the sound of a kept copy that the records don't prove.

    A path can have had several songs: one was renamed or lost, another got its name. All of them
    must be accounted for, unless the bytes say whose copy the mirror file is."""

    key = path_key(library_path)
    trails = history.trails(key, present)
    outcomes: list[Finding | str] = []
    for trail in trails:
        if library is not None and trail.here and trail.last == key:
            outcome = classify_present(
                index,
                library_path,
                library,
                mirror,
                mirror_path,
                history,
                depth=depth,
                trail=trail,
            )
        else:
            outcome = classify_missing(
                index,
                library_path,
                mirror,
                mirror_path,
                history,
                present,
                depth=depth,
                trail=trail,
                hear=hear,
            )
            if library is not None and isinstance(outcome, Finding) and outcome.kind == "missing":
                outcome = replace(outcome, library_size=library.size)  # another song's file
        outcomes.append(outcome)
    findings = [item for item in outcomes if not isinstance(item, str)]
    if len(outcomes) == 1 or not findings:
        return outcomes[0]
    copy = _sha256(mirror_path)
    pairs = list(zip(trails, outcomes, strict=True))
    owners = [
        outcome
        for trail, outcome in pairs
        if copy is not None
        and _has_had(trail, copy, mirror.size, history, present)
        and not (
            _had_later(trail, copy, mirror, history, present)
            and _has_its_own_copy(trail, library_path, mirror_path, history)
        )
    ] or [
        # No record has these bytes (another program wrote new tags). The sound tells as well.
        outcome
        for trail, outcome in pairs
        if _sounds_like(trail, mirror, mirror_path, history, present)
        and not _has_its_own_copy(trail, library_path, mirror_path, history)
    ]
    # Two songs with the same bytes, or the same sound: either file will do.
    if explained := next((item for item in owners if isinstance(item, str)), None):
        return explained
    owned = [item for item in owners if not isinstance(item, str)]
    if kept := next((item for item in owned if item.klass == "poorer_duplicate"), None):
        return kept
    worst = min(owned or findings, key=lambda item: _rank(item.document()))
    if worst.klass == "before_first_scan":  # the app saw another song here before this file
        return replace(worst, klass="unexpected", note=OUTSIDE_NOTE)
    return worst


def _has_had(
    trail: Trail, digest: str, size: int, history: LibraryHistory, present: _Present
) -> bool:
    """Whether the song of ``trail`` has these bytes, or had them before a write."""

    if trail.removal is not None and not trail.here:
        steps = _until(history.steps(trail), trail.removal)
        if digest == trail.removal.sha256:
            return True
    else:
        steps = history.steps(trail)
    if any(digest in (step.before_sha256, step.after_sha256) for step in steps):
        return True
    now = present.found(trail.last) if trail.here else None
    return now is not None and now[1].size == size and _sha256(now[0]) == digest


def _had_later(
    trail: Trail, digest: str, mirror: ListedFile, history: LibraryHistory, present: _Present
) -> bool:
    """Whether the song of ``trail`` got the bytes of a backup copy only after that copy was made:
    the copy is another song's then, and a program gave both the same tags."""

    now = present.found(trail.last) if trail.here else None
    since = None if now is None else now[1].mtime_ns
    for step in reversed(history.steps(trail)):
        if digest == step.after_sha256:
            since = step.after_modified_time_ns
            break
        if digest == step.before_sha256:
            return False
    return since is not None and mirror.mtime_ns + _DATE_STEP_NS < since


def _has_its_own_copy(
    trail: Trail, library_path: str, mirror_path: str, history: LibraryHistory
) -> bool:
    """Whether the song of ``trail`` came to this path from another one, and the backup has a file
    with other bytes there. Two files of a backup can have one sound: the song is that one then,
    and it can't stand for both."""

    ours, theirs = Path(library_path), Path(mirror_path)
    while ours.name and ours.name == theirs.name:
        ours, theirs = ours.parent, theirs.parent
    here, root = path_key(library_path), Path(path_key(str(ours)))
    for stay in history.places(trail):
        if stay.key == here:
            return False
        if Path(stay.key).is_relative_to(root):
            place = _spelled(theirs, Path(stay.key).relative_to(root).parts)
            if place is not None and _sha256(str(place)) != _sha256(mirror_path):
                return True
    return False


def _spelled(folder: Path, names: Iterable[str]) -> Path | None:
    """The file below ``folder`` with these ``names``, whatever their case."""

    try:
        for name in names:
            folder = next(
                entry for entry in folder.iterdir() if entry.name.casefold() == name.casefold()
            )
    except (OSError, StopIteration):
        return None
    return folder


def _sounds_like(
    trail: Trail,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    present: _Present,
) -> bool:
    """Whether the song of ``trail`` is there and has the sound of the copy, byte for byte. A
    removed one is in the recovery folder."""

    copy = _copy(mirror, mirror_path, "hashes")
    removal = None if trail.here else trail.removal
    if removal is not None:
        return (
            _set_aside(removal.recovery_path, removal.size_bytes) is not None
            and not_the_one_removed(trail, removal, copy, history, whole=True) is None
        )
    now = present.found(trail.last) if trail.here else None
    if now is None or not now[1].size:
        return False
    state = _State(now[1].size, _sha256(now[0]), now[0])
    return _not_the_copy(state, copy, history.steps(trail), whole=True) is None


def classify_present(
    index: int,
    library_path: str,
    library: ListedFile,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    *,
    depth: CompareDepth = "sizes",
    trail: Trail | None = None,
) -> Finding | str:
    """A mirror file with a Library file at its path: the same, or why it differs."""

    common: dict[str, Any] = {
        "index": index,
        "library_path": library_path,
        "mirror_path": mirror_path,
        "mirror_size": mirror.size,
        "library_size": library.size,
    }
    if mirror.size == 0:
        # Without bytes to compare with, nothing says that the song is whole.
        if library.size == 0:
            return Finding(**common, kind="zero_length", klass="unexpected", note=BOTH_EMPTY_NOTE)
        return replace(_not_read(common, Unread(mirror_path, False, "empty")), note=EMPTY_COPY_NOTE)
    if library.size == mirror.size:
        same, side = _same(library_path, mirror_path, depth, mirror.size)
        if same is None:
            # Neither "unchanged" nor "changed": one of them does not open.
            return _not_read(common, Unread(side or library_path, False, "unreadable"))
        if same:
            return "unchanged"
    return classify_changed(
        index, library_path, library, mirror, mirror_path, history, depth=depth, trail=trail
    )


def classify_changed(
    index: int,
    library_path: str,
    library: ListedFile,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    *,
    depth: CompareDepth = "sizes",
    trail: Trail | None = None,
) -> Finding | str:
    """A Library file whose size (or hash) differs from its mirror copy's."""

    key = path_key(library_path)
    if trail is None:
        trail = Trail((key,), here=True, record=history.record_of(key))
    common: dict[str, Any] = {
        "index": index,
        "library_path": library_path,
        "mirror_path": mirror_path,
        "mirror_size": mirror.size,
        "library_size": library.size,
    }
    if library.size == 0 and mirror.size > 0:
        return Finding(
            **common,
            kind="zero_length",
            klass="unexpected",
            note=EMPTY_NOTE,
        )
    # A song that came back to its first path may have been written elsewhere.
    if history.written_any([key]) or (trail.record in history.left and history.steps(trail)):
        why = unaccounted(
            trail,
            library,
            _copy(mirror, mirror_path, depth),
            history,
            _digest(library_path, depth),
            library_path,
        )
        if why is None:
            return "written_by_app"
        return _damaged(common, library_path, library, why, moved=False)
    first = history.first_seen(key)
    if first is None:
        if _other_kind(library_path):
            return Finding(**common, kind="changed", klass="unexpected", note=OTHER_KIND_NOTE)
        return Finding(
            **common,
            kind="changed",
            klass="before_first_scan",
            note="Changed, and the app has not scanned this file yet",
        )
    modified = datetime.fromtimestamp(library.mtime_ns / 1e9, tz=UTC)
    known = history.known.get(key)
    # An old date alone proves nothing: a damaged copy can keep it. The file must also have the
    # size the Library knows, with no change seen since.
    if modified < first and known is not None and not known.outside and known.size == library.size:
        return Finding(
            **common,
            kind="changed",
            klass="before_first_scan",
            note="Changed before the app's first scan (outside the app)",
        )
    return Finding(
        **common,
        kind="changed",
        klass="unexpected",
        note=OUTSIDE_NOTE,
    )


def let_go(*holders: list[Any] | dict[Any, Any] | set[Any]) -> None:
    """Empty long lists, dicts and sets a piece at a time. Python frees one that nobody holds any
    more in a single step, and until then no other thread runs: for 190,000 files the window
    stood still for 0.2 seconds."""

    for holder in holders:
        if isinstance(holder, list):
            while holder:
                del holder[-_FREED_AT_ONCE:]
                pause_for_gui()
        elif isinstance(holder, dict):
            while holder:
                holder.popitem()
                pause_for_gui()
        else:
            while holder:
                holder.pop()
                pause_for_gui()


def _listing_revision(
    items: Sequence[tuple[MirrorRoot, ListedFile]],
    libraries: Mapping[str, Mapping[str, ListedFile]],
) -> str:
    digest = hashlib.sha256()
    for pair, item in items:
        digest.update(repr(("mirror", pair.text, item.relative, item.size, item.mtime_ns)).encode())
    for root, listing in sorted(libraries.items()):
        for name in sorted(listing):
            item = listing[name]
            digest.update(repr(("library", root, name, item.size, item.mtime_ns)).encode())
    return digest.hexdigest()


def _matched(
    pair: MirrorRoot,
    listing: Mapping[str, ListedFile],
    library: Mapping[str, ListedFile],
    history: LibraryHistory,
) -> int:
    """How many files of a backup copy have the same place in the Library, now or in the app's
    records. Almost none: the folder is probably not a copy of this Library folder."""

    here = sum(name in library for name in listing)
    if here * MATCHED_AT_LEAST >= len(listing):
        return here
    root = Path(pair.library_root)
    return here + sum(
        path_key(str(root.joinpath(*PurePosixPath(item.relative).parts))) in history.seen
        for name, item in listing.items()
        if name not in library
    )


def _holds(folder: str, other: str) -> bool:
    """Whether ``other`` is ``folder`` or inside it."""

    above, below = path_key(folder).rstrip("\\/"), path_key(other).rstrip("\\/")
    return below == above or below.startswith(above + os.sep)


class _NotHeard(Exception):
    """A song waits for the sound of its kept copy."""

    def __init__(self, key: object, prove: Callable[[Fingerprints], Doubt | None]) -> None:
        super().__init__(key)
        self.key, self.prove = key, prove


class _Judged:
    """The songs of a pass, a few hundred at a time. Those that wait for a sound are heard
    together, side by side, and every song is counted in its turn: a stopped comparison goes on
    from the first that was not."""

    def __init__(
        self,
        result: Comparison,
        fingerprint: Fingerprints,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
    ) -> None:
        self._result, self._fingerprint = result, fingerprint
        self._is_cancelled, self._progress = is_cancelled, progress
        self._songs: list[tuple[int, Callable[[], Finding | str], Finding | str | _NotHeard]] = []
        self._heard: dict[object, Doubt | None] = {}
        self._count = 0

    def __len__(self) -> int:
        return len(self._songs)

    def hear(self, key: object, prove: Callable[[Fingerprints], Doubt | None]) -> Doubt | None:
        if key not in self._heard:
            raise _NotHeard(key, prove)
        return self._heard[key]

    def add(self, index: int, judge: Callable[[], Finding | str]) -> None:
        self._songs.append((index, judge, self._outcome(judge)))

    @staticmethod
    def _outcome(judge: Callable[[], Finding | str]) -> Finding | str | _NotHeard:
        try:
            return judge()
        except _NotHeard as waits:
            return waits.with_traceback(None)

    def settle(self, total: int) -> bool:
        """Count the songs (False: stopped before the last of them)."""

        while waiting := [item[2] for item in self._songs if isinstance(item[2], _NotHeard)]:
            heard = len(self._heard)
            answers = ordered_reads(
                lambda song: song.prove(self._fingerprint), waiting, stop=self._is_cancelled
            )
            for song, doubt in zip(waiting, answers, strict=False):
                self._heard[song.key] = doubt
                self._count += 1
                if self._progress is not None:
                    text = f"Comparing the sound of kept copies: {self._count:,}"
                    self._progress(self._songs[-1][0], total, text)
            if len(self._heard) == heard:
                break  # stopped
            self._songs = [
                (index, judge, self._outcome(judge) if isinstance(outcome, _NotHeard) else outcome)
                for index, judge, outcome in self._songs
            ]
        result = self._result
        for index, _judge, outcome in self._songs:
            if isinstance(outcome, _NotHeard):
                result.stopped, result.next_offset = True, index
                break
            if isinstance(outcome, str):
                result.counts[outcome] += 1
            else:
                result.counts[outcome.klass] += 1
                result.counts[f"kind_{outcome.kind}"] += 1
                result.findings.append(outcome)
        self._songs.clear()
        self._heard.clear()
        return not result.stopped


def _named_file(root: Path, path: Path) -> ListedFile | Unread | None:
    """Read just this name, refusing links and junctions including in its parent chain."""
    if not path.is_relative_to(root) or not wanted(path.name):
        return Unread(str(path), False, "unreadable")
    current = root
    try:
        for name in ("", *path.relative_to(root).parts):
            current = current / name
            info = current.lstat()
            if (
                stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                return Unread(str(path), False, LINK)
            if current != path and not stat.S_ISDIR(info.st_mode):
                return Unread(str(path), False, "unreadable")
        if stat.S_ISREG(info.st_mode):
            return ListedFile(path.name, info.st_size, info.st_mtime_ns)
    except FileNotFoundError:
        if current == path:
            return None
    except OSError as error:
        return Unread(str(path), False, _problem(error))
    return Unread(str(path), False, "unreadable")


def compare_selected(
    pairs: Sequence[MirrorRoot],
    paths: Sequence[Path],
    *,
    depth: CompareDepth,
    start: int,
    previous_listing_revision: str,
    is_cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int, str], None] | None,
) -> Comparison:
    """Compare today's names only. No folder walks, history guesses or album restore units."""
    result = Comparison()
    digest = hashlib.sha256()
    copies: Counter[MirrorRoot] = Counter()
    matched: Counter[MirrorRoot] = Counter()
    items: list[
        tuple[Path, str | None, ListedFile | Unread | None, ListedFile | Unread | None]
    ] = []
    for index, path in enumerate(paths):
        pause_for_gui()
        if is_cancelled and is_cancelled():
            result.stopped, result.next_offset = True, 0
            return result
        if progress and index % 100 == 0:
            progress(index, len(paths), "Comparing with the backup copies")
        matches = mirror_paths(str(path), pairs)
        if not matches:
            items.append((path, None, None, None))
        for pair, target in matches:
            copies[pair] += 1
            ours = _named_file(Path(pair.library_root), path)
            theirs = _named_file(Path(pair.mirror_root), Path(target))
            if isinstance(theirs, ListedFile):
                matched[pair] += 1
            digest.update(repr((path, target, ours, theirs)).encode())
            items.append((path, target, ours, theirs))
    result.listed = len(items)
    result.mirrors = [
        dict(
            library_root=pair.library_root,
            mirror_root=pair.mirror_root,
            files=count,
            matched=matched[pair],
            skipped=None,
        )
        for pair, count in copies.items()
    ]
    result.listing_revision = digest.hexdigest()
    if result.listing_revision == previous_listing_revision:
        result.start_offset = start
    for index, (path, target_name, library, mirror) in enumerate(items):
        if index < result.start_offset:
            continue
        pause_for_gui()
        if is_cancelled and is_cancelled():
            result.stopped, result.next_offset = True, index
            return result
        if progress and (index % 100 == 0 or depth == "hashes"):
            progress(index, len(items), "Comparing with the backup copies")
        common: dict[str, Any] = dict(
            index=index,
            library_path=str(path),
            mirror_path=target_name,
            mirror_size=mirror.size if isinstance(mirror, ListedFile) else None,
            library_size=library.size if isinstance(library, ListedFile) else None,
        )
        finding: Finding
        if isinstance(library, Unread):
            finding = _not_read(common, library)
        elif isinstance(mirror, Unread):
            finding = _not_read(common, mirror)
        elif not mirror or not target_name:
            finding = _not_read(common, Unread(target_name or str(path), False, "no_copy"))
        elif not mirror.size:
            finding = replace(
                _not_read(common, Unread(target_name, False, "empty")), note=EMPTY_COPY_NOTE
            )
        elif library is None:
            finding = Finding(
                **common, kind="missing", klass="unexpected", note="Only in the backup"
            )
        elif not library.size:
            finding = Finding(**common, kind="zero_length", klass="unexpected", note=EMPTY_NOTE)
        else:
            if library.size == mirror.size:
                same, side = _same(str(path), target_name, depth, mirror.size)
                if same:
                    result.counts["unchanged"] += 1
                    continue
                if same is None:
                    result.findings.append(
                        _not_read(common, Unread(side or str(path), False, "unreadable"))
                    )
                    continue
            finding = Finding(
                **common, kind="changed", klass="unexpected", note="The backup copy is different"
            )
        result.findings.append(finding)
    if progress:
        progress(len(items), len(items), "Comparing with the backup copies")
    return result


def compare(
    pairs: Sequence[MirrorRoot],
    history: LibraryHistory,
    *,
    depth: CompareDepth = "sizes",
    library_roots: Iterable[Path] = (),
    start: int = 0,
    previous_listing_revision: str | None = None,
    fingerprint: Fingerprints = _no_fingerprint,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> Comparison:
    """Compare every pair (see the module). ``start`` skips the first files of the listing (a
    Continue after a Stop); the findings carry their position in it (``index``). ``fingerprint``
    reads the sound of a whole file."""

    listings: list[list[Any] | dict[Any, Any]] = []
    try:
        return _compare(
            pairs,
            history,
            listings,
            depth=depth,
            library_roots=library_roots,
            start=start,
            previous_listing_revision=previous_listing_revision,
            fingerprint=fingerprint,
            is_cancelled=is_cancelled,
            progress=progress,
        )
    finally:
        let_go(*listings)


def _compare(
    pairs: Sequence[MirrorRoot],
    history: LibraryHistory,
    listings: list[list[Any] | dict[Any, Any]],
    *,
    depth: CompareDepth,
    library_roots: Iterable[Path],
    start: int,
    previous_listing_revision: str | None,
    fingerprint: Fingerprints,
    is_cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int, str], None] | None,
) -> Comparison:
    """The comparison itself; ``listings`` gets every long list it makes, for ``let_go``."""

    result = Comparison(start_offset=start, listing_revision=previous_listing_revision)
    if progress is not None:
        progress(0, 0, "Listing the mirror folders")
    mirrors: list[tuple[MirrorRoot, dict[str, ListedFile]]] = []
    read: list[dict[str, Any]] = []
    unread_copies: list[tuple[MirrorRoot, Unread]] = []
    for pair in pairs:
        # An unreachable folder (a share that does not answer) would make every file look
        # missing: the pair is left out and reported instead.
        problem = (
            "mirror_unreachable"
            if not Path(pair.mirror_root).is_dir()
            else "library_unreachable"
            if not Path(pair.library_root).is_dir()
            else None
        )
        if problem is not None:
            result.mirrors.append(
                {
                    "library_root": pair.library_root,
                    "mirror_root": pair.mirror_root,
                    "files": 0,
                    "skipped": problem,
                }
            )
            result.counts[problem] += 1
            continue
        unread: list[Unread] = []
        system: list[str] = []
        listing = list_audio(
            Path(pair.mirror_root), is_cancelled=is_cancelled, unread=unread, system=system
        )
        if listing is None:
            result.stopped = True
            result.next_offset = start
            return result
        listings.append(listing)
        read.append(
            {
                "library_root": pair.library_root,
                "mirror_root": pair.mirror_root,
                "files": len(listing),
                "skipped": None,
                "system_folders": system,
            }
        )
        result.mirrors.append(read[-1])
        mirrors.append((pair, listing))
        unread_copies.extend((pair, item) for item in unread)
    if progress is not None:
        progress(0, 0, "Listing the Library")
    folders = [str(root) for root in library_roots]
    for root in folders:
        if not any(_holds(pair.library_root, root) for pair in pairs):
            # Nothing says whether a song of this folder is missing.
            result.mirrors.append(
                {"library_root": root, "mirror_root": None, "files": 0, "skipped": "no_backup"}
            )
            result.counts["no_backup"] += 1
    roots = list(dict.fromkeys([*(pair.library_root for pair, _listing in mirrors), *folders]))
    libraries: dict[str, dict[str, ListedFile]] = {}
    unread_library: list[Unread] = []
    for root in roots:
        listing = list_audio(Path(root), is_cancelled=is_cancelled, unread=unread_library)
        if listing is None:
            result.stopped = True
            result.next_offset = start
            return result
        listings.append(listing)
        libraries[root] = listing
    present = _Present(libraries, unread_library)
    items = [(pair, listing[name]) for pair, listing in mirrors for name in sorted(listing)]
    listings += [present.keys, items]
    if previous_listing_revision is not None:
        result.listing_revision = _listing_revision(items, libraries)
        if result.listing_revision != previous_listing_revision:
            start = result.start_offset = 0
    total = len(items)
    result.listed = total
    for facts, (pair, listing) in zip(read, mirrors, strict=True):
        facts["matched"] = _matched(pair, listing, libraries[pair.library_root], history)
    songs = _Judged(result, fingerprint, is_cancelled, progress)
    for index, (pair, mirror) in enumerate(items):
        if index < start:
            continue
        pause_for_gui()
        if len(songs) >= _AT_ONCE and not songs.settle(total):
            return result
        if is_cancelled is not None and is_cancelled():
            if songs.settle(total):
                result.stopped, result.next_offset = True, index
            return result
        if progress is not None and (index % 500 == 0 or depth == "hashes"):
            progress(index, total, "Comparing with the backup copies")
        parts = PurePosixPath(mirror.relative).parts
        library_path = str(Path(pair.library_root).joinpath(*parts))
        mirror_path = str(Path(pair.mirror_root).joinpath(*parts))
        library = libraries[pair.library_root].get(listed_key(mirror.relative))
        songs.add(
            index,
            partial(
                classify,
                index,
                library_path,
                library,
                mirror,
                mirror_path,
                history,
                present,
                depth=depth,
                hear=songs.hear,
            ),
        )
    if not songs.settle(total):
        return result
    # Named after the files: how many songs such a place holds is not known.
    for position, (pair, item) in enumerate(unread_copies):
        relative = Path(item.path).relative_to(Path(pair.mirror_root))
        result.counts["not_compared"] += 1
        result.counts["kind_unreadable"] += 1
        result.findings.append(
            _not_read(
                {
                    "index": total + position,
                    "library_path": str(Path(pair.library_root) / relative),
                    "mirror_path": item.path,
                    "mirror_size": None,
                    "library_size": None,
                },
                item,
            )
        )
    result.unread_places = len(unread_copies)
    if progress is not None:
        progress(total, total, "Comparing with the backup copies")
    return result


def one_per_song(findings: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The findings with one row for each Library path (documents of :class:`Finding`).

    A song missing in two backup copies is one missing song: the row names every copy of it
    (``copies``), and says the worst that was found."""

    songs: dict[str, list[Mapping[str, Any]]] = {}
    for item in findings:
        pause_for_gui()
        songs.setdefault(path_key(str(item["library_path"])), []).append(item)
    result = []
    for same in songs.values():
        pause_for_gui()
        first = min(same, key=_rank) if len(same) > 1 else same[0]
        copies: dict[str, dict[str, Any]] = {}
        for item in same:
            for copy in item.get("copies") or (item,):
                if copy.get("mirror_path"):
                    copies.setdefault(
                        str(copy["mirror_path"]),
                        {"mirror_path": copy["mirror_path"], "mirror_size": copy["mirror_size"]},
                    )
        result.append({**first, "copies": list(copies.values())})
    let_go(songs)
    return result


def _rank(item: Mapping[str, Any]) -> tuple[int, int, int]:
    return (
        FINDING_CLASSES.index(str(item["class"])),
        _KIND_ORDER.index(str(item["kind"])),
        int(item.get("index") or 0),
    )


def place_taken(item: Mapping[str, Any]) -> bool:
    """Whether a missing song's place belongs to another song now (a finding's document)."""

    return item.get("kind") == "missing" and item.get("library_size") is not None


def compare_again(
    findings: Sequence[Mapping[str, Any]],
    library_roots: Sequence[str],
    read_history: Callable[[], LibraryHistory],
    *,
    depth: CompareDepth = "sizes",
    fingerprint: Fingerprints = _no_fingerprint,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[dict[str, Any]]:
    """The ``findings`` (documents of a comparison) that still stand, as they are now.

    The mirror copies are taken as the comparison listed them. A Library root that does not
    answer raises ``OSError``: its files would all look missing. The records are read only when
    a file still differs."""

    roots = [root for root in library_roots if not Path(root).is_dir()]
    result: list[dict[str, Any]] = []
    history: LibraryHistory | None = None
    present: PresentNow | None = None
    for position, item in enumerate(findings):
        if is_cancelled is not None and is_cancelled():
            break
        if progress is not None:
            progress(position, len(findings), "Comparing the changed files again")
        path = Path(str(item["library_path"]))
        if away := next((root for root in roots if path.is_relative_to(root)), None):
            raise OSError(f"The Library folder {away} does not answer.")
        copies = [
            copy
            for copy in item.get("copies") or (item,)
            if copy.get("mirror_path") and copy.get("mirror_size") is not None
        ]
        index = int(item.get("index") or 0)
        now = _stat(path)
        if isinstance(now, Unread) or not copies:
            # Nothing new can be said of it. Only a file that is back needs no backup copy.
            back = isinstance(now, ListedFile) and now.size and item.get("kind") == "missing"
            if not back or place_taken(item):
                result.append(dict(item))
            continue
        again = []
        for copy in copies:
            mirror_path, size = str(copy["mirror_path"]), int(copy["mirror_size"])
            mirror = ListedFile(relative=path.name, size=size, mtime_ns=0)
            # Another song had the place: its size alone says nothing.
            how: CompareDepth = "hashes" if place_taken(item) else depth
            if (
                now is not None
                and now.size == size > 0
                and _same(str(path), mirror_path, how, size)[0]
            ):
                continue
            if history is None or present is None:
                history = read_history()
                removals = [removal for found in history.removals.values() for removal in found]
                present = PresentNow(
                    history,
                    [
                        *(str(entry["library_path"]) for entry in findings),
                        *(removal.path for removal in removals),
                        *(removal.kept_path for removal in removals if removal.kept_path),
                    ],
                )
            outcome = classify(
                index,
                str(path),
                now,
                mirror,
                mirror_path,
                history,
                present,
                depth=depth,
                hear=lambda _key, prove: prove(fingerprint),
            )
            if not isinstance(outcome, str):
                again.append(outcome.document())
        result.extend(one_per_song(again))
    return result


__all__ = [
    "CLASS_LABELS",
    "COUNTED_CLASSES",
    "FINDING_CLASSES",
    "KINDS",
    "KIND_LABELS",
    "MATCHED_AT_LEAST",
    "CompareDepth",
    "Comparison",
    "Copy",
    "Doubt",
    "Finding",
    "ListedFile",
    "PresentNow",
    "Unread",
    "classify",
    "classify_changed",
    "classify_missing",
    "classify_present",
    "compare",
    "compare_again",
    "let_go",
    "list_audio",
    "one_per_song",
    "place_taken",
    "sha256_of",
    "unaccounted",
    "wanted",
]
