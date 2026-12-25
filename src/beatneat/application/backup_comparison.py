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
  changed that path and the file is still as it was left (counted). ``_unaccounted`` decides that:
  its size is the one the Library last recorded, no scan saw it changed outside since, and a file
  much smaller than its copy was made smaller by the app's own writes. **Gone before the first
  scan** when it changed before the app first saw the file (its modification time is older than
  the record's first scan) or the app never scanned it; otherwise an **unexpected** ``changed``
  finding;
* no Library file: the app's records are followed (``application/library_history``):
  - a rename or move the app made leads to a Library file that is still whole: **moved by the
    app** (counted); a damaged one is an unexpected finding with its path now (``current_path``);
  - a managed removal: a **poorer duplicate** when it was a duplicate copy's removal and the copy
    it kept is in the Library, still as the app left it; **removed by the app** for any other
    removal (Library Delete, an unreadable file); **unexpected** when the kept copy is gone or
    damaged too;
  - no removal and the app never saw the path: **gone before the first scan**;
  - no removal although the app saw the file: **unexpected**.

**Left out** (0.9.9): a backup folder that does not open, an entry that cannot be read, a link
(never followed) and a file whose Library side is in such a place are findings of their own
(``not_compared``, kind ``unreadable``, with ``unread_path`` and ``problem``). What was not looked
into is never counted as fine. Only the app's own working copies, the operating system's folders
at the top of a drive and a Mac's ``._`` note files are left out without a word.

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
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.application.library_history import (
    LibraryHistory,
    Removal,
    path_key,
    recovery_state,
)
from beatneat.audio.media import is_library_directory_name, is_supported_media_path
from beatneat.audio.unsupported_audio import unsupported_audio_format
from beatneat.domain.genre_restore import MirrorRoot

if TYPE_CHECKING:
    from beatneat.application.credits_audit import JournalWrite

type CompareDepth = Literal["sizes", "hashes"]
FINDING_CLASSES: Final = (
    "unexpected",
    "not_compared",
    "removed_by_app",
    "poorer_duplicate",
    "before_first_scan",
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
# What a finding's note says (its own words are the class and the kind).
EMPTY_NOTE: Final = "The Library file is empty (0 bytes); the mirror copy has its bytes"
CHANGED_SINCE_NOTE: Final = "Changed since the write"
SMALLER_NOTE: Final = "Smaller file"
KEPT_CHANGED_NOTE: Final = "Changed outside BeatNeat"
UNREAD_FOLDER_NOTE: Final = "The album folder could not be checked."
UNREAD_FILE_NOTE: Final = "The track could not be read."
# ``problem`` of a link: links are never followed.
LINK: Final = "link"
_CHUNK: Final = 1_048_576
_REPARSE_POINT: Final = 0x400
_DIRECTORY: Final = 0x10
# The app's own working copies beside a song carry an operation id in a name that starts with
# "." (``domain/path_limits.bounded_operation_name``, a conversion's ".convert-<id>" folder).
_WORKING_NAME: Final = re.compile(r"\A\.(?:.*[.-])?[0-9a-f]{16,64}(?:[.-]|\Z)", re.IGNORECASE)
# The operating system's own folders at the top of a drive: never part of a backup copy.
_SYSTEM_FOLDERS: Final = re.compile(
    r"\A(?:system volume information|\$recycle\.bin|recycler|lost\+found|\.trash-\d+|\.trashes"
    r"|\.spotlight-v100|\.fseventsd|\.documentrevisions-v100|\.temporaryitems)\Z",
    re.IGNORECASE,
)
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
    return is_supported_media_path(name) or unsupported_audio_format(name) is not None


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
) -> dict[str, ListedFile] | None:
    """Every audio file below ``root`` by its relative path (``/``, case folded), from the
    folder listings alone (links never followed; None when cancelled). What could not be
    looked into is added to ``unread``."""

    found: dict[str, ListedFile] = {}
    skipped = [] if unread is None else unread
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
                    if is_working_name(name) or (folder == root and _SYSTEM_FOLDERS.match(name)):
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
            found[relative.casefold()] = ListedFile(relative, info.st_size, info.st_mtime_ns)
    return found


def _attributes(entry: os.DirEntry[str]) -> int:
    return int(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0))


def _problem(error: OSError) -> str:
    return error.strerror or type(error).__name__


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


def _restorable(removal: Removal, state: str, present: _Present) -> str | None:
    if state != "present" or present(path_key(removal.path)):
        return None
    return removal.operation_id


def _much_smaller(size: int, whole: int) -> bool:
    """More than a tenth smaller: more than new tags usually take away."""

    return size * 10 < whole * 9


def _made_smaller(size: int, copy_size: int, writes: Sequence[JournalWrite]) -> bool:
    """Whether the app's own writes (newest first) made a file so much smaller than its copy: it
    was whole at the first of them, and no step between them lost a part."""

    if not writes or _much_smaller(size, writes[0].after_size or 0):
        return False
    sizes = {value for write in writes for value in (write.before_size, write.after_size)}
    if copy_size not in sizes and _much_smaller(writes[-1].before_size, copy_size):
        return False
    return not any(
        _much_smaller(later.before_size, earlier.after_size or 0)
        for later, earlier in pairwise(writes)
    )


def _unaccounted(
    keys: Sequence[str],
    file: ListedFile,
    copy_size: int | None,
    history: LibraryHistory,
    digest: Callable[[], str | None] | None,
) -> str | None:
    """Why ``file`` is not as the app left it (None: the records account for it). ``keys`` are
    the paths the records led it through, the present one last.

    A recorded write alone proves nothing about the file now. Its size must be the one the
    Library recorded last with no change seen outside since, or the last write's. ``digest``
    reads the file: by hash, its bytes must also be the ones the last write left."""

    key = keys[-1]
    # A conversion or a repair on the way: other rules hold for the size than for new tags.
    reshaped = any(item in history.reshaped for item in keys)
    known = history.known.get(key)
    as_known = known is not None and known.size == file.size and not known.outside
    smaller = copy_size is not None and _much_smaller(file.size, copy_size)
    if as_known and not smaller and digest is None:
        return None
    writes = history.writes(key)
    last = writes[0] if writes else None
    as_written = last is not None and last.after_size == file.size
    left_so = as_known or as_written or file.size in history.reshaped.get(key, ())
    if not left_so and (known is not None or last is not None):
        return CHANGED_SINCE_NOTE
    if (
        digest is not None
        and last is not None
        and as_written
        and last.after_sha256
        and key not in history.reshaped
        and (
            known is None
            or not as_known
            or last.after_modified_time_ns in (None, known.modified_time_ns)
        )
    ):
        found = digest()
        if found is None:
            return UNREAD_FILE_NOTE
        if found != last.after_sha256:
            return CHANGED_SINCE_NOTE
    if smaller and not reshaped and not _made_smaller(file.size, copy_size or 0, writes):
        return SMALLER_NOTE
    return None


def _same(ours: str, theirs: str, depth: CompareDepth, size: int) -> tuple[bool | None, str | None]:
    """Whether two files of one ``size`` hold the same bytes (None: one of them does not open,
    with its path). By size alone they count as the same."""

    if depth == "sizes" or size == 0:
        return True, None
    first = sha256_of(Path(ours))
    if first is None:
        return None, ours
    second = sha256_of(Path(theirs))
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


def _damaged(common: Mapping[str, Any], path: str, file: ListedFile, why: str) -> Finding:
    """A song the app moved, or a kept copy, that is not whole now (``path``: where it is)."""

    unreadable = why == UNREAD_FILE_NOTE
    return Finding(
        **{
            **common,
            "kind": "unreadable" if unreadable else "changed" if file.size else "zero_length",
            "library_size": file.size,
        },
        klass="not_compared" if unreadable else "unexpected",
        note=why,
        current_path=path,
        unread_path=path if unreadable else None,
    )


def classify_missing(
    index: int,
    library_path: str,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    present: _Present,
    *,
    depth: CompareDepth = "sizes",
) -> Finding | str:
    """A mirror file with no Library file at its path: a finding or a counted class."""

    key = path_key(library_path)
    chain = history.chain(key, present)
    common: dict[str, Any] = {
        "index": index,
        "kind": "missing",
        "library_path": library_path,
        "mirror_path": mirror_path,
        "mirror_size": mirror.size,
        "library_size": None,
    }
    hidden = present.unread(chain[-1])
    if hidden is not None:
        return _not_read(common, hidden)
    now = present.found(chain[-1]) if len(chain) > 1 else None
    if now is not None:
        return _moved(common, chain, *now, mirror, mirror_path, history, depth)
    removal = history.removal_of(chain)
    if removal is not None:
        state = recovery_state(removal)
        restore = _restorable(removal, state, present)
        if removal.reason == "duplicate":
            kept = removal.kept_path
            kept_chain = history.chain(path_key(kept), present) if kept else []
            hidden = present.unread(kept_chain[-1]) if kept_chain else None
            if hidden is not None:
                return _not_read(
                    common,
                    hidden,
                    kept_path=kept,
                    removal=removal.document(),
                    recovery=state,
                    restore_operation_id=restore,
                )
            kept_now = present.found(kept_chain[-1]) if kept_chain else None
            if kept_now is not None:
                kept_path, kept_file = kept_now
                lost = _kept_lost(kept_chain[-1], kept_path, kept_file, mirror, history, depth)
                if lost is not None:
                    return replace(
                        _damaged(common, kept_path, kept_file, lost),
                        kept_path=kept,
                        removal=removal.document(),
                        recovery=state,
                        restore_operation_id=restore,
                    )
                return Finding(
                    **common,
                    klass="poorer_duplicate",
                    note=(
                        "Removed as a poorer duplicate; the copy it kept is in the Library"
                        + (f" ({removal.detail})" if removal.detail else "")
                    ),
                    current_path=kept_path,
                    kept_path=kept,
                    removal=removal.document(),
                    recovery=state,
                    restore_operation_id=restore,
                )
            return Finding(
                **common,
                klass="unexpected",
                note=(
                    "Removed as a duplicate, but the copy it kept is not in the Library"
                    if kept
                    else "Removed as a duplicate without a recorded kept copy"
                ),
                kept_path=kept,
                removal=removal.document(),
                recovery=state,
                restore_operation_id=restore,
            )
        why = (
            f"Removed by the app as unreadable ({removal.detail})"
            if removal.reason == "unreadable"
            else "Removed by the app (Library Delete)"
        )
        return Finding(
            **common,
            klass="removed_by_app",
            note=why,
            removal=removal.document(),
            recovery=state,
            restore_operation_id=restore,
        )
    if not history.was_seen(chain):
        return Finding(
            **common,
            klass="before_first_scan",
            note="The app never saw this file: it was gone before the first scan of its folder",
        )
    return Finding(
        **common,
        klass="unexpected",
        note="The app saw this file, and no removal or move is recorded",
    )


def _moved(
    common: Mapping[str, Any],
    keys: Sequence[str],
    path: str,
    file: ListedFile,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    depth: CompareDepth,
) -> Finding | str:
    """A song the app moved to ``path``: counted when it is still whole there."""

    if file.size == 0 and mirror.size > 0:
        return _damaged(common, path, file, EMPTY_NOTE)
    if file.size == mirror.size:
        same, unread = _same(path, mirror_path, depth, file.size)
        if same is None:
            return replace(
                _damaged(common, path, file, UNREAD_FILE_NOTE), unread_path=unread or path
            )
        if same:
            return "moved_by_app"
    why = _unaccounted(keys, file, mirror.size, history, _digest(path, depth))
    return "moved_by_app" if why is None else _damaged(common, path, file, why)


def _kept_lost(
    key: str,
    path: str,
    file: ListedFile,
    mirror: ListedFile,
    history: LibraryHistory,
    depth: CompareDepth,
) -> str | None:
    """Why the copy a duplicate removal kept no longer stands for the removed one."""

    if file.size == 0 and mirror.size > 0:
        return EMPTY_NOTE
    why = _unaccounted([key], file, None, history, _digest(path, depth))
    return KEPT_CHANGED_NOTE if why == CHANGED_SINCE_NOTE else why


def _digest(path: str, depth: CompareDepth) -> Callable[[], str | None] | None:
    return None if depth == "sizes" else lambda: sha256_of(Path(path))


def classify_changed(
    index: int,
    library_path: str,
    library: ListedFile,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    *,
    depth: CompareDepth = "sizes",
) -> Finding | str:
    """A Library file whose size (or hash) differs from its mirror copy's."""

    key = path_key(library_path)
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
    if history.written_any([key]):
        why = _unaccounted([key], library, mirror.size, history, _digest(library_path, depth))
        if why is None:
            return "written_by_app"
        unreadable = why == UNREAD_FILE_NOTE
        return Finding(
            **common,
            kind="unreadable" if unreadable else "changed",
            klass="not_compared" if unreadable else "unexpected",
            note=why,
            unread_path=library_path if unreadable else None,
        )
    first = history.first_seen(key)
    if first is None:
        return Finding(
            **common,
            kind="changed",
            klass="before_first_scan",
            note="Changed, and the app has not scanned this file yet",
        )
    modified = datetime.fromtimestamp(library.mtime_ns / 1e9, tz=UTC)
    if modified < first:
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
        note="Changed after the app's first scan, and no write is recorded",
    )


def _listing_revision(
    items: Sequence[tuple[MirrorRoot, ListedFile]],
    libraries: Mapping[str, Mapping[str, ListedFile]],
) -> str:
    digest = hashlib.sha256()
    for pair, item in items:
        digest.update(repr(("mirror", pair.text, item.relative, item.size, item.mtime_ns)).encode())
    for root, listing in sorted(libraries.items()):
        for name, item in sorted(listing.items()):
            digest.update(repr(("library", root, name, item.size, item.mtime_ns)).encode())
    return digest.hexdigest()


def compare(
    pairs: Sequence[MirrorRoot],
    history: LibraryHistory,
    *,
    depth: CompareDepth = "sizes",
    library_roots: Iterable[Path] = (),
    start: int = 0,
    previous_listing_revision: str | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> Comparison:
    """Compare every pair (see the module). ``start`` skips the first files of the listing (a
    Continue after a Stop); the findings carry their position in it (``index``)."""

    result = Comparison(start_offset=start, listing_revision=previous_listing_revision)
    if progress is not None:
        progress(0, 0, "Listing the mirror folders")
    mirrors: list[tuple[MirrorRoot, dict[str, ListedFile]]] = []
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
        listing = list_audio(Path(pair.mirror_root), is_cancelled=is_cancelled, unread=unread)
        if listing is None:
            result.stopped = True
            result.next_offset = start
            return result
        result.mirrors.append(
            {
                "library_root": pair.library_root,
                "mirror_root": pair.mirror_root,
                "files": len(listing),
                "skipped": None,
            }
        )
        mirrors.append((pair, listing))
        unread_copies.extend((pair, item) for item in unread)
    if progress is not None:
        progress(0, 0, "Listing the Library")
    roots = list(
        dict.fromkeys(
            [
                *(pair.library_root for pair, _listing in mirrors),
                *(str(root) for root in library_roots),
            ]
        )
    )
    libraries: dict[str, dict[str, ListedFile]] = {}
    unread_library: list[Unread] = []
    for root in roots:
        listing = list_audio(Path(root), is_cancelled=is_cancelled, unread=unread_library)
        if listing is None:
            result.stopped = True
            result.next_offset = start
            return result
        libraries[root] = listing
    present = _Present(libraries, unread_library)
    items = [(pair, listing[name]) for pair, listing in mirrors for name in sorted(listing)]
    if previous_listing_revision is not None:
        result.listing_revision = _listing_revision(items, libraries)
        if result.listing_revision != previous_listing_revision:
            start = result.start_offset = 0
    total = len(items)
    result.listed = total
    for index, (pair, mirror) in enumerate(items):
        if index < start:
            continue
        if is_cancelled is not None and is_cancelled():
            result.stopped = True
            result.next_offset = index
            return result
        if progress is not None and (index % 500 == 0 or depth == "hashes"):
            progress(index, total, "Comparing with the backup copies")
        parts = PurePosixPath(mirror.relative).parts
        library_path = str(Path(pair.library_root).joinpath(*parts))
        mirror_path = str(Path(pair.mirror_root).joinpath(*parts))
        library = libraries[pair.library_root].get(mirror.relative.casefold())
        outcome: Finding | str
        if library is None:
            outcome = classify_missing(
                index, library_path, mirror, mirror_path, history, present, depth=depth
            )
        else:
            same, side = (
                _same(library_path, mirror_path, depth, mirror.size)
                if library.size == mirror.size
                else (False, None)
            )
            if same is None:
                # Neither "unchanged" nor "changed": one of them does not open.
                outcome = _not_read(
                    {
                        "index": index,
                        "library_path": library_path,
                        "mirror_path": mirror_path,
                        "mirror_size": mirror.size,
                        "library_size": library.size,
                    },
                    Unread(side or library_path, False, "unreadable"),
                )
            elif same:
                outcome = "unchanged"
            else:
                outcome = classify_changed(
                    index, library_path, library, mirror, mirror_path, history, depth=depth
                )
        if isinstance(outcome, str):
            result.counts[outcome] += 1
        else:
            result.counts[outcome.klass] += 1
            result.counts[f"kind_{outcome.kind}"] += 1
            result.findings.append(outcome)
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


__all__ = [
    "CLASS_LABELS",
    "COUNTED_CLASSES",
    "FINDING_CLASSES",
    "KINDS",
    "KIND_LABELS",
    "CompareDepth",
    "Comparison",
    "Finding",
    "ListedFile",
    "Unread",
    "classify_changed",
    "classify_missing",
    "compare",
    "list_audio",
    "sha256_of",
    "wanted",
]
