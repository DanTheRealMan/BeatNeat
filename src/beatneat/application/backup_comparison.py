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
  changed that path (counted); **gone before the first scan** when it changed before the app
  first saw the file (its modification time is older than the record's first scan) or the app
  never scanned it; otherwise an **unexpected** ``changed`` finding;
* no Library file: the app's records are followed (``application/library_history``):
  - a rename or move the app made leads to a Library file: **moved by the app** (counted);
  - a managed removal: a **poorer duplicate** when it was a duplicate copy's removal and the copy
    it kept is in the Library; **removed by the app** for any other removal (Library Delete,
    an unreadable file); **unexpected** when the kept copy is gone too;
  - no removal and the app never saw the path: **gone before the first scan**;
  - no removal although the app saw the file: **unexpected**.

A removed file whose managed-recovery copy is still there (its recorded size) and whose path is
free names its removal (``restore_operation_id``): the restore goes through the recovery's own
restore (``library.recovery.restore.preview`` / ``.execute``), which checks and approves it.
Nothing here writes: the mirrors and the Library are only listed (and read for hashes).
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final, Literal

from beatneat.application.library_history import (
    LibraryHistory,
    Removal,
    path_key,
    recovery_state,
)
from beatneat.audio.media import is_hidden_or_staging_name, is_library_media_path
from beatneat.audio.unsupported_audio import unsupported_audio_format
from beatneat.domain.genre_restore import MirrorRoot

type CompareDepth = Literal["sizes", "hashes"]
FINDING_CLASSES: Final = ("unexpected", "removed_by_app", "poorer_duplicate", "before_first_scan")
COUNTED_CLASSES: Final = ("unchanged", "moved_by_app", "written_by_app")
KINDS: Final = ("missing", "changed", "zero_length")
CLASS_LABELS: Final[dict[str, str]] = {
    "unexpected": "Unexpected",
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
}
_CHUNK: Final = 1_048_576
_REPARSE_POINT: Final = 0x400


@dataclass(frozen=True, slots=True)
class ListedFile:
    relative: str
    size: int
    mtime_ns: int


def wanted(name: str) -> bool:
    """An audio file the comparison looks at (a format the Library reads, or other audio)."""

    if is_hidden_or_staging_name(name):
        return False
    return is_library_media_path(name) or unsupported_audio_format(name) is not None


def list_audio(
    root: Path, *, is_cancelled: Callable[[], bool] | None = None
) -> dict[str, ListedFile] | None:
    """Every audio file below ``root`` by its relative path (``/``, case folded), from the
    folder listings alone (links never followed; None when cancelled)."""

    found: dict[str, ListedFile] = {}
    stack = [root]
    while stack:
        if is_cancelled is not None and is_cancelled():
            return None
        folder = stack.pop()
        try:
            with os.scandir(folder) as iterator:
                entries = list(iterator)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if not is_hidden_or_staging_name(entry.name):
                        stack.append(Path(entry.path))
                    continue
                if not wanted(entry.name):
                    continue
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
            ):
                continue
            relative = str(PurePosixPath(*Path(entry.path).relative_to(root).parts))
            found[relative.casefold()] = ListedFile(relative, info.st_size, info.st_mtime_ns)
    return found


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
        }


@dataclass(slots=True)
class Comparison:
    """What one pass found: the findings, the counted classes and where it stands."""

    findings: list[Finding] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)
    listed: int = 0
    next_offset: int | None = None
    stopped: bool = False
    mirrors: list[dict[str, Any]] = field(default_factory=list)
    start_offset: int = 0
    listing_revision: str | None = None


class _Present:
    """Whether a path key is a Library file now (every Library root's listing)."""

    def __init__(self, listings: Mapping[str, Mapping[str, ListedFile]]) -> None:
        self.keys: dict[str, tuple[str, ListedFile]] = {}
        for root, listing in listings.items():
            for item in listing.values():
                path = str(Path(root).joinpath(*PurePosixPath(item.relative).parts))
                self.keys[path_key(path)] = (path, item)

    def __call__(self, key: str) -> bool:
        return key in self.keys

    def path(self, key: str) -> str | None:
        found = self.keys.get(key)
        return None if found is None else found[0]


def _restorable(removal: Removal, state: str, present: _Present) -> str | None:
    if state != "present" or present(path_key(removal.path)):
        return None
    return removal.operation_id


def classify_missing(
    index: int,
    library_path: str,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
    present: _Present,
) -> Finding | str:
    """A mirror file with no Library file at its path: a finding or a counted class."""

    key = path_key(library_path)
    chain = history.chain(key, present)
    if len(chain) > 1 and present(chain[-1]):
        return "moved_by_app"
    removal = history.removal_of(chain)
    common: dict[str, Any] = {
        "index": index,
        "kind": "missing",
        "library_path": library_path,
        "mirror_path": mirror_path,
        "mirror_size": mirror.size,
        "library_size": None,
    }
    if removal is not None:
        state = recovery_state(removal)
        restore = _restorable(removal, state, present)
        if removal.reason == "duplicate":
            kept = removal.kept_path
            kept_chain = history.chain(path_key(kept), present) if kept else []
            if kept_chain and present(kept_chain[-1]):
                return Finding(
                    **common,
                    klass="poorer_duplicate",
                    note=(
                        "Removed as a poorer duplicate; the copy it kept is in the Library"
                        + (f" ({removal.detail})" if removal.detail else "")
                    ),
                    current_path=present.path(kept_chain[-1]),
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


def classify_changed(
    index: int,
    library_path: str,
    library: ListedFile,
    mirror: ListedFile,
    mirror_path: str,
    history: LibraryHistory,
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
            note="The Library file is empty (0 bytes); the mirror copy has its bytes",
        )
    if history.written_any([key]):
        return "written_by_app"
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
        listing = list_audio(Path(pair.mirror_root), is_cancelled=is_cancelled)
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
    if progress is not None:
        progress(0, 0, "Listing the Library")
    roots = list(
        dict.fromkeys(
            [
                *(pair.library_root for pair, _listing in mirrors),
                *(str(root) for root in library_roots if Path(root).is_dir()),
            ]
        )
    )
    libraries: dict[str, dict[str, ListedFile]] = {}
    for root in roots:
        listing = list_audio(Path(root), is_cancelled=is_cancelled)
        if listing is None:
            result.stopped = True
            result.next_offset = start
            return result
        libraries[root] = listing
    present = _Present(libraries)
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
            outcome = classify_missing(index, library_path, mirror, mirror_path, history, present)
        elif library.size == mirror.size and (
            depth == "sizes"
            or library.size == 0
            or sha256_of(Path(library_path)) == sha256_of(Path(mirror_path))
        ):
            outcome = "unchanged"
        else:
            outcome = classify_changed(index, library_path, library, mirror, mirror_path, history)
        if isinstance(outcome, str):
            result.counts[outcome] += 1
        else:
            result.counts[outcome.klass] += 1
            result.counts[f"kind_{outcome.kind}"] += 1
            result.findings.append(outcome)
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
    "classify_changed",
    "classify_missing",
    "compare",
    "list_audio",
    "sha256_of",
    "wanted",
]
