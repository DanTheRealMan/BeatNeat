"""Plan exact playlist changes without following links beyond configured library folders.

0.8.64: and in the Kodi devices' playlist folders (``application/kodi_playlists``)."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import stat
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from threading import Lock
from time import time_ns
from typing import TYPE_CHECKING, Final, Literal

from beatneat.application.batch_reads import ordered_reads
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.filesystem_safety import windows_directory_stamp
from beatneat.application.kodi_playlists import (
    BLANK_REASON,
    KodiFolderUnavailable,
    KodiPlaylistForm,
    has_credentials,
    list_kodi_playlist_folder,
    smart_playlist_notes,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.mutation_plan import (
    MutationManifest,
    _require_exact_dict,
    _require_int,
    _require_text,
    bind_mutation_playlists,
)
from beatneat.application.plex_nfo_planning import (
    NfoFileSnapshot,
    SidecarReadLimitError,
    read_sidecar_file,
)
from beatneat.application.sidecar_streams import require_safe_streams
from beatneat.audio.media import is_library_directory_name
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import RootRecord, RootRepository
from beatneat.domain.playlist_files import (
    PLAYLIST_SUFFIXES,
    PlaylistChanges,
    PlaylistEntryChange,
    PlaylistFormatError,
    PlaylistRewrite,
    playlist_entry_matches_change,
    playlist_entry_source_key,
    rewrite_playlist,
    unmarked_encoding,
)
from beatneat.domain.scope import ScanRoot
from beatneat.filesystem.path_identity import drive_spelling

if TYPE_CHECKING:
    from beatneat.application.playlist_index import PlaylistSearch

MAX_PLAYLIST_BYTES: Final = 8 * 1024 * 1024
MAX_PLAYLIST_EDITS: Final = 64
_MAX_TOTAL_BYTES: Final = 128 * 1024 * 1024
_MAX_ENTRIES: Final = 2_000_000
_MAX_REPLACEMENTS: Final = 4096
_MAX_REPORTED_PROBLEMS: Final = 256
_MAX_CACHED_NAMES: Final = 131_072
_REPARSE_POINT: Final = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_FILETIME_UNIX_OFFSET: Final = 116_444_736_000_000_000
_RECENT_FILETIME_TICKS: Final = 20_000_000  # 2 seconds in FILETIME's 100 ns ticks
_PLAYLIST_ENDINGS: Final = tuple(PLAYLIST_SUFFIXES)
LEAVE_PLAYLISTS_UNCHANGED: Final = "Leave these playlists unchanged"
# 0.8.64: why a saved library folder that is gone is listed (the Library page's Folders list and
# its Remove button take a folder off the list without touching a file).
MISSING_LIBRARY_FOLDER_REASON: Final = (
    "This saved library folder no longer exists. Remove it from the folders list on the Library "
    "page; no files are touched."
)
# 0.8.64: the two cases a person can act on differently: the folder is gone (it was moved or
# deleted), or its drive or share didn't respond (try again when it is back). Neither holds an
# Apply.
GONE_FOLDER_REASON: Final = (
    "This folder doesn't exist any more: it was moved or deleted while the playlist search ran."
)
UNAVAILABLE_LIBRARY_FOLDER_REASON: Final = (
    "The drive or share that holds this folder isn't answering, so it wasn't searched for "
    "playlists."
)
UNREADABLE_FOLDER_REASON: Final = "Could not list playlists in the folder."
MORE_FOLDERS_REASON: Final = "More library folders could not be searched for playlists."
# 0.8.64: the search's budget of folder entries ran out: it stopped early, and never holds the
# Apply (the confirmation says so in plain words, :func:`playlist_folder_line`).
ENTRY_LIMIT_REASON: Final = (
    "The playlist search stopped here: it reached its limit of 2,000,000 folder entries, so "
    "playlists in the folders it didn't reach weren't checked."
)


type _DirectoryIdentity = tuple[int, int, int, int | None]


class _DirectoryEntryLimit(CompanionFileError):
    """The remaining discovery budget cannot cover this folder."""


class _DirectoryListingError(CompanionFileError):
    def __init__(self, message: str, entries_checked: int) -> None:
        super().__init__(message)
        self.entries_checked = entries_checked


@dataclass(frozen=True, slots=True)
class _FolderListing:
    identity: _DirectoryIdentity
    entry_count: int
    folders: tuple[str, ...]
    playlists: tuple[str, ...]

    @property
    def cache_size(self) -> int:
        return 1 + len(self.folders) + len(self.playlists)


class _PlaylistListingCache:
    """Bound the names retained across plans. No filesystem reads hold the cache lock."""

    def __init__(self) -> None:
        self._listings: OrderedDict[str, _FolderListing] = OrderedDict()
        self._size = 0
        self._lock = Lock()

    def get(self, key: str, identity: _DirectoryIdentity) -> _FolderListing | None:
        with self._lock:
            listing = self._listings.get(key)
            if listing is not None and listing.identity == identity:
                self._listings.move_to_end(key)
                return listing
        return None

    def remember(self, key: str, listing: _FolderListing) -> None:
        if listing.cache_size > _MAX_CACHED_NAMES:
            return
        with self._lock:
            previous = self._listings.pop(key, None)
            if previous is not None:
                self._size -= previous.cache_size
            while self._size + listing.cache_size > _MAX_CACHED_NAMES:
                _, oldest = self._listings.popitem(last=False)
                self._size -= oldest.cache_size
            self._listings[key] = listing
            self._size += listing.cache_size


_PLAYLIST_LISTINGS = _PlaylistListingCache()


@dataclass(frozen=True, slots=True)
class PlaylistEdit:
    """The exact original file object and the bytes and entries shown in Preview.

    0.8.64: ``kodi`` is set for a playlist in a Kodi device's playlist folder: its entries are
    in Kodi's path form (``application/kodi_playlists``), ``library_root`` is that folder and
    the playlist sits directly in it. The form is journaled with the edit.

    0.9.8: ``shared_base`` is set for a playlist that other albums of the same whole-library
    Rename change too (0.9.9: or other transactions of one Artist names run): the size and
    SHA-256 of the playlist as that preview read it. The edit holds only this album's entries.
    Its Undo puts back only these entries when the others (their edits name the same playlist
    and base) have changed theirs since; nothing else may differ. It is journaled.

    0.9.9: ``encoding`` is set for such a playlist when nothing in the file says how its text is
    encoded (an M3U file without a byte-order mark): the encoding the preview read it in. The
    others' changes can take away the letters that showed it. It is journaled."""

    library_root: Path
    original: NfoFileSnapshot
    updated_size: int
    updated_sha256: str
    entries: tuple[PlaylistEntryChange, ...]
    kodi: KodiPlaylistForm | None = None
    shared_base: tuple[int, str] | None = None
    encoding: str | None = None

    def __post_init__(self) -> None:
        base = self.shared_base
        if self.encoding is not None and (
            base is None
            or self.path.suffix.casefold() != ".m3u"
            or not _is_text_encoding(self.encoding)
        ):
            raise ValueError("The playlist edit names an encoding it can't have.")
        if base is not None and (
            not isinstance(base, tuple)
            or len(base) != 2
            or type(base[0]) is not int
            or not 0 <= base[0] <= MAX_PLAYLIST_BYTES
            or not isinstance(base[1], str)
            or re.fullmatch(r"[0-9a-f]{64}", base[1]) is None
            or any(entry.after is None for entry in self.entries)
        ):
            raise ValueError("The shared playlist edit is outside its exact bounded scope.")
        if self.kodi is not None and (
            not isinstance(self.kodi, KodiPlaylistForm)
            or self.path.parent != self.library_root
            or any(
                has_credentials(text)
                for entry in self.entries
                for text in (entry.before, entry.after or "")
            )
        ):
            raise ValueError("The Kodi playlist edit is outside its exact bounded scope.")
        if (
            not self.library_root.is_absolute()
            or ".." in self.library_root.parts
            or not self.path.is_relative_to(self.library_root)
            or self.path == self.library_root
            or self.path.suffix.casefold() not in PLAYLIST_SUFFIXES
            or self.original.device < 0
            or self.original.inode <= 0
            or not 0 <= self.original.identity.size_bytes <= MAX_PLAYLIST_BYTES
            or type(self.updated_size) is not int
            or not 0 <= self.updated_size <= MAX_PLAYLIST_BYTES
            or re.fullmatch(r"[0-9a-f]{64}", self.updated_sha256) is None
            or (self.updated_size, self.updated_sha256)
            == (self.original.identity.size_bytes, self.original.identity.sha256_hex)
            or not 1 <= len(self.entries) <= _MAX_REPLACEMENTS
        ):
            raise ValueError("The playlist edit is outside its exact bounded scope.")
        previous_line = 0
        for entry in self.entries:
            if (
                type(entry.line) is not int
                or entry.line <= previous_line
                or not entry.before
                or entry.after == ""
                or entry.before == entry.after
                or any(_invalid_entry(text) for text in (entry.before, entry.after or ""))
            ):
                raise ValueError("Playlist edits require exact, ordered path line changes.")
            previous_line = entry.line

    @property
    def path(self) -> Path:
        return self.original.identity.path

    @property
    def shared(self) -> bool:
        """0.9.8: other albums of the same whole-library Rename (0.9.9: other transactions of
        the same Artist names run) change this playlist too."""

        return self.shared_base is not None

    def source_key(self, entry: PlaylistEntryChange) -> str | None:
        """The path key of the file ``entry`` named before the change, in the edit's form."""

        return playlist_entry_source_key(self.path, entry, self.kodi)

    def matches_change(self, entry: PlaylistEntryChange, source: Path, target: Path | None) -> bool:
        return playlist_entry_matches_change(self.path, entry, source, target, self.kodi)

    def rewrite(self, data: bytes, changes: Mapping[Path, Path | None]) -> PlaylistRewrite | None:
        """``data`` rewritten for ``changes`` as the preview rewrote it (in the edit's form)."""

        return rewrite_playlist(self.path, data, changes, form=self.kodi, encoding=self.encoding)

    def document(self) -> dict[str, object]:
        document: dict[str, object] = {
            "library_root": str(self.library_root),
            "original": self.original.document(),
            "updated_size": self.updated_size,
            "updated_sha256": self.updated_sha256,
            "entries": [asdict(entry) for entry in self.entries],
        }
        if self.kodi is not None:
            document["kodi"] = self.kodi.document()
        # 0.9.8: only when set, so every earlier journal reads and hashes as before.
        if self.shared_base is not None:
            size, sha256 = self.shared_base
            document["shared"] = {"size": size, "sha256": sha256}
        if self.encoding is not None:
            document["encoding"] = self.encoding
        return document

    @classmethod
    def from_document(cls, value: object) -> PlaylistEdit:
        keys = {"library_root", "original", "updated_size", "updated_sha256", "entries"}
        if isinstance(value, dict):
            keys.update(key for key in ("kodi", "shared", "encoding") if key in value)
        fields = _require_exact_dict(value, keys)
        entries = fields["entries"]
        if not isinstance(entries, list) or len(entries) > _MAX_REPLACEMENTS:
            raise ValueError("Invalid playlist edit entries.")
        base = None
        if "shared" in fields:
            shared = _require_exact_dict(fields["shared"], {"size", "sha256"})
            base = _require_int(shared["size"]), _require_text(shared["sha256"])
        return cls(
            library_root=Path(_require_text(fields["library_root"])),
            original=NfoFileSnapshot.from_document(fields["original"]),
            updated_size=_require_int(fields["updated_size"]),
            updated_sha256=_require_text(fields["updated_sha256"]),
            entries=tuple(_entry_from_document(entry) for entry in entries),
            kodi=KodiPlaylistForm.from_document(fields["kodi"]) if "kodi" in fields else None,
            shared_base=base,
            encoding=_require_text(fields["encoding"]) if "encoding" in fields else None,
        )


def _is_text_encoding(name: object) -> bool:
    if not isinstance(name, str) or re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,31}", name) is None:
        return False
    try:
        return "a".encode(name) == b"a"
    except (LookupError, UnicodeError):
        return False


@dataclass(frozen=True, slots=True)
class PlaylistProblem:
    """A playlist or directory that the current operation cannot update or review."""

    path: Path | None
    reason: str
    # 0.8.63: what the problem is about, from where it was found: a playlist file, a library
    # folder the search could not look in, or neither (the "more problems" line).
    kind: Literal["playlist", "folder", "other"] = "playlist"
    # 0.8.64 (review fix): for a library folder the search could not look in, the search's own
    # evidence of what it did reach below it: the saved library folders inside it that it went
    # through, as (path, includes subfolders). None: not known (never a reason to leave a
    # confirmed playlist edit out). Not part of the problem's identity or documents.
    reached_below: tuple[tuple[str, bool], ...] | None = field(default=None, compare=False)

    def document(self) -> dict[str, str | None]:
        """The bound document (unchanged by 0.8.63: confirmations and journals keep it)."""

        return {"path": None if self.path is None else str(self.path), "reason": self.reason}

    def display_document(self) -> dict[str, str | None]:
        """0.8.63: the document a confirmation shows, with its ``kind``."""

        return {**self.document(), "kind": self.kind}

    @property
    def needs_choice(self) -> bool:
        """0.8.64: whether an Apply waits for "Leave these playlists unchanged". A playlist that
        names the file but cannot be read or changed (or the "more problems" line) does. A
        library folder the search could not look in does not: the Apply updates every playlist
        it found and the folder is listed for information (one folder
        read error must not hold the other playlists' updates)."""

        return self.kind != "folder"


@dataclass(frozen=True, slots=True)
class PlaylistReview:
    """The edits, the playlists that cannot be updated (``problems``: leaving them unchanged
    needs a confirmation) and, 0.8.64, ``notes``: plain lines that need none, such as a Kodi
    device whose playlist files weren't checked and why."""

    edits: tuple[PlaylistEdit, ...] = ()
    problems: tuple[PlaylistProblem, ...] = ()
    notes: tuple[PlaylistProblem, ...] = ()


def problems_needing_choice(problems: Iterable[PlaylistProblem]) -> tuple[PlaylistProblem, ...]:
    """0.8.64: the problems an Apply asks "Leave these playlists unchanged" for
    (:attr:`PlaylistProblem.needs_choice`)."""

    return tuple(problem for problem in problems if problem.needs_choice)


def is_folder_problem_document(entry: Mapping[str, object]) -> bool:
    """Whether a shown problem document names a library folder the search could not look in:
    by the ``kind`` its discovery gave it (0.8.63); a document without one (an older or another
    tool's) by its name, a path that is not a playlist file."""

    kind = entry.get("kind")
    if kind:
        return kind == "folder"
    path = entry.get("path")
    return bool(path) and Path(str(path)).suffix.casefold() not in PLAYLIST_SUFFIXES


def playlist_documents_need_choice(entries: Iterable[Mapping[str, object]]) -> bool:
    """0.8.64: whether shown problem documents include one that asks for the choice (any but a
    library folder the search could not look in)."""

    return any(not is_folder_problem_document(entry) for entry in entries)


def playlist_folder_line(folders: int, *, more: bool = False, stopped_early: bool = False) -> str:
    """0.8.64: the information line for ``folders`` library folders the playlist search could
    not look in (``more``: and others past the list's limit; ``stopped_early``: one of them is
    where the search reached its limit of folder entries). It never asks for a choice: the Apply
    updates every playlist it found."""

    stopped = (
        "The playlist search stopped early at its limit of 2,000,000 folder entries, so "
        "playlists in the folders it didn't reach weren't checked."
    )
    if stopped_early:
        folders -= 1
        if folders <= 0 and not more:
            return stopped
    number = f"More than {folders:,}" if more and folders else f"{folders:,}" if folders else "Some"
    plural = not (folders == 1 and not more)
    line = (
        f"{number} {'other ' if stopped_early else ''}library folder{'s' if plural else ''} "
        "couldn't be searched for playlists, so any playlists there weren't checked."
    )
    return f"{stopped} {line}" if stopped_early else line


def folder_problems_line(problems: Iterable[PlaylistProblem]) -> str:
    """0.8.64: the information line of the library folders among ``problems`` ("" when none):
    the notice an Apply shows in its progress line and History when nothing asks for a choice."""

    listed = tuple(problem for problem in problems if problem.kind == "folder")
    folders = len({problem.path for problem in listed if problem.path is not None})
    more = any(problem.path is None for problem in listed)
    stopped = any(problem.reason == ENTRY_LIMIT_REASON for problem in listed)
    if not (folders or more):
        return ""
    return playlist_folder_line(folders, more=more, stopped_early=stopped)


def playlist_notice_line(
    problems: Iterable[PlaylistProblem], notes: Iterable[PlaylistProblem] = ()
) -> str:
    """0.8.64: what an Apply or Rename says on its progress line, in History and in its finished
    status when nothing asks for a choice ("" when nothing): the library folders the playlist
    search could not look in (:func:`folder_problems_line`), then the playlist review's plain
    notes, such as a Kodi device whose playlist files weren't checked. Neither opens a
    confirmation on its own; a Kodi playlist that cannot be read or changed is a problem and
    still asks."""

    lines = (folder_problems_line(problems), *(note.reason for note in notes))
    return " ".join(dict.fromkeys(line for line in lines if line))


def search_stopped_early(entries: Iterable[Mapping[str, object]]) -> bool:
    """0.8.64: whether shown problem documents include the search's limit of folder entries."""

    return any(entry.get("reason") == ENTRY_LIMIT_REASON for entry in entries)


def folder_failure_reason(path: Path, error: BaseException) -> str:
    """0.8.64: why a folder below a library root could not be listed, in the words a person can
    act on: gone (moved or deleted), its drive or share not answering, or another error."""

    from beatneat.domain.transient_errors import is_transient_error

    if is_transient_error(error):
        return UNAVAILABLE_LIBRARY_FOLDER_REASON
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        return GONE_FOLDER_REASON if _parent_answers(path) else UNAVAILABLE_LIBRARY_FOLDER_REASON
    return UNREADABLE_FOLDER_REASON


def playlist_exception_preview_fields(
    scope_id: str,
    problems: tuple[PlaylistProblem, ...],
    notes: Iterable[PlaylistProblem] = (),
) -> dict[str, object]:
    """The preview's playlist exceptions and their confirmation, and (0.8.64) its plain
    ``playlist_notes``, which need no confirmation and are not part of it."""

    return {
        # 0.8.63: shown with each problem's kind; the confirmation id binds the documents.
        "playlist_problems": [problem.display_document() for problem in problems],
        # 0.8.64: only the problems that ask for the choice (None when every problem is a
        # library folder the search could not look in).
        "playlist_exception_confirmation_id": _playlist_exception_id(scope_id, problems),
        "playlist_notes": [note.document() for note in notes],
    }


def require_playlist_exception_confirmation(
    scope_id: str, problems: tuple[PlaylistProblem, ...], supplied: str | None
) -> None:
    require_playlist_exception_choice(_playlist_exception_id(scope_id, problems), supplied)


def require_playlist_exception_choice(expected: str | None, supplied: str | None) -> None:
    """Refuse unless ``supplied`` is the previewed choice. 0.8.64: when nothing asks for it
    (``expected`` None) any value is accepted: an older client may still send the id it got for
    a library folder the search could not look in."""

    if expected is not None and supplied != expected:
        raise ValueError(f"Confirm '{LEAVE_PLAYLISTS_UNCHANGED}' in the current playlist preview.")


def _playlist_exception_id(scope_id: str, problems: tuple[PlaylistProblem, ...]) -> str | None:
    asked = problems_needing_choice(problems)
    if not asked:
        return None
    payload = {
        "operation": scope_id,
        "leave_playlist_problems": [problem.document() for problem in asked],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def review_library_playlist_updates(
    factory: SessionFactory,
    changes: Mapping[Path, Path | None],
    *,
    search: PlaylistSearch | None = None,
) -> tuple[PlaylistEdit, ...]:
    if not changes:
        return ()
    try:
        return plan_playlist_updates(
            _saved_playlist_roots(factory), changes, search=search or library_search(factory)
        )
    except CompanionFileError as error:
        raise ValueError(str(error)) from error


def review_library_playlist_review(
    factory: SessionFactory,
    changes: Mapping[Path, Path | None],
    *,
    search: PlaylistSearch | None = None,
) -> PlaylistReview:
    if not changes:
        return PlaylistReview()
    try:
        return plan_playlist_review(
            _saved_playlist_roots(factory), changes, search=search or library_search(factory)
        )
    except CompanionFileError as error:
        raise ValueError(str(error)) from error


def library_search(factory: SessionFactory, settings: object | None = None) -> PlaylistSearch:
    """0.8.61: the playlist search the saved settings choose for ``factory``'s library (the
    playlist index, or a listing of every folder; ``application/playlist_index.py``)."""

    from beatneat.application.playlist_index import playlist_search_for

    return playlist_search_for(factory, settings)


def _saved_playlist_roots(factory: SessionFactory, *, available: bool = True) -> list[ScanRoot]:
    with factory() as session:
        return [
            ScanRoot(root.path.absolute(), root.recursive)
            for root in RootRepository(session).list_roots()
            if root.available is available
        ]


def require_playlist_recovery_root(edits: tuple[PlaylistEdit, ...], root: Path | None) -> None:
    if root is not None and any(
        root.is_relative_to(edit.library_root) or edit.library_root.is_relative_to(root)
        for edit in edits
    ):
        raise ValueError(
            "Playlist backups need a recovery folder outside the saved library folders."
        )


def playlist_recovery_sizes(edits: tuple[PlaylistEdit, ...], sources: Iterable[Path]) -> list[int]:
    keys = {normalize_path(source) for source in sources}
    sizes: list[int] = []
    for edit in edits:
        # Every committed subset can change a subsequent member's backup size.
        growth: dict[str, int] = {}
        for entry in edit.entries:
            owner = edit.source_key(entry)
            if owner is not None:
                growth[owner] = growth.get(owner, 0) + _maximum_entry_growth(entry)
        total_growth = sum(growth.values())
        sizes.extend(
            edit.original.identity.size_bytes + total_growth - growth[owner]
            for owner in keys.intersection(growth)
        )
    return sizes


def _maximum_entry_growth(entry: PlaylistEntryChange) -> int:
    if entry.after is None:
        return 0
    return max(
        0,
        len(entry.after) - len(entry.before),
        *(
            len(entry.after.encode(encoding)) - len(entry.before.encode(encoding))
            for encoding in ("utf-8", "utf-16-le")
        ),
    )


def plan_playlist_updates(
    roots: Iterable[ScanRoot],
    changes: Mapping[Path, Path | None],
    *,
    search: PlaylistSearch | None = None,
) -> tuple[PlaylistEdit, ...]:
    """Plan edits for a caller that cannot accept exceptions in its confirmation."""
    return _plan_playlist_edits(roots, changes, problems=None, search=search)


class PlaylistReviewStopped(Exception):
    """0.8.61: the caller's ``cancelled`` stopped the playlist search between two folders
    (nothing was read past that folder and nothing was changed)."""


def plan_playlist_review(
    roots: Iterable[ScanRoot],
    changes: Mapping[Path, Path | None],
    *,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    search: PlaylistSearch | None = None,
    limit_edits: bool = True,
) -> PlaylistReview:
    """Read the exact edits and report what cannot be reviewed or safely updated.

    0.8.61: the search lists every folder of every library root (25,263 network folders took
    5.6 minutes on production), so it stops with :class:`PlaylistReviewStopped` between two
    folders once ``cancelled()`` is true and tells ``progress`` how many folders it has listed.

    0.8.61 (part playlist-index): with ``search``, the playlist index finds the playlists that
    may name a changed file (``application/playlist_index.py``): it lists only the folders that
    can have changed, ``search.lanes`` at once, and this reads only those playlists. The edits
    and problems are the full walk's.

    0.8.64: ``search.kodi`` adds the playlist files of the Kodi devices the change touches
    (``application/kodi_playlists``), read in Kodi's path form; a device whose files weren't
    checked gets a plain line in ``notes``, and so does a smart playlist whose rules name a
    changed file.

    0.9.8: ``limit_edits`` false lifts the limit of :data:`MAX_PLAYLIST_EDITS` playlists. A
    whole-library Rename reviews every album at once and gives each album its own edits, so the
    limit of one Rename applies to each album there.
    """
    problems: list[PlaylistProblem] = []
    notes: list[PlaylistProblem] = []
    edits = _plan_playlist_edits(
        roots,
        changes,
        problems=problems,
        cancelled=cancelled,
        progress=progress,
        search=search,
        notes=notes,
        limit_edits=limit_edits,
    )
    return PlaylistReview(edits, tuple(problems), tuple(notes))


def _plan_playlist_edits(
    roots: Iterable[ScanRoot],
    changes: Mapping[Path, Path | None],
    *,
    problems: list[PlaylistProblem] | None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    search: PlaylistSearch | None = None,
    notes: list[PlaylistProblem] | None = None,
    limit_edits: bool = True,
) -> tuple[PlaylistEdit, ...]:
    if not changes:
        return ()
    kodi = _kodi_playlist_paths(search, changes, notes=notes, cancelled=cancelled)
    kodi_keys = {_normalized(path) for _folder, path, _form in kodi}
    paths = (
        _playlist_paths(roots, problems=problems, cancelled=cancelled, progress=progress)
        if search is None
        else _indexed_playlist_paths(
            search, roots, changes, problems=problems, cancelled=cancelled, progress=progress
        )
    )
    # A Kodi playlist folder inside a library folder is read once, in Kodi's form.
    library: Iterator[tuple[Path, Path, KodiPlaylistForm | None]] = (
        (library_root, path, None)
        for library_root, path in paths
        if _normalized(path) not in kodi_keys
    )
    return _planned_from(itertools.chain(kodi, library), changes, problems, limit_edits=limit_edits)


def playlist_library_root(path: Path, roots: Iterable[ScanRoot]) -> Path | None:
    """The most specific saved library folder that holds ``path`` (as the walk's order)."""

    best: Path | None = None
    for root in roots:
        root_path = root.path.absolute()
        inside = path.parent == root_path if not root.recursive else path.is_relative_to(root_path)
        if inside and (best is None or len(root_path.parts) > len(best.parts)):
            best = root_path
    return best


@dataclass(frozen=True, slots=True)
class KnownPlaylistReview:
    """0.9.9: what :func:`plan_known_playlists` read. ``state`` says whether the library's
    playlists were looked at (``checked``) or why not; ``checked_ns``: when the playlist check
    it relies on began."""

    review: PlaylistReview
    state: Literal["checked", "index_off", "not_checked", "busy"]
    checked_ns: int | None = None
    # The encoding of each playlist that doesn't say it (``unmarked_encoding``).
    encodings: Mapping[Path, str] = field(default_factory=dict)


_FOLDER_AWAY: Final = "Its library folder is not available now."
_OUTSIDE: Final = "Its folder is no longer in the library."
_PLAYLIST_GONE: Final = "It is not where the last playlist check found it."


def plan_known_playlists(
    search: PlaylistSearch,
    factory: SessionFactory,
    changes: Mapping[Path, Path | None],
    *,
    former: Callable[[int], Iterable[Path]],
    wait_seconds: float = 0.0,
) -> KnownPlaylistReview:
    """0.9.9: the exact edits for ``changes`` in the playlists the last playlist check found
    naming a changed file. No library folder is listed (Artist names' preview): only those
    playlists, and the Kodi devices' playlist folders, are read.

    ``former(checked_ns)`` gives the places the changed files left since that check: a playlist
    that BeatNeat updated since is still known by the names it held then. A playlist added
    since isn't known yet; when it names a moved song, the next check lists it in Playlists to
    catch up. ``wait_seconds``: how long to wait for a running check (a confirmed write).

    A known playlist that can't be read now (its library folder isn't available, or it isn't
    there any more) is a problem that the preview names."""

    problems: list[PlaylistProblem] = []
    notes: list[PlaylistProblem] = []
    kodi = _kodi_playlist_paths(search, changes, notes=notes, cancelled=None)
    state: Literal["checked", "index_off", "not_checked", "busy"] = "index_off"
    checked_ns: int | None = None
    listed: list[tuple[Path, Path, KodiPlaylistForm | None]] = []
    if search.use_index:
        known = search.index.known_playlists(changes, wait_seconds=wait_seconds)
        if known.checked_ns is not None and (left := tuple(former(known.checked_ns))):
            known = search.index.known_playlists(
                {**dict.fromkeys(left), **changes}, wait_seconds=wait_seconds
            )
        checked_ns = known.checked_ns
        state = "checked" if checked_ns is not None else "busy" if known.busy else "not_checked"
        kodi_keys = {_normalized(path) for _folder, path, _form in kodi}
        roots = _saved_playlist_roots(factory)
        away: list[ScanRoot] | None = None
        for name in sorted({*known.naming, *known.unreadable, *known.unclear}):
            path = Path(name)
            if _normalized(path) in kodi_keys:
                continue
            root = playlist_library_root(path, roots)
            if root is None:
                if away is None:
                    away = _saved_playlist_roots(factory, available=False)
                outside = playlist_library_root(path, away) is None
                _record_problem(problems, path, _OUTSIDE if outside else _FOLDER_AWAY)
            elif _playlist_is_gone(path, root):
                _record_problem(problems, path, _PLAYLIST_GONE)
            else:
                listed.append((root, path, None))
    encodings: dict[Path, str] = {}
    edits = _planned_from(
        [*kodi, *listed],
        changes,
        problems,
        limit_edits=False,
        read_ahead=True,
        encodings=encodings,
    )
    return KnownPlaylistReview(
        PlaylistReview(edits, tuple(problems), tuple(notes)), state, checked_ns, encodings
    )


def _playlist_is_gone(path: Path, library_root: Path) -> bool:
    """Whether a playlist the last check knew was removed since (False while its library folder
    doesn't answer: then it could not be read, and is named)."""

    try:
        return not path_present(path) and library_root.is_dir()
    except OSError:
        return False


def plan_listed_playlists(
    playlists: Iterable[tuple[Path, Path]], changes: Mapping[Path, Path | None]
) -> PlaylistReview:
    """0.8.64: the exact edits of the listed ``(library root, playlist)`` files for ``changes``,
    read and decided as an Apply's carry does (Playlists to catch up,
    ``application/playlist_catch_up.py``). They are library playlists, read in their own form."""

    problems: list[PlaylistProblem] = []
    listed = tuple((library_root, path, None) for library_root, path in playlists)
    edits = _planned_from(listed, changes, problems) if changes else ()
    return PlaylistReview(edits, tuple(problems))


def plan_playlist_contents(
    library_root: Path,
    snapshot: NfoFileSnapshot,
    data: bytes,
    changes: Mapping[Path, Path | None],
    *,
    form: KodiPlaylistForm | None,
    report_unsupported: bool = True,
    shared_base: tuple[int, str] | None = None,
    encoding: str | None = None,
) -> PlaylistEdit | None:
    """Plan from the exact bytes already read for this playlist. 0.9.9: ``shared_base`` and
    ``encoding`` of a playlist that several transactions of one run change
    (:class:`PlaylistEdit`)."""
    rewrite = rewrite_playlist(
        snapshot.identity.path,
        data,
        changes,
        report_unsupported=report_unsupported,
        form=form,
        encoding=encoding,
    )
    if rewrite is None:
        return None
    if len(rewrite.data) > MAX_PLAYLIST_BYTES:
        raise PlaylistFormatError("The updated playlist would exceed the file size limit.")
    if len(rewrite.entries) > _MAX_REPLACEMENTS:
        raise PlaylistFormatError("The limit on entry changes in this playlist was reached.")
    return PlaylistEdit(
        library_root,
        snapshot,
        len(rewrite.data),
        hashlib.sha256(rewrite.data).hexdigest(),
        rewrite.entries,
        kodi=form,
        shared_base=shared_base,
        encoding=encoding,
    )


def _planned_from(
    paths: Iterable[tuple[Path, Path, KodiPlaylistForm | None]],
    changes: Mapping[Path, Path | None],
    problems: list[PlaylistProblem] | None,
    *,
    limit_edits: bool = True,
    read_ahead: bool = False,
    encodings: dict[Path, str] | None = None,
) -> tuple[PlaylistEdit, ...]:
    """The exact edits of ``paths`` (library root, playlist, Kodi's form or None) for
    ``changes``, within the read limits. ``read_ahead`` (0.9.9): several playlists are read at
    once; the edits, the problems and the limits stay those of reading them one by one.
    ``encodings`` gets the encoding of each edited playlist that doesn't say it."""

    planned: list[PlaylistEdit] = []
    read_bytes = 0
    changes = PlaylistChanges.of(changes)
    early: Iterator[_EarlyRead] = iter(())
    if read_ahead:
        paths = list(paths)
        early = ordered_reads(
            _read_early,
            [path for _root, path, _form in paths],
            thread_name_prefix="playlists",
            stop=lambda: read_bytes >= _MAX_TOTAL_BYTES,
        )
    for library_root, path, form in paths:
        read = next(early, None)
        remaining = _MAX_TOTAL_BYTES - read_bytes
        if remaining <= 0:
            _record_problem(problems, path, "The total playlist read limit was reached.")
            continue
        maximum = min(MAX_PLAYLIST_BYTES, remaining, _shared_read_left())
        if maximum <= 0:
            _record_problem(problems, path, "The total playlist read limit was reached.")
            continue
        try:
            snapshot, data = _read_charged(path, maximum, read)
        except SidecarReadLimitError as exc:
            read_bytes += exc.bytes_read
            reason = (
                "The playlist exceeds the remaining total playlist read limit."
                if maximum < MAX_PLAYLIST_BYTES
                else f"The playlist exceeds the per-file read limit of {maximum:,} bytes."
            )
            _record_problem(problems, path, reason, error=exc)
            continue
        except (CompanionFileError, MetadataMutationError, OSError) as exc:
            # A failed exact read may have consumed the entire allowed budget for this file.
            read_bytes += maximum
            _record_problem(
                problems,
                path,
                "The playlist could not be read and verified within the remaining read limit."
                if maximum < MAX_PLAYLIST_BYTES
                else "The playlist could not be read and verified.",
                error=exc,
            )
            continue
        read_bytes += len(data)
        try:
            edit = plan_playlist_contents(
                library_root,
                snapshot,
                data,
                changes,
                form=form,
                report_unsupported=problems is not None,
            )
            if edit is None:
                continue
            if limit_edits and len(planned) >= MAX_PLAYLIST_EDITS:
                raise PlaylistFormatError("The limit on playlist file changes was reached.")
            planned.append(edit)
            if encodings is not None and (found := unmarked_encoding(path, data)) is not None:
                encodings[path] = found
        except PlaylistFormatError as exc:
            _record_problem(problems, path, str(exc), error=exc)
    return tuple(sorted(planned, key=lambda edit: _normalized(edit.path)))


def _kodi_playlist_paths(
    search: PlaylistSearch | None,
    changes: Mapping[Path, Path | None],
    *,
    notes: list[PlaylistProblem] | None,
    cancelled: Callable[[], bool] | None,
) -> list[tuple[Path, Path, KodiPlaylistForm]]:
    """0.8.64: the playlist files of each Kodi device the change touches, in Settings order;
    a folder two devices share is read with the first one's form. A device whose files are not
    read gets its plain line in ``notes``; nothing is read from a blank or unreachable folder."""

    found: list[tuple[Path, Path, KodiPlaylistForm]] = []
    if search is None or not search.kodi:
        return found
    seen: set[str] = set()
    for source in search.kodi:
        if not source.covers(changes):
            continue
        if source.folder is None:
            _note(notes, None, source.not_checked(BLANK_REASON))
            continue
        key = _normalized(source.folder)
        if key in seen:
            continue
        seen.add(key)
        if cancelled is not None and cancelled():
            raise PlaylistReviewStopped("The playlist search was cancelled.")
        try:
            listing = list_kodi_playlist_folder(source.folder)
        except KodiFolderUnavailable as unavailable:
            _note(notes, source.folder, source.not_checked(unavailable.reason))
            continue
        found.extend((source.folder, path, source.form) for path in listing.playlists)
        if notes is not None:
            for path, reason in smart_playlist_notes(source, listing.smart_playlists, changes):
                _note(notes, path, reason)
    return found


def _note(notes: list[PlaylistProblem] | None, path: Path | None, reason: str) -> None:
    if notes is not None and len(notes) < _MAX_REPORTED_PROBLEMS:
        notes.append(PlaylistProblem(path, reason))


def _record_problem(
    problems: list[PlaylistProblem] | None,
    path: Path,
    reason: str,
    *,
    error: BaseException | None = None,
    kind: Literal["playlist", "folder"] = "playlist",
) -> None:
    if problems is None:
        raise CompanionFileError(f"Could not review playlists at {path}: {reason}") from error
    if len(problems) < _MAX_REPORTED_PROBLEMS:
        problems.append(PlaylistProblem(path, reason, kind))
        return
    last = problems[-1]
    # 0.8.64: the line that stands for the problems past the limit asks for the choice only
    # when one of them does; library folders alone stay a notice.
    folders_only = kind == "folder" and last.kind == "folder"
    if last.path is not None or (last.kind == "folder" and not folders_only):
        problems[-1] = (
            PlaylistProblem(None, MORE_FOLDERS_REASON, "folder")
            if folders_only
            else PlaylistProblem(None, "More playlist problems were found in the library.", "other")
        )


# 0.8.64 (review fix): Preview All of Playlists to catch up plans its playlists in groups (each
# for its own old places) and charges every byte read, a failed read's too, to one read limit
# across them (``application/playlist_catch_up.py``). The bytes left; None: each plan has its
# own limit, as before.
_SHARED_READ: ContextVar[list[int] | None] = ContextVar("playlist_shared_read", default=None)


@contextmanager
def shared_read_limit(total: int) -> Iterator[None]:
    """0.8.64 (review fix): the plans made inside share one read limit of ``total`` bytes."""

    token = _SHARED_READ.set([total])
    try:
        yield
    finally:
        _SHARED_READ.reset(token)


def _shared_read_left() -> int:
    shared = _SHARED_READ.get()
    return MAX_PLAYLIST_BYTES if shared is None else shared[0]


# A playlist read before its turn: what the read gave, or its error for when its turn comes.
type _EarlyRead = tuple[NfoFileSnapshot, bytes] | Exception


def _read_early(path: Path) -> _EarlyRead:
    try:
        return read_sidecar_file(path, maximum_bytes=MAX_PLAYLIST_BYTES)
    except (CompanionFileError, MetadataMutationError, OSError) as exc:
        return exc


def _read_charged(
    path: Path, maximum: int, early: _EarlyRead | None = None
) -> tuple[NfoFileSnapshot, bytes]:
    """A planned playlist's read, charged to the shared read limit when there is one: the bytes
    read, or what a failed read may have read. ``early``: the read already made."""

    shared = _SHARED_READ.get()
    try:
        if early is None:
            snapshot, data = read_sidecar_file(path, maximum_bytes=maximum)
        elif isinstance(early, Exception):
            raise early
        elif len(early[1]) > maximum:
            raise SidecarReadLimitError(bytes_read=0)
        else:
            snapshot, data = early
    except SidecarReadLimitError as exc:
        if shared is not None:
            shared[0] -= exc.bytes_read
        raise
    except (CompanionFileError, MetadataMutationError, OSError):
        if shared is not None:
            shared[0] -= maximum
        raise
    if shared is not None:
        shared[0] -= len(data)
    return snapshot, data


def attach_reached_roots(
    problems: list[PlaylistProblem] | None, start: int, reached: Iterable[tuple[str, bool]]
) -> None:
    """0.8.64 (review fix): give each library folder a walk could not look in (the problems
    from ``start`` on) the saved library folders inside it that the walk went through
    (:attr:`PlaylistProblem.reached_below`). The walk goes through the more specific saved
    folders first, so by its end it knows each one it reached."""

    if problems is None:
        return
    roots = tuple(reached)
    for index in range(max(0, start), len(problems)):
        problem = problems[index]
        if problem.kind != "folder" or problem.path is None or problem.reached_below is not None:
            continue
        top = _normalized(problem.path)
        prefix = top if top.endswith(os.sep) else top + os.sep
        problems[index] = replace(
            problem,
            reached_below=tuple(
                (path, recursive)
                for path, recursive in roots
                if _normalized(path).startswith(prefix)
            ),
        )


def _record_folder_problem(
    problems: list[PlaylistProblem] | None,
    path: Path,
    reason: str,
    *,
    error: BaseException | None = None,
) -> None:
    """0.8.63: a library folder the search could not look in (a missing saved root, a listing
    that failed), named as a folder whatever its name looks like."""

    _record_problem(problems, path, reason, error=error, kind="folder")


def record_missing_root(
    problems: list[PlaylistProblem],
    root: ScanRoot,
    roots: Iterable[ScanRoot],
    *,
    error: BaseException | None = None,
) -> None:
    """0.8.64: a saved library folder that is not there (both searches).

    Inside another saved library folder that includes subfolders, it is no problem at all: that
    folder's search goes through the place, and reports what it cannot look in itself. Otherwise
    it is listed as a folder the search could not look in, never holding the Apply: "no longer
    exists" (remove it from the list) when a folder above it answers, and "isn't answering" when
    none does (a drive or share that is offline, not a folder that was deleted)."""

    library_root = root.path.absolute()
    if _covered_by_another_root(library_root, roots):
        return
    reason = (
        MISSING_LIBRARY_FOLDER_REASON
        if _parent_answers(library_root)
        else UNAVAILABLE_LIBRARY_FOLDER_REASON
    )
    _record_folder_problem(problems, library_root, reason, error=error)


def _coverage_key(path: Path) -> str:
    # A mapped drive and its network path are one folder (``filesystem/path_identity``).
    return os.path.normcase(os.path.normpath(drive_spelling(os.fspath(path))))


def _covered_by_another_root(library_root: Path, roots: Iterable[ScanRoot]) -> bool:
    key = _coverage_key(library_root)
    for other in roots:
        if not other.recursive:
            continue
        above = _coverage_key(other.path.absolute())
        prefix = above if above.endswith(os.sep) else above + os.sep
        if key == above or not key.startswith(prefix):
            continue
        # The search enters only library folders (never a staging folder of an Apply).
        if all(
            is_library_directory_name(part, include_hidden=True)
            for part in key[len(prefix) :].split(os.sep)
            if part
        ):
            return True
    return False


def _parent_answers(library_root: Path) -> bool:
    """Whether a folder above ``library_root`` is there (its drive or share answers)."""

    for parent in library_root.parents:
        try:
            if stat.S_ISDIR(os.stat(parent).st_mode):
                return True
        except OSError:
            continue
    return False


def require_playlist_original(edit: PlaylistEdit) -> bytes:
    """Bind the original file object and bytes again before any staging or retirement."""
    try:
        snapshot, data = read_sidecar_file(
            edit.path, maximum_bytes=edit.original.identity.size_bytes
        )
    except (CompanionFileError, MetadataMutationError, OSError) as exc:
        raise CompanionFileError("A library playlist changed after preview.") from exc
    if snapshot != edit.original:
        raise CompanionFileError("A library playlist changed after preview.")
    return data


def bind_review_playlist_updates(
    manifest: MutationManifest,
    roots: Iterable[RootRecord],
    *,
    enabled: bool,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    search: PlaylistSearch | None = None,
    notes: list[PlaylistProblem] | None = None,
    factory: SessionFactory | None = None,
) -> tuple[MutationManifest, tuple[PlaylistProblem, ...]]:
    """0.8.64: the review's plain notes are added to ``notes`` when it is given. 0.9.10:
    ``factory`` in Review, whose song can be a part of a longer Apply (``apply_parts``)."""
    from beatneat.application.apply_parts import part_playlists

    if not enabled or not manifest.requires_source_removal:
        return manifest, ()
    try:
        review = plan_playlist_review(
            (ScanRoot(root.path, root.recursive) for root in roots if root.available),
            {manifest.source.path: manifest.target_path},
            cancelled=cancelled,
            progress=progress,
            search=search,
        )
        review = part_playlists(review, [manifest], factory) if factory else review
        if notes is not None:
            notes.extend(review.notes)
        return bind_mutation_playlists(manifest, review.edits), review.problems
    except CompanionFileError as exc:
        raise MetadataMutationError(str(exc)) from exc


def require_playlist_folders(
    edits: tuple[PlaylistEdit, ...],
    factory: SessionFactory,
    *,
    away: bool = False,
    inbox: Path | None = None,
) -> None:
    """Each playlist is in a saved library folder that is there (``away``: or is away now).
    ``inbox``: or beside the songs of this Inbox folder, which a move of its songs names."""

    kodi_folders: set[str] = set()
    with factory() as session:
        allowed = {
            root.path.absolute(): root.recursive
            for root in RootRepository(session).list_roots()
            if root.available or away
        }
        if any(edit.kodi is not None for edit in edits):
            from beatneat.db.settings_repository import UserSettingsRepository

            kodi_folders = {
                _normalized(device.playlist_folder)
                for device in UserSettingsRepository(session).load().media_server_kodi
                if device.playlist_folder
            }
    for edit in edits:
        if edit.kodi is not None:
            # 0.8.64: a Kodi playlist stays directly in a device's Kodi: Playlist folder.
            if (
                _normalized(edit.library_root) not in kodi_folders
                or edit.path.parent != edit.library_root
            ):
                raise MetadataMutationError(
                    "A reviewed Kodi playlist is no longer in a Kodi: Playlist folder. Set "
                    "the folder again in Settings to go on."
                )
        elif (
            inbox is not None
            and _normalized(edit.library_root) == _normalized(inbox)
            and edit.path.is_relative_to(inbox)
        ):
            continue
        elif edit.library_root not in allowed or (
            not allowed[edit.library_root] and edit.path.parent != edit.library_root
        ):
            raise MetadataMutationError(
                "A reviewed playlist is no longer in a saved library folder."
            )


def require_playlist_roots(
    edits: tuple[PlaylistEdit, ...],
    factory: SessionFactory,
    *,
    require_resolved_removals: bool = False,
    exclude_conversion_id: str = "",
    inbox: Path | None = None,
) -> None:
    if not edits:
        return
    require_playlist_folders(edits, factory, inbox=inbox)
    for edit in edits:
        _assert_no_reparse_components(edit.path)
        try:
            require_safe_streams(edit.path)
        except FileNotFoundError:
            # Recovery can be between retirement and publication. No object to displace.
            pass
        except CompanionFileError as error:
            raise MetadataMutationError(str(error)) from error
    if require_resolved_removals:
        from beatneat.application.removal_playlists import (
            require_no_pending_managed_playlist_edits,
        )

        try:
            require_no_pending_managed_playlist_edits(
                edits,
                factory,
                exclude_conversion_id=exclude_conversion_id,
            )
        except CompanionFileError as exc:
            raise MetadataMutationError(str(exc)) from exc


def playlist_replacement_data(edit: PlaylistEdit, changes: Mapping[Path, Path | None]) -> bytes:
    original = require_playlist_original(edit)
    rewrite = edit.rewrite(original, changes)
    if (
        rewrite is None
        or rewrite.entries != edit.entries
        or (len(rewrite.data), hashlib.sha256(rewrite.data).hexdigest())
        != (edit.updated_size, edit.updated_sha256)
    ):
        raise CompanionFileError("The exact playlist change must be previewed again.")
    return rewrite.data


def _indexed_playlist_paths(
    search: PlaylistSearch,
    roots: Iterable[ScanRoot],
    changes: Mapping[Path, Path | None],
    *,
    problems: list[PlaylistProblem] | None,
    cancelled: Callable[[], bool] | None,
    progress: Callable[[int], None] | None,
) -> Iterator[tuple[Path, Path]]:
    """0.8.61: the playlists the index finds for ``changes`` (see :func:`plan_playlist_review`);
    ``progress`` hears the folders listed, ``search.progress`` also their total."""

    detailed = search.progress

    def report(done: int, total: int | None) -> None:
        if progress is not None:
            progress(done)
        if detailed is not None:
            detailed(done, total)

    return search.index.search(
        roots,
        changes,
        problems=problems,
        use_index=search.use_index,
        full_listing_days=search.full_listing_days,
        lanes=search.lanes,
        cancelled=cancelled,
        paused=search.paused,
        progress=report if progress is not None or detailed is not None else None,
        targeted=search.targeted,
        skip=search.skip,
        on_whole_check=search.on_whole_check,
    )


def _playlist_paths(
    roots: Iterable[ScanRoot],
    *,
    problems: list[PlaylistProblem] | None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
) -> Iterator[tuple[Path, Path]]:
    # At overlapping roots, the more specific root supplies the authority for matching entries.
    ordered_roots = sorted(roots, key=lambda item: (-len(item.path.parts), _normalized(item.path)))
    start = 0 if problems is None else len(problems)
    reached: list[tuple[str, bool]] = []
    try:
        yield from _walk_roots(
            ordered_roots,
            problems=problems,
            reached=reached,
            cancelled=cancelled,
            progress=progress,
        )
    finally:
        attach_reached_roots(problems, start, reached)


def _walk_roots(
    ordered_roots: list[ScanRoot],
    *,
    problems: list[PlaylistProblem] | None,
    reached: list[tuple[str, bool]],
    cancelled: Callable[[], bool] | None,
    progress: Callable[[int], None] | None,
) -> Iterator[tuple[Path, Path]]:
    visited: dict[str, bool] = {}
    yielded: set[str] = set()
    entries = 0
    listed = 0
    for root in ordered_roots:
        library_root = root.path.absolute()
        if ".." in library_root.parts:
            raise CompanionFileError("A playlist library root is not canonical.")
        try:
            _assert_no_reparse_components(library_root)
        except MetadataMutationError:
            if problems is not None:
                _record_folder_problem(
                    problems,
                    library_root,
                    "The saved library folder uses a link or reparse point.",
                )
            continue
        except OSError as exc:
            _record_folder_problem(
                problems, library_root, "Could not verify the library folder.", error=exc
            )
            continue
        # Native path strings keep a wide directory frontier out of the cyclic GC's tracked
        # objects. Build Path values only for candidate playlists and problem details.
        root_directory = os.fspath(library_root)
        pending = [root_directory]
        while pending:
            if cancelled is not None and cancelled():
                raise PlaylistReviewStopped("The playlist search was cancelled.")
            folder = pending.pop()
            key = _normalized(folder)
            if key in visited and (visited[key] or not root.recursive):
                continue
            visited[key] = root.recursive
            listed += 1
            if progress is not None:
                progress(listed)
            try:
                listing = _playlist_folder(folder, key, entry_limit=_MAX_ENTRIES - entries)
            except _DirectoryEntryLimit as exc:
                _record_folder_problem(problems, Path(folder), ENTRY_LIMIT_REASON, error=exc)
                return
            except _DirectoryListingError as exc:
                entries += exc.entries_checked
                cause = exc.__cause__
                reason = (
                    folder_failure_reason(Path(folder), cause)
                    if isinstance(cause, OSError)
                    else str(exc)
                )
                _record_folder_problem(problems, Path(folder), reason, error=exc)
                continue
            except FileNotFoundError as exc:
                if folder != root_directory:
                    _record_folder_problem(
                        problems, Path(folder), folder_failure_reason(Path(folder), exc), error=exc
                    )
                elif problems is not None:
                    record_missing_root(problems, root, ordered_roots, error=exc)
                continue
            except (CompanionFileError, OSError) as exc:
                _record_folder_problem(
                    problems, Path(folder), folder_failure_reason(Path(folder), exc), error=exc
                )
                continue
            if listing is None:
                continue
            if folder == root_directory:
                reached.append((root_directory, root.recursive))
            entries += listing.entry_count
            for name in listing.playlists:
                path = Path(folder, name)
                path_key = _normalized(path)
                if path_key not in yielded:
                    yielded.add(path_key)
                    yield library_root, path
            if root.recursive:
                pending.extend(os.path.join(folder, name) for name in reversed(listing.folders))


def _playlist_folder(folder: str, key: str, *, entry_limit: int) -> _FolderListing | None:
    identity = _directory_identity(folder)
    if identity is None:
        return None
    # Reuse names only when the filesystem reports a file ID and a directory change stamp.
    _, inode, modified_ns, change_stamp = identity
    identifiable = (
        inode > 0
        and modified_ns > 0
        and change_stamp is not None
        # Rapid namespace changes can share a Windows timestamp. Recent directories are relisted
        # until their reported change time is outside that window.
        and (
            os.name != "nt"
            or change_stamp < time_ns() // 100 + _FILETIME_UNIX_OFFSET - _RECENT_FILETIME_TICKS
        )
    )
    if identifiable and (cached := _PLAYLIST_LISTINGS.get(key, identity)) is not None:
        _require_entry_limit(cached.entry_count, entry_limit)
        return cached

    folders: list[str] = []
    playlists: list[str] = []
    count = 0
    try:
        with os.scandir(folder) as entries:
            for count, entry in enumerate(entries, start=1):
                _require_entry_limit(count, entry_limit)
                name = entry.name
                if (
                    name.casefold().endswith(_PLAYLIST_ENDINGS)
                    and Path(name).suffix.casefold() in PLAYLIST_SUFFIXES
                    and entry.is_file(follow_symlinks=False)
                    and not _is_link(entry)
                ):
                    playlists.append(name)
                elif (
                    entry.is_dir(follow_symlinks=False)
                    and is_library_directory_name(name, include_hidden=True)
                    and not _is_link(entry)
                ):
                    folders.append(name)
        current_identity = _directory_identity(folder)
    except OSError as exc:
        raise _DirectoryListingError(UNREADABLE_FOLDER_REASON, count) from exc
    if identity != current_identity:
        raise _DirectoryListingError("A library folder changed during playlist review.", count)
    listing = _FolderListing(identity, count, tuple(sorted(folders)), tuple(sorted(playlists)))
    if identifiable:
        _PLAYLIST_LISTINGS.remember(key, listing)
    return listing


def _directory_identity(folder: str) -> _DirectoryIdentity | None:
    info = os.lstat(folder)
    if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        return None
    change_stamp: int | None = info.st_ctime_ns
    if os.name == "nt":
        # Python's Windows ctime reports creation time. FileBasicInfo gives the NT change time.
        native = windows_directory_stamp(folder)
        change_stamp = None
        if native is not None:
            stamp, attributes = native
            if attributes & _REPARSE_POINT or not attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
                return None
            change_stamp = stamp if stamp > 0 else None
    return info.st_dev, info.st_ino, info.st_mtime_ns, change_stamp


def _require_entry_limit(count: int, limit: int) -> None:
    if count > limit:
        raise _DirectoryEntryLimit(ENTRY_LIMIT_REASON)


def _is_link(entry: os.DirEntry[str]) -> bool:
    if entry.is_symlink() or entry.is_junction():
        return True
    if os.name != "nt":
        return False
    attributes = entry.stat(follow_symlinks=False).st_file_attributes
    return bool(attributes & _REPARSE_POINT)


def _entry_from_document(value: object) -> PlaylistEntryChange:
    record = _require_exact_dict(value, {"line", "before", "after"})
    after = record["after"]
    return PlaylistEntryChange(
        _require_int(record["line"]),
        _require_text(record["before"]),
        None if after is None else _require_text(after),
    )


def _invalid_entry(text: str) -> bool:
    return text.startswith("#") or any(character in text for character in "\r\n\x00")


def _normalized(path: Path | str) -> str:
    return os.path.normcase(os.path.normpath(path))
