"""Move the files of one album to new names without keeping a copy (0.9.6, T1177).

The whole-library Rename only moves songs: each file keeps its bytes and its file number, and a
journaled reverse move is its Undo. Nothing here copies, overwrites or deletes a music file.

**Contract for the run.** The run builds one :class:`AlbumMovePlan` per album from the preview
(:func:`capture_member` for every member, then :func:`album_plan`), and calls
:meth:`MoveWithoutCopy.execute` with a unique operation ID. ``on_intent`` runs inside the very
transaction that records the durable intent, so the run's receipt link and the intent commit
together. :meth:`MoveWithoutCopy.recover_pending` settles interrupted albums at the start and
before Continue. :meth:`MoveWithoutCopy.check_undo` and :meth:`MoveWithoutCopy.undo` reverse one
committed album.

**Eligibility.** One verified volume: a local NTFS volume (checked by the volume GUID and serial,
never the drive letter) or one SMB share (the same server and share, as the handle reports
them). A stable nonzero file ID, one link, a regular file. Anything else is :class:`Ineligible`:
the run uses the copy route or holds the album.

**Names.** :func:`target_name_problems` is the one check of names, for every route: each old and
new name lies below the library root (whole path parts), is kept by the drive exactly as written
(no trailing dot or space, no device name, no ``:``, no control or unstorable character, nothing
GetFullPathNameW changes), and spells each folder one way. After every rename the open file's
full final path must be the library root's final path plus the planned folders and name.

**One read per file.** The preview may skip the bytes (:func:`capture_member_quick`). The move
holds every file of the album, compares its identity with the plan, and reads it once through
that handle; the journal keeps that SHA-256 (``plan_document.hashes``). Nothing is read after a
rename by handle: on one volume or share it cannot change the bytes, and a copy would have
another file ID. Recovery proves files by file ID, size and times, and reads only where that is
uncertain. Undo reads each file once and compares it with the SHA-256 of the move.

**Journal** (migration ``0194_move_journal``):

* ``album_move_plans``: ``operation_id`` (32 hex, key), ``kind`` (``move`` or ``undo``),
  ``parent_operation_id`` (the move an Undo reverses), ``run_id`` (32 hex or NULL),
  ``album_key``, ``plan_digest`` (:attr:`AlbumMovePlan.digest`), ``plan_document`` (JSON: ``plan``
  is :meth:`AlbumMovePlan.document`, plus ``kind``, ``intermediates``, ``folders`` and
  ``hashes``),
  ``member_count``, ``created_at`` (ns since 1970). Insert only.
* ``album_move_events``: ``sequence``, ``operation_id``, ``event_index`` (1, 2, ...), ``phase``
  (``INTENT``, ``MEMBER_MOVED``, ``COMMITTED``, ``REVERSING``, ``MEMBER_RETURNED``,
  ``ROLLED_BACK``, ``RECOVERY_REQUIRED``, ``KEPT``), ``member_ordinal``, ``details`` (JSON
  object), ``occurred_at`` (ns since 1970). Append only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, cast

from sqlalchemy.exc import SQLAlchemyError

from beatneat.application import exact_files, navidrome_moves
from beatneat.application import filesystem_safety as safety
from beatneat.application import recovery_availability as availability
from beatneat.db import move_journal
from beatneat.db.move_journal import MoveJournal, StoredMove
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.filesystem import file_identity as files
from beatneat.filesystem import no_replace
from beatneat.filesystem.file_identity import ObjectFacts
from beatneat.writing_authority import changes_files

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.db.engine import SessionFactory

type MemberKind = Literal["song", "companion", "folder_file"]
type IneligibleReason = Literal[
    "different_volume",
    "network_volume",
    "unsupported_file_system",
    "unsupported_platform",
    "no_stable_file_id",
    "hard_link",
    "not_a_regular_file",
    "link_in_path",
    "source_missing",
    "destination_occupied",
    "folder_case_change",
    "folder_spelling_differs",
    "same_path",
    "duplicate_source",
    "duplicate_target",
    "target_is_member_source",
    "changed",
    "in_use",
    "drive_away",
    "unsafe_name",
    "outside_library",
    "two_folder_spellings",
]
type Outcome = Literal[
    "committed", "refused", "rolled_back", "waiting", "recovery_required", "kept"
]
type Where = Literal[
    "original", "destination", "intermediate", "both", "neither", "mismatch", "unreachable"
]

MEMBER_KINDS: Final = frozenset({"song", "companion", "folder_file"})
MAX_MEMBERS: Final = 1024
PLAN_VERSION: Final = 1
# The longest note :meth:`MoveWithoutCopy.keep` stores, in characters.
KEEP_NOTE_LIMIT: Final = 4000


class MoveRefused(Exception):
    """A check before the durable intent failed. Nothing was recorded or moved."""

    def __init__(self, problems: tuple[MemberProblem, ...], message: str) -> None:
        super().__init__(message)
        self.problems = problems


@dataclass(frozen=True, slots=True)
class FileIdentity:
    """One file object as the preview saw it.

    ``volume_serial``: decimal text, from the same source as ``file_id``.
    ``volume_name``: the volume GUID path of a local Windows volume, ``\\\\server\\share`` of an
    SMB share (from the handle), the mount point on Linux.
    ``file_system``: as the volume reports it (``NTFS``, ``ext4``); never trusted on a share.
    ``file_id``: its source, a colon and the number: ``id128:<32 hex>`` (FILE_ID_INFO),
    ``index64:<16 hex>`` (BY_HANDLE_FILE_INFORMATION, where FILE_ID_INFO fails, as on Samba)
    or ``inode:<decimal>`` (Linux). IDs of two sources never match.
    ``changed_ns``: FILE_BASIC_INFO.ChangeTime in 100 ns units since 1601 (Windows) or
    ``st_ctime_ns``. Never a reason to refuse: attribute changes (the archive bit, backup
    software) move it without touching the bytes. Recovery uses it only to skip a read.
    ``sha256_hex``: empty from :func:`capture_member_quick`; the move reads the file once and
    journals the hash.
    """

    volume_serial: str
    volume_name: str
    file_system: str
    file_id: str
    size_bytes: int
    modified_ns: int
    changed_ns: int
    sha256_hex: str

    def document(self) -> dict[str, object]:
        return {
            "volume_serial": self.volume_serial,
            "volume_name": self.volume_name,
            "file_system": self.file_system,
            "file_id": self.file_id,
            "size_bytes": self.size_bytes,
            "modified_ns": self.modified_ns,
            "changed_ns": self.changed_ns,
            "sha256_hex": self.sha256_hex,
        }


@dataclass(frozen=True, slots=True)
class MoveMember:
    """One file of the album: a song, a companion (same-stem file) or another folder file."""

    ordinal: int
    kind: MemberKind
    source: Path
    target: Path
    identity: FileIdentity

    def document(self) -> dict[str, object]:
        return {
            "ordinal": self.ordinal,
            "kind": self.kind,
            "source": str(self.source),
            "target": str(self.target),
            "identity": self.identity.document(),
        }


@dataclass(frozen=True, slots=True)
class Ineligible:
    """Why a member cannot move without a copy. ``reason`` is stable, ``message`` plain."""

    source: Path
    target: Path
    reason: IneligibleReason
    message: str
    ordinal: int | None = None


@dataclass(frozen=True, slots=True)
class AlbumMovePlan:
    """What the person approved for one album. Paths are kept exactly as given, never resolved.

    ``document()`` is the canonical form; ``digest`` is the SHA-256 of its JSON with sorted keys,
    no spaces and UTF-8 text. ``run_id`` is part of both, so a plan is bound to its run.
    """

    album_key: str
    library_root: Path
    members: tuple[MoveMember, ...]
    run_id: str | None = None

    def document(self) -> dict[str, object]:
        return {
            "version": PLAN_VERSION,
            "album_key": self.album_key,
            "run_id": self.run_id,
            "library_root": str(self.library_root),
            "members": [member.document() for member in self.members],
        }

    @property
    def digest(self) -> str:
        return document_digest(self.document())


def document_digest(document: dict[str, object]) -> str:
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class MemberProblem:
    """One reason an album stopped, by member ordinal (None: the album as a whole)."""

    ordinal: int | None
    path: Path | None
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class AlbumMoveResult:
    """What became of one album.

    * ``committed``: every member is at its new name and the Library follows.
    * ``refused``: a check before the intent failed. Nothing was recorded or moved.
    * ``rolled_back``: the intent was recorded, something failed, every moved file is back.
    * ``waiting``: a drive went away, a file is in use or the journal cannot be written. The files
      stay as they are; :meth:`MoveWithoutCopy.recover_pending` settles them before Continue.
    * ``recovery_required``: the files did not prove where they are, or a return path is taken.
      Everything stays in place for Recovery attention.
    * ``kept``: a person checked an album that needed attention and left its files as they are
      (:meth:`MoveWithoutCopy.keep`). It no longer blocks scans or Continue.

    ``moved``: the (old, new) names of a committed album.
    """

    operation_id: str
    outcome: Outcome
    problems: tuple[MemberProblem, ...] = ()
    message: str = ""
    moved: tuple[tuple[Path, Path], ...] = ()


@dataclass(frozen=True, slots=True)
class UndoCheck:
    """Whether a committed album can go back now. Read only.

    Problem codes: ``changed`` (the song's bytes changed since the move, or its size or time
    while it kept its file number: undo that edit first), ``replaced`` (what has its new name
    cannot be the song: not a plain file, or on another drive), ``missing`` (it is no longer at its
    new name: a later Rename may have moved it), ``occupied`` (another file has a return path),
    ``in_use``, ``not_committed``, ``already_undone``, ``pending`` (an Undo is unfinished). A file
    with another file number but the move's bytes (a later Rename that was undone) is unchanged.
    """

    operation_id: str
    ok: bool
    problems: tuple[MemberProblem, ...] = ()
    message: str = ""


@dataclass(frozen=True, slots=True)
class MemberLocation:
    """Where one member's file is now (:meth:`MoveWithoutCopy.locate`), proved by the recorded
    file ID, size and modification time only; nothing is read or hashed.

    ``where``: ``original`` (its old name), ``destination`` (its new name), ``intermediate`` (the
    temporary name of a case-only rename), ``both`` (it answers at two names), ``neither`` (at
    none), ``mismatch`` (its number answers at a name, but spelled otherwise or with another size
    or time), ``unreachable`` (the drive did not answer now). ``message``: plain text.
    """

    ordinal: int
    kind: MemberKind
    source: Path
    target: Path
    where: Where
    message: str


@dataclass(frozen=True, slots=True)
class MoveRecoverySummary:
    """What one recovery pass did, by operation ID."""

    examined: int = 0
    committed: tuple[str, ...] = ()
    rolled_back: tuple[str, ...] = ()
    waiting: tuple[str, ...] = ()
    attention: tuple[str, ...] = ()
    results: tuple[AlbumMoveResult, ...] = ()


# Called inside the transaction that records the intent, before it commits.
type IntentHook = Callable[[Session, str], None]
# Called once per album inside the COMMITTED transaction with (member, old name, new name).
type Projection = Callable[
    [Session, Sequence[tuple[MoveMember, Path, Path]]], dict[str, int] | None
]


_OPERATION_ID: Final = re.compile(r"[0-9a-f]{32}")
_MARKER: Final = "case-move"


@dataclass(slots=True)
class _Held:
    """One source open with protection. ``facts``: right after it was checked (and read).
    ``at``: its name now. ``digest``: its SHA-256 when it was read through this handle.
    ``root``, ``root_final``: the plan's library root and its final path, against which every
    rename of this file is proved. ``visibility``: its Hidden and System bits, noted once, before
    it first gets the name in between (``finish_file``)."""

    member: MoveMember
    fd: int
    facts: ObjectFacts
    at: Path
    digest: str = ""
    root: Path = Path()
    root_final: str = ""
    visibility: int | None = None


@dataclass(slots=True)
class ProtectedAlbum:
    """Every source of one plan, open so that no other program can write, rename or delete it,
    checked against the plan and read once through that handle: the SHA-256 the journal keeps
    for Undo. ``continuous``: the system enforces that no other program writes while the handles
    are held (Windows); elsewhere nothing keeps writers out.

    :meth:`MoveWithoutCopy.execute` consumes it: its handles are closed afterwards."""

    plan: AlbumMovePlan
    continuous: bool
    held: list[_Held] = field(default_factory=list)
    closed: bool = False

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            for held in self.held:
                with suppress(OSError):
                    os.close(held.fd)


@dataclass(frozen=True, slots=True)
class _Layout:
    intermediates: dict[int, Path]
    # The folders missing when the move was laid out (made after the intent if still missing).
    folders: tuple[Path, ...]


class _Stop(Exception):
    """A file operation of the album could not go on. ``code`` names it for the result."""

    def __init__(self, code: str, message: str, member: MoveMember | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.member = member


class _NavidromeBusy(Exception):
    """A Navidrome scan is reading one of the album's folders."""


# -- preview ---------------------------------------------------------------------------------------


def _link_free(path: Path) -> bool:
    from beatneat.application.metadata_mutation import (
        MetadataMutationError,
        _assert_no_reparse_components,
    )

    try:
        _assert_no_reparse_components(path)
    except MetadataMutationError:
        return False
    return True


def _nearest_folder(
    path: Path, *, source: str = ""
) -> tuple[Path, ObjectFacts | None, tuple[Path, ...]]:
    """The nearest existing ancestor of ``path`` (itself included), its facts (read with the ID
    ``source`` of the file that goes there), and the folders missing below it, top down."""
    missing: list[Path] = []
    current = path
    while True:
        facts = files.path_facts(current, source=source)
        if facts is not None or current.parent == current:
            return current, facts, tuple(reversed(missing))
        missing.append(current)
        current = current.parent


def _same_volume(facts: ObjectFacts, identity: FileIdentity) -> bool:
    return (
        facts.volume.serial == identity.volume_serial
        and bool(identity.volume_name)
        and facts.volume.name.casefold() == identity.volume_name.casefold()
    )


def _case_only(source: Path, target: Path) -> bool:
    """The same folder and a name that differs only in case."""
    return (
        str(source.parent) == str(target.parent)
        and source.name != target.name
        and files.simple_fold(source.name) == files.simple_fold(target.name)
    )


def _ineligible(
    source: Path, target: Path, reason: IneligibleReason, message: str, ordinal: int | None = None
) -> Ineligible:
    return Ineligible(source, target, reason, message, ordinal)


def _unavailable(error: BaseException) -> bool:
    """A drive away, a file in use, or a question about a file the drive did not answer now."""
    return availability.unavailable(error) or isinstance(error, files.IdentityUnavailable)


def _fold(text: str) -> str:
    """Path text as the file system compares it: without case on Windows."""
    return files.simple_fold(text) if os.name == "nt" else text


def _below(root: Path, path: Path) -> bool:
    """``path`` lies inside ``root``, compared by whole path parts (``Lib`` is not ``Library2``)."""
    if len(path.parts) <= len(root.parts):
        return False
    return all(
        _fold(own) == _fold(other) for own, other in zip(root.parts, path.parts, strict=False)
    )


def _name_ineligible(path: Path, *, library_root: Path | None) -> Ineligible | None:
    try:
        problem = files.name_problem(path)
    except (OSError, ValueError) as error:
        problem = f'"{path}" cannot be checked: {error}'
    if problem is not None:
        return _ineligible(path, path, "unsafe_name", problem)
    if library_root is not None and not _below(library_root, path):
        return _ineligible(
            path, path, "outside_library", f'"{path}" is not inside "{library_root}".'
        )
    return None


def target_name_problems(targets: Sequence[Path], *, library_root: Path) -> tuple[Ineligible, ...]:
    """Every new name that cannot be used as written: pure, nothing is opened.

    For any route (also the copy route), over the targets of one or several albums together.
    Each target gets at most one :class:`Ineligible`, with ``source`` and ``target`` set to that
    target and ``ordinal`` None (the caller maps targets to albums). Reasons:

    * ``unsafe_name``: a part ends with a dot or a space, is a Windows device name (``CON``,
      ``PRN``, ``AUX``, ``NUL``, ``COM0``-``COM9``, ``LPT0``-``LPT9``, superscript digits
      included, with or without an extension), holds ``:``, ``<>"|?*`` or a control character,
      holds text UTF-8 cannot store, is ``.`` or ``..``, uses a device path prefix, or the path is
      one GetFullPathNameW would change (Windows rules apply on Windows only);
    * ``outside_library``: not inside ``library_root``, compared by whole path parts;
    * ``two_folder_spellings``: the targets spell one folder two ways (``New`` and ``NEW``) where
      folders compare without case; every target using either spelling gets one, naming both.
    """

    problems: dict[int, Ineligible] = {}
    for index, target in enumerate(targets):
        if not target.is_absolute():
            problems[index] = _ineligible(
                target, target, "unsafe_name", f'"{target}" is not a full path.'
            )
            continue
        refused = _name_ineligible(target, library_root=library_root)
        if refused is not None:
            problems[index] = refused
    spellings: dict[str, dict[str, list[int]]] = {}
    for index, target in enumerate(targets):
        if index in problems:
            continue
        anchor, folders = target.anchor, target.parts[1:-1] if target.anchor else target.parts[:-1]
        for depth in range(1, len(folders) + 1):
            spelled = "\\".join(folders[:depth]) if os.name == "nt" else "/".join(folders[:depth])
            key = _fold(anchor) + _fold(spelled)
            spellings.setdefault(key, {}).setdefault(anchor + spelled, []).append(index)
    for variants in spellings.values():
        if len(variants) < 2:
            continue
        both = " and ".join(f'"{spelling}"' for spelling in sorted(variants))
        for indexes in variants.values():
            for index in indexes:
                problems.setdefault(
                    index,
                    _ineligible(
                        targets[index],
                        targets[index],
                        "two_folder_spellings",
                        f"One folder is spelled two ways: {both}.",
                    ),
                )
    return tuple(problems[index] for index in sorted(problems))


def check_eligibility(source: Path, target: Path) -> Ineligible | None:
    """Whether this member can move without a copy, without reading its bytes."""

    if not source.is_absolute() or not target.is_absolute():
        raise ValueError("A move needs absolute paths.")
    name = source.name
    if os.name != "nt" and not sys.platform.startswith("linux"):
        return _ineligible(source, target, "unsupported_platform", "This system cannot prove it.")
    if str(source) == str(target):
        return _ineligible(source, target, "same_path", f'"{name}" already has this name.')
    for path in (source, target):
        unsafe = _name_ineligible(path, library_root=None)
        if unsafe is not None:
            return replace(unsafe, source=source, target=target)
    if not _link_free(source) or not _link_free(target):
        return _ineligible(source, target, "link_in_path", f'A link is on the way to "{name}".')
    try:
        facts = files.path_facts(source)
        if facts is None:
            return _ineligible(source, target, "source_missing", f'"{name}" is not there.')
        if not facts.regular or facts.delete_pending:
            return _ineligible(
                source, target, "not_a_regular_file", f'"{name}" is not a plain file.'
            )
        if facts.links != 1:
            return _ineligible(
                source, target, "hard_link", f'"{name}" has {facts.links} names (hard links).'
            )
        if facts.volume.remote and os.name != "nt":
            return _ineligible(source, target, "network_volume", f'"{name}" is on a network drive.')
        if not files.supported(facts.volume):
            kind = facts.volume.file_system or "this drive"
            return _ineligible(
                source,
                target,
                "unsupported_file_system",
                f'"{name}" is on {kind}, which cannot prove a move.',
            )
        if not facts.stable_id or not facts.volume.name:
            return _ineligible(
                source, target, "no_stable_file_id", f'The drive gives "{name}" no lasting number.'
            )
        again = files.path_facts(source)
        if again is None or not again.same_object(facts):
            return _ineligible(
                source, target, "no_stable_file_id", f'The number of "{name}" did not stay.'
            )
        anchor, folder, _missing = _nearest_folder(
            target.parent, source=files.id_source(facts.file_id)
        )
        if folder is None or not folder.directory:
            return _ineligible(
                source, target, "destination_occupied", f'"{anchor}" is not a folder.'
            )
        if not folder.volume.same(facts.volume):
            return _ineligible(
                source,
                target,
                "different_volume",
                f'"{target.parent}" is on another drive or share than "{name}".',
            )
        # Windows paths compare without case: compare the spellings.
        if str(source.parent) != str(target.parent) and files.simple_fold(
            str(source.parent)
        ) == files.simple_fold(str(target.parent)):
            folder_source = files.id_source(facts.file_id)
            old = files.path_facts(source.parent, source=folder_source)
            new = files.path_facts(target.parent, source=folder_source)
            if old is not None and new is not None and old.same_object(new):
                return _ineligible(
                    source,
                    target,
                    "folder_case_change",
                    f'Only the case of the folder of "{name}" changes. That is a folder rename.',
                )
        spelling = files.entry_spelling(target)
        if spelling is not None and not (_case_only(source, target) and spelling == name):
            return _ineligible(
                source, target, "destination_occupied", f'"{target}" is already taken.'
            )
    except OSError as error:
        if _unavailable(error):
            return _ineligible(
                source, target, "in_use", f'"{name}" or its drive cannot be read now.'
            )
        raise
    return None


def _identity(facts: ObjectFacts, sha256_hex: str) -> FileIdentity:
    return FileIdentity(
        volume_serial=facts.volume.serial,
        volume_name=facts.volume.name,
        file_system=facts.volume.file_system,
        file_id=facts.file_id,
        size_bytes=facts.size,
        modified_ns=facts.modified_ns,
        changed_ns=facts.changed_ns,
        sha256_hex=sha256_hex,
    )


def _read_bound(
    fd: int, path: Path, *, read: bool = True, source: str = ""
) -> tuple[ObjectFacts, str]:
    """Check an open file against its name, before and after hashing it (``read``). ``source``:
    the ID source of a recorded identity (empty while capturing)."""
    named = files.path_facts(path, source=source)
    opened = files.handle_facts(fd, path, source=source)
    if named is None or not opened.same_object(named) or files.entry_spelling(path) != path.name:
        raise exact_files.Changed(f'"{path.name}" changed while it was opened.')
    digest = ""
    if read:
        try:
            digest = files.descriptor_digest(fd, path, source=source)[1]
        except files.ContentChanged as changed:
            raise exact_files.Changed(str(changed)) from changed
    after = files.handle_facts(fd, path, source=source)
    named = files.path_facts(path, source=source)
    if after.stamp != opened.stamp or named is None or not after.same_object(named):
        raise exact_files.Changed(f'"{path.name}" changed while it was read.')
    return after, digest


def capture_member(
    kind: MemberKind, source: Path, target: Path, *, ordinal: int
) -> MoveMember | Ineligible:
    """Identity, eligibility and SHA-256 through one handle (a full read of the file).

    The whole-library run uses :func:`capture_member_quick`: the move reads each file once.
    """

    return _capture(kind, source, target, ordinal=ordinal, read=True)


def capture_member_quick(
    kind: MemberKind, source: Path, target: Path, *, ordinal: int
) -> MoveMember | Ineligible:
    """Identity and eligibility without reading the bytes: volume or share, file ID, size,
    modification and change times, one link. ``sha256_hex`` is empty. The move reads the file
    once through its protected handle and journals that SHA-256 for Undo."""

    return _capture(kind, source, target, ordinal=ordinal, read=False)


def _capture(
    kind: MemberKind, source: Path, target: Path, *, ordinal: int, read: bool
) -> MoveMember | Ineligible:
    if kind not in MEMBER_KINDS:
        raise ValueError(f"Unknown member kind: {kind}")
    refused = check_eligibility(source, target)
    if refused is not None:
        return replace(refused, ordinal=ordinal)
    try:
        from beatneat.application import filesystem_safety as safety

        fd = safety.open_for_change(source, delete=False, share_delete=True)
        try:
            facts, digest = _read_bound(fd, source, read=read)
        finally:
            os.close(fd)
    except exact_files.Changed as changed:
        return _ineligible(source, target, "changed", str(changed), ordinal)
    except FileNotFoundError:
        return _ineligible(source, target, "source_missing", f'"{source.name}" is gone.', ordinal)
    except OSError as error:
        if _unavailable(error):
            return _ineligible(
                source, target, "in_use", f'"{source.name}" cannot be read now.', ordinal
            )
        raise
    if facts.links != 1:
        return _ineligible(source, target, "hard_link", f'"{source.name}" has hard links.', ordinal)
    return MoveMember(ordinal, kind, source, target, _identity(facts, digest))


def album_plan(
    album_key: str,
    library_root: Path,
    members: Sequence[MoveMember],
    *,
    run_id: str | None = None,
) -> AlbumMovePlan | tuple[Ineligible, ...]:
    """One album's plan, or every rule it breaks (duplicates, swaps, volumes, spelling)."""

    plan = AlbumMovePlan(album_key, library_root, tuple(members), run_id)
    _validate(plan)
    problems: list[Ineligible] = _plan_name_problems(plan)
    sources: dict[str, MoveMember] = {}
    targets: dict[str, MoveMember] = {}
    for member in plan.members:
        source_key = files.simple_fold(str(member.source))
        target_key = files.simple_fold(str(member.target))
        if source_key in sources:
            problems.append(_member_problem(member, "duplicate_source", "is in the album twice"))
        if target_key in targets:
            problems.append(_member_problem(member, "duplicate_target", "shares its new name"))
        sources.setdefault(source_key, member)
        targets.setdefault(target_key, member)
    for key, member in targets.items():
        owner = sources.get(key)
        if owner is not None and owner is not member:
            problems.append(
                _member_problem(member, "target_is_member_source", "takes another file's name")
            )
    first = plan.members[0].identity
    for member in plan.members[1:]:
        identity = member.identity
        if (identity.volume_serial, identity.volume_name.casefold()) != (
            first.volume_serial,
            first.volume_name.casefold(),
        ):
            problems.append(_member_problem(member, "different_volume", "is on another drive"))
    try:
        problems.extend(_spelling_problems(plan))
    except OSError as error:
        if not _unavailable(error):
            raise
        problems.append(
            _ineligible(library_root, library_root, "in_use", "The drive cannot be read now.")
        )
    return tuple(problems) if problems else plan


def _member_problem(member: MoveMember, reason: IneligibleReason, what: str) -> Ineligible:
    return _ineligible(
        member.source, member.target, reason, f'"{member.source.name}" {what}.', member.ordinal
    )


def _plan_name_problems(plan: AlbumMovePlan) -> list[Ineligible]:
    """:func:`target_name_problems` over every old and new name of the plan, by member."""
    paths = [path for member in plan.members for path in (member.source, member.target)]
    found = target_name_problems(paths, library_root=plan.library_root)
    by_path = {str(problem.target): problem for problem in found}
    problems: list[Ineligible] = []
    for member in plan.members:
        for path in (member.source, member.target):
            problem = by_path.get(str(path))
            if problem is not None:
                problems.append(
                    replace(
                        problem, source=member.source, target=member.target, ordinal=member.ordinal
                    )
                )
                break
    return problems


def _spelling_problems(plan: AlbumMovePlan) -> list[Ineligible]:
    """Existing folders below the library root must be spelled as the plan spells them."""
    checked: dict[str, bool] = {}
    problems: list[Ineligible] = []
    for member in plan.members:
        for folder in reversed(member.target.parents):
            if not _below(plan.library_root, folder):
                continue
            if str(folder) not in checked:
                spelling = files.entry_spelling(folder)
                checked[str(folder)] = spelling is None or spelling == folder.name
            if not checked[str(folder)]:
                problems.append(
                    _member_problem(
                        member, "folder_spelling_differs", f'goes to "{folder}", spelled otherwise'
                    )
                )
                break
    return problems


def _validate(plan: AlbumMovePlan) -> None:
    """Shape rules a run can never be asked to repair: they are programming errors."""
    if not 1 <= len(plan.album_key) <= 512:
        raise ValueError("An album key has 1 to 512 characters.")
    if plan.run_id is not None and _OPERATION_ID.fullmatch(plan.run_id) is None:
        raise ValueError("A run ID is 32 lowercase hexadecimal characters.")
    if not 1 <= len(plan.members) <= MAX_MEMBERS:
        raise ValueError(f"An album moves 1 to {MAX_MEMBERS} files.")
    for index, member in enumerate(plan.members):
        if member.ordinal != index or member.kind not in MEMBER_KINDS:
            raise ValueError("Members are numbered 0, 1, 2 ... in plan order.")
        if not member.source.is_absolute() or not member.target.is_absolute():
            raise ValueError("A move needs absolute paths.")
        if re.fullmatch(r"([0-9a-f]{64})?", member.identity.sha256_hex) is None:
            raise ValueError("A member's SHA-256 is empty or 64 lowercase hex characters.")


def _require_operation_id(operation_id: str) -> None:
    if _OPERATION_ID.fullmatch(operation_id) is None:
        raise ValueError("An operation ID is 32 lowercase hexadecimal characters.")


def _plan_from(document: object) -> AlbumMovePlan:
    """Rebuild the approved plan from its stored document. Raises ValueError when it is damaged."""
    if not isinstance(document, dict) or document.get("version") != PLAN_VERSION:
        raise ValueError("The stored plan has an unknown form.")
    members: list[MoveMember] = []
    for item in cast(list[dict[str, object]], document["members"]):
        identity = cast(dict[str, object], item["identity"])
        members.append(
            MoveMember(
                ordinal=int(cast(int, item["ordinal"])),
                kind=cast(MemberKind, item["kind"]),
                source=Path(str(item["source"])),
                target=Path(str(item["target"])),
                identity=FileIdentity(
                    volume_serial=str(identity["volume_serial"]),
                    volume_name=str(identity["volume_name"]),
                    file_system=str(identity["file_system"]),
                    file_id=str(identity["file_id"]),
                    size_bytes=int(cast(int, identity["size_bytes"])),
                    modified_ns=int(cast(int, identity["modified_ns"])),
                    changed_ns=int(cast(int, identity["changed_ns"])),
                    sha256_hex=str(identity["sha256_hex"]),
                ),
            )
        )
    run_id = document["run_id"]
    plan = AlbumMovePlan(
        album_key=str(document["album_key"]),
        library_root=Path(str(document["library_root"])),
        members=tuple(members),
        run_id=None if run_id is None else str(run_id),
    )
    _validate(plan)
    if plan.document() != document:
        raise ValueError("The stored plan does not read back the same.")
    if _plan_name_problems(plan):
        raise ValueError("The stored plan names a path the drive would not keep as written.")
    return plan


@dataclass(frozen=True, slots=True)
class _Journaled:
    stored: StoredMove
    plan: AlbumMovePlan
    layout: _Layout
    # The SHA-256 of each member, read through its protected handle before the intent.
    hashes: dict[int, str]
    # The change time each member had right after its verified move (a rename moves it).
    moved_changed: dict[int, int]
    # The change time each member had when the move held it, at its old name.
    held_changed: dict[int, int]
    # The folders this operation made (journaled with its first step after making them), and
    # whether that step was journaled at all (else a crash came between the two).
    created: tuple[Path, ...] = ()
    created_known: bool = False


def _decode(stored: StoredMove) -> _Journaled:
    try:
        plan = _plan_from(stored.document["plan"])
        if plan.digest != stored.plan_digest or len(plan.members) != stored.member_count:
            raise ValueError("The stored plan does not match its digest.")
        raw = cast(dict[str, str], stored.document.get("intermediates", {}))
        intermediates = {int(key): Path(value) for key, value in raw.items()}
        folders = tuple(Path(value) for value in cast(list[str], stored.document["folders"]))
        recorded = cast(dict[str, str], stored.document["hashes"])
        hashes = {int(key): str(value) for key, value in recorded.items()}
        if sorted(hashes) != list(range(len(plan.members))) or any(
            re.fullmatch(r"[0-9a-f]{64}", value) is None for value in hashes.values()
        ):
            raise ValueError("The recorded hashes do not cover the album.")
        held = cast(dict[str, int], stored.document.get("changed", {}))
        held_changed = {int(key): int(value) for key, value in held.items()}
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError("The journal of this album is damaged.") from error
    moved_changed = {
        event.member_ordinal: int(cast(int, event.details["changed_ns"]))
        for event in stored.events
        if event.phase == "MEMBER_MOVED"
        and event.member_ordinal is not None
        and isinstance(event.details.get("changed_ns"), int)
    }
    planned = {str(folder) for folder in folders}
    created = tuple(
        Path(value)
        for event in stored.events
        for value in cast(list[object], event.details.get("created") or [])
        if isinstance(value, str) and value in planned
    )
    created_known = any(
        "created" in event.details for event in stored.events if event.phase != "INTENT"
    )
    return _Journaled(
        stored,
        plan,
        _Layout(intermediates, folders),
        hashes,
        moved_changed,
        held_changed,
        created,
        created_known,
    )


def _born_since(folders: Sequence[Path], since_ns: int) -> tuple[Path, ...]:
    """Planned folders that exist and were made after ``since_ns`` (the intent): the ones the
    move made when a crash came before it could journal them. Without a birth time (Linux) none."""
    found: list[Path] = []
    for folder in folders:
        try:
            info = os.stat(folder, follow_symlinks=False)
        except OSError:
            continue
        born = getattr(info, "st_birthtime_ns", None)
        if stat.S_ISDIR(info.st_mode) and isinstance(born, int) and born >= since_ns:
            found.append(folder)
    return tuple(found)


# -- projection ------------------------------------------------------------------------------------


def project_inventory(
    session: Session, moves: Sequence[tuple[MoveMember, Path, Path]]
) -> dict[str, int]:
    """Point each moved song's inventory record at its new name, as Rename does today.

    ``InventoryRepository.relocate_filename_only``: path, normalized path, filename, size and
    time; an approved song that was not applied goes back to Review. An unknown song or another
    available record at the new name raises, and the album goes back.
    """

    from beatneat.db.repositories import InventoryRepository

    inventory = InventoryRepository(session)
    ids: dict[str, int] = {}
    for member, old, new in moves:
        if member.kind == "song":
            record = inventory.relocate_filename_only(
                source_path=old,
                target_path=new,
                size_bytes=member.identity.size_bytes,
                modified_time_ns=member.identity.modified_ns,
            )
            ids[str(member.ordinal)] = record.id
    return ids


def _same_record(session: Session, stored: StoredMove, member: MoveMember) -> bool:
    """A later Rename can restore a song in a new file. A duplicate is a different song."""
    from beatneat.db.repositories import InventoryRepository

    ids = stored.last.details.get("inventory_ids")
    if member.kind != "song" or not isinstance(ids, dict):
        return False
    expected = ids.get(str(member.ordinal))
    if type(expected) is not int or expected <= 0:
        return False
    record = InventoryRepository(session).get_by_path(member.target)
    return record is not None and record.id == expected


# -- execution -------------------------------------------------------------------------------------


def _waits(error: BaseException) -> bool:
    """Wait, never judge: a drive away, a file in use, a question the drive did not answer now,
    the library busy with another write (SQLite busy or locked) or the writing role taken. Any
    other database error does not clear by waiting: the album goes back or to a person."""
    return _unavailable(error) or isinstance(error, WriterLeaseUnavailableError)


def _problem_of(error: BaseException) -> MemberProblem:
    if isinstance(error, _Stop):
        member = error.member
        return MemberProblem(
            None if member is None else member.ordinal,
            None if member is None else member.source,
            error.code,
            str(error),
        )
    path = getattr(error, "filename", None)
    code = "waiting" if _waits(error) else "failed"
    return MemberProblem(None, None if path is None else Path(str(path)), code, str(error))


def _identity_differs(
    facts: ObjectFacts, identity: FileIdentity, digest: str = "", expected: str = ""
) -> str | None:
    """What differs between a file and the identity the plan holds, or None. ``digest`` is
    compared with ``expected`` (or the plan's own SHA-256) when both are known."""
    if not facts.regular or facts.delete_pending:
        return "is no longer a plain file"
    # The preview can predate a remount at the same path, even with the same inode
    # and device numbers. Recheck the Linux filesystem on the held file.
    if (
        not _same_volume(facts, identity)
        or facts.file_id != identity.file_id
        or (
            files.id_source(identity.file_id) == "inode"
            and (facts.volume.remote or facts.volume.file_system != identity.file_system)
        )
    ):
        return "was replaced by another file"
    if facts.links != 1:
        return "got a second name (a hard link)"
    if facts.size != identity.size_bytes or facts.modified_ns != identity.modified_ns:
        return "was changed"
    expected = expected or identity.sha256_hex
    if digest and expected and digest != expected:
        return "has other bytes"
    return None


def _intermediate(member: MoveMember, operation_id: str) -> Path:
    folder = member.source.parent
    return folder / bounded_operation_name(
        stem=member.target.stem,
        token=operation_id,
        marker=f"{_MARKER}-{member.ordinal}",
        parent=folder,
    )


def _made_folders(
    journaled: _Journaled, created: tuple[Path, ...] | None
) -> tuple[tuple[Path, ...], dict[str, object]]:
    """The folders this operation made, and what the next journal step must record about them.

    Journaled: those. Otherwise the executing process knows (``created``). Otherwise (a crash came
    between making them and journaling them) the planned folders made after the intent."""
    if journaled.created_known:
        return (*journaled.created, *(created or ())), {}
    if created is None:
        created = _born_since(journaled.layout.folders, journaled.stored.events[0].occurred_at)
    return created, {"created": [str(folder) for folder in created]}


def _expected_final(held: _Held, destination: Path) -> str | None:
    """The full final path a file renamed to ``destination`` must report, or None when the
    destination is not inside the library root (never moved there)."""
    if not held.root_final or not _below(held.root, destination):
        return None
    separator = "\\" if os.name == "nt" else "/"
    folders = destination.parts[len(held.root.parts) :]
    return held.root_final.rstrip("\\/") + separator + separator.join(folders)


class MoveWithoutCopy:
    """Execute, recover and undo album moves without copies."""

    def __init__(
        self, session_factory: SessionFactory, *, projection: Projection | None = project_inventory
    ) -> None:
        self._session_factory = session_factory
        self._projection = projection
        self._journal = MoveJournal(session_factory)

    # -- protection -------------------------------------------------------------------------------

    @contextmanager
    def protect(self, plan: AlbumMovePlan) -> Iterator[ProtectedAlbum]:
        """Hold every source, compare it with the plan, then read it once through that handle.

        A file whose identity (volume or share, file ID, size, modification time, one link)
        differs from the plan is not read; a plan with a SHA-256 must also match the bytes. The
        change time never refuses a file: attribute changes move it without touching the bytes,
        and the hash read here binds what moves. Raises :class:`MoveRefused` naming every file
        that changed.
        """

        _validate(plan)
        album = ProtectedAlbum(plan, continuous=os.name == "nt")
        try:
            root_final = files.final_folder(plan.library_root)
        except OSError as error:
            if not _unavailable(error) and not isinstance(error, FileNotFoundError):
                raise
            problem = MemberProblem(None, plan.library_root, "drive_away", str(error))
            raise MoveRefused((problem,), "The library folder cannot be reached now.") from error
        try:
            problems: list[MemberProblem] = []
            for member in plan.members:
                try:
                    # After the first refusal the others are checked but not read.
                    held = self._hold(
                        member,
                        member.source,
                        read=not problems,
                        root=plan.library_root,
                        root_final=root_final,
                    )
                except _Stop as stop:
                    problems.append(_problem_of(stop))
                    continue
                album.held.append(held)
            if problems:
                names = ", ".join(f'"{problem.path.name}"' for problem in problems if problem.path)
                raise MoveRefused(
                    tuple(problems), f"These files changed since the preview: {names}."
                )
            yield album
        finally:
            album.close()

    def _hold(
        self,
        member: MoveMember,
        path: Path,
        *,
        read: bool,
        expected: str = "",
        root: Path,
        root_final: str,
    ) -> _Held:
        """Open ``path`` so nobody else can change it and compare it with the member: first the
        identity (asked from the ID source the plan recorded), then (``read``) the bytes,
        against ``expected`` or the plan's SHA-256."""
        from beatneat.application import filesystem_safety as safety

        name = path.name
        if not _link_free(path):
            raise _Stop("link_in_path", f'A link is on the way to "{name}".', member)
        try:
            fd = safety.open_for_change(path, delete=True, share_delete=False)
        except FileNotFoundError:
            raise _Stop("source_missing", f'"{name}" is not there.', member) from None
        except OSError as error:
            if availability.unavailable(error):
                code = "in_use" if isinstance(error, PermissionError) else "drive_away"
                raise _Stop(code, f'"{name}" is in use or its drive is away.', member) from error
            raise
        try:
            source = files.id_source(member.identity.file_id)
            try:
                facts, _ = _read_bound(fd, path, read=False, source=source)
                differs = _identity_differs(facts, member.identity)
                digest = ""
                if differs is None and read:
                    after, digest = files.descriptor_digest(fd, path, source=source)
                    if after.stamp != facts.stamp or not after.same_object(facts):
                        raise exact_files.Changed(f'"{name}" changed while it was read.')
                    differs = _identity_differs(facts, member.identity, digest, expected)
            except files.ContentChanged as changed:
                raise _Stop("changed", str(changed), member) from changed
            except exact_files.Changed as changed:
                raise _Stop("changed", str(changed), member) from changed
            if differs is not None:
                code = "hard_link" if "hard link" in differs else "changed"
                raise _Stop(code, f'"{name}" {differs}.', member)
            return _Held(member, fd, facts, path, digest, root, root_final)
        except BaseException:
            os.close(fd)
            raise

    def _still_protected(self, album: ProtectedAlbum, plan: AlbumMovePlan) -> None:
        """A protection the caller has held since its read still holds this plan's files. Its
        recorded SHA-256 stands: the move reads each file once."""
        if album.closed or album.plan.digest != plan.digest or len(album.held) != len(plan.members):
            raise MoveRefused((), "The protected files belong to another plan.")
        problems: list[MemberProblem] = []
        for held in album.held:
            member = held.member
            source = files.id_source(member.identity.file_id)
            now = files.handle_facts(held.fd, held.at, source=source)
            named = files.path_facts(member.source, source=source)
            if (
                str(held.at) != str(member.source)
                or now.stamp != held.facts.stamp
                or named is None
                or not named.same_object(now)
                or files.entry_spelling(member.source) != member.source.name
            ):
                problems.append(
                    MemberProblem(member.ordinal, member.source, "changed", "It changed.")
                )
        if problems:
            raise MoveRefused(tuple(problems), "Files changed since they were protected.")

    # -- the move ---------------------------------------------------------------------------------

    def execute(
        self,
        plan: AlbumMovePlan,
        *,
        operation_id: str,
        on_intent: IntentHook | None = None,
        protected: ProtectedAlbum | None = None,
    ) -> AlbumMoveResult:
        """Move one album. ``operation_id``: 32 lowercase hex, unused."""

        return self._execute(
            plan,
            operation_id=operation_id,
            kind="move",
            parent=None,
            on_intent=on_intent,
            protected=protected,
        )

    def _execute(
        self,
        plan: AlbumMovePlan,
        *,
        operation_id: str,
        kind: move_journal.MoveKind,
        parent: str | None,
        on_intent: IntentHook | None,
        protected: ProtectedAlbum | None,
    ) -> AlbumMoveResult:
        _require_operation_id(operation_id)
        _validate(plan)
        try:
            known = self._journal.load(operation_id) is not None
        except (SQLAlchemyError, WriterLeaseUnavailableError) as error:
            problem = MemberProblem(None, None, "journal_unavailable", str(error))
            return AlbumMoveResult(
                operation_id, "refused", (problem,), "The library cannot record the move now."
            )
        if known:
            raise ValueError("This operation ID is already in the journal.")
        with availability.running(operation_id), ExitStack() as stack:
            if protected is not None:
                stack.callback(protected.close)
            try:
                if protected is None:
                    protected = stack.enter_context(self.protect(plan))
                else:
                    self._still_protected(protected, plan)
                layout = self._layout(plan, operation_id)
                hashes = {held.member.ordinal: held.digest for held in protected.held}
                when_held = {held.member.ordinal: held.facts.changed_ns for held in protected.held}
                self._record_intent(
                    plan, operation_id, kind, parent, layout, hashes, when_held, on_intent
                )
            except MoveRefused as refused:
                return AlbumMoveResult(operation_id, "refused", refused.problems, str(refused))
            except _NavidromeBusy as busy:
                problem = MemberProblem(None, None, "in_use", str(busy))
                return AlbumMoveResult(operation_id, "refused", (problem,), str(busy))
            except OSError as error:
                problem = _problem_of(error)
                if not _unavailable(error):
                    return AlbumMoveResult(operation_id, "refused", (problem,), str(error))
                return AlbumMoveResult(
                    operation_id, "refused", (problem,), "A drive or file cannot be used now."
                )
            except (SQLAlchemyError, WriterLeaseUnavailableError) as error:
                # The intent was not recorded, so nothing may move.
                problem = MemberProblem(None, None, "journal_unavailable", str(error))
                return AlbumMoveResult(
                    operation_id, "refused", (problem,), "The library cannot record the move now."
                )
            created: list[Path] = []
            unjournaled: list[Path] = created
            try:
                self._create_folders(layout.folders, created)
                for held in protected.held:
                    changed = self._forward(held, layout)
                    details: dict[str, object] = {"changed_ns": changed}
                    if unjournaled:
                        # The folders this move made, journaled with its first step.
                        details["created"] = [str(folder) for folder in unjournaled]
                    self._journal.append(
                        operation_id, "MEMBER_MOVED", ordinal=held.member.ordinal, details=details
                    )
                    unjournaled = []
                for held in protected.held:
                    self._require_at(held, held.member.target)
                self._commit(operation_id, plan, by="move")
            except Exception as error:
                stack.close()
                if _waits(error):
                    return AlbumMoveResult(
                        operation_id,
                        "waiting",
                        (_problem_of(error),),
                        "The album waits: a drive, a file or the library is not available.",
                    )
                return self._settle_safely(
                    operation_id, force_back=True, cause=error, created=tuple(unjournaled)
                )
        return AlbumMoveResult(
            operation_id,
            "committed",
            message="The album has its new names.",
            moved=tuple((member.source, member.target) for member in plan.members),
        )

    def _record_intent(
        self,
        plan: AlbumMovePlan,
        operation_id: str,
        kind: move_journal.MoveKind,
        parent: str | None,
        layout: _Layout,
        hashes: dict[int, str],
        changed: dict[int, int],
        on_intent: IntentHook | None,
    ) -> None:
        if sorted(hashes) != list(range(len(plan.members))) or not all(hashes.values()):
            raise ValueError("Every member is read before the intent.")
        document = {
            "plan": plan.document(),
            "kind": kind,
            "intermediates": {str(key): str(value) for key, value in layout.intermediates.items()},
            "folders": [str(folder) for folder in layout.folders],
            "hashes": {str(key): value for key, value in hashes.items()},
            # Change times when held: lets recovery skip a read of a file still at its old name.
            "changed": {str(key): value for key, value in changed.items()},
        }
        targets = [member.target for member in plan.members]
        with (
            navidrome_moves.move_intent(self._session_factory, targets, error=_NavidromeBusy),
            self._session_factory.begin() as session,
        ):
            move_journal.record_intent(
                session,
                operation_id=operation_id,
                kind=kind,
                parent_operation_id=parent,
                run_id=plan.run_id,
                album_key=plan.album_key,
                plan_digest=plan.digest,
                document=document,
                member_count=len(plan.members),
            )
            if on_intent is not None:
                on_intent(session, operation_id)

    def _layout(self, plan: AlbumMovePlan, operation_id: str) -> _Layout:
        """Every destination is free, every folder on the way is ours to use, one volume."""
        problems: list[MemberProblem] = []
        intermediates: dict[int, Path] = {}
        folders: list[Path] = []

        def refuse(member: MoveMember, code: str, message: str) -> None:
            problems.append(MemberProblem(member.ordinal, member.target, code, message))

        for unsafe in _plan_name_problems(plan):
            problems.append(
                MemberProblem(unsafe.ordinal, unsafe.target, unsafe.reason, unsafe.message)
            )
        if problems:
            raise MoveRefused(tuple(problems), "A new name cannot be used as written.")
        for member in plan.members:
            target = member.target
            if not _link_free(target):
                refuse(member, "link_in_path", f'A link is on the way to "{target}".')
                continue
            spelling = files.entry_spelling(target)
            if spelling is not None:
                if _case_only(member.source, target) and spelling == member.source.name:
                    step = _intermediate(member, operation_id)
                    if files.entry_spelling(step) is not None:
                        refuse(member, "destination_occupied", f'"{step}" is already taken.')
                    intermediates[member.ordinal] = step
                else:
                    refuse(member, "destination_occupied", f'"{target}" is already taken.')
                    continue
            anchor, facts, missing = _nearest_folder(
                target.parent, source=files.id_source(member.identity.file_id)
            )
            if facts is None or not facts.directory:
                refuse(member, "destination_occupied", f'"{anchor}" is not a folder.')
            elif not _same_volume(facts, member.identity):
                refuse(member, "different_volume", f'"{anchor}" is on another drive or share.')
            folders.extend(folder for folder in missing if folder not in folders)
        for problem in _spelling_problems(plan):
            problems.append(MemberProblem(problem.ordinal, problem.target, problem.reason, ""))
        if problems:
            raise MoveRefused(tuple(problems), "A new name or folder is not free.")
        folders.sort(key=lambda folder: len(folder.parts))
        return _Layout(intermediates, tuple(folders))

    @staticmethod
    def _create_folders(folders: Sequence[Path], created: list[Path]) -> None:
        """Make the missing folders, top down. ``created``: the ones this call really made (one
        another program made meanwhile is used, never claimed)."""
        for folder in folders:
            try:
                os.mkdir(folder)
            except FileExistsError:
                facts = files.path_facts(folder)
                if facts is None or not facts.directory:
                    raise _Stop("destination_occupied", f'"{folder}" is not a folder.') from None
            else:
                created.append(folder)
            if not _link_free(folder):
                raise _Stop("link_in_path", f'A link is on the way to "{folder}".')

    @staticmethod
    def _remove_folders(folders: Sequence[Path]) -> None:
        """Remove folders the core made, deepest first, only while they are empty."""
        for folder in sorted(set(folders), key=lambda path: len(path.parts), reverse=True):
            with suppress(OSError):
                os.rmdir(folder)

    def _tidy_after_undo(self, operation_id: str) -> None:
        """After an Undo commits: the folders above the album's new names that a move of the core
        made (this one or another) go once they are empty. Folders it did not make stay."""
        try:
            stored = self._journal.load(operation_id)
            if stored is None:
                return
            plan = _decode(stored).plan
            candidates: dict[str, Path] = {}
            for member in plan.members:
                for folder in member.target.parents:
                    if not _below(plan.library_root, folder):
                        break
                    candidates.setdefault(_fold(str(folder)), folder)
            made = {_fold(path) for path in self._journal.created_folders()}
            self._remove_folders([folder for key, folder in candidates.items() if key in made])
        except (OSError, ValueError, SQLAlchemyError):
            return  # Tidying is a courtesy: an empty folder left behind harms nothing.

    def _forward(self, held: _Held, layout: _Layout) -> int:
        """No read after the move: a rename by handle on one volume or share cannot change the
        bytes, and a copy would carry another file ID. Returns the file's change time at its new
        name (a rename moves it), which the journal keeps."""
        member = held.member
        step = layout.intermediates.get(member.ordinal)
        if step is not None:
            self._rename(held, step)
        return self._rename(held, member.target).changed_ns

    @changes_files
    def _rename(self, held: _Held, destination: Path) -> ObjectFacts:
        """Give the held file a free name, without replacing anything, and prove it. Returns
        what a fresh open by the new name shows."""
        member, origin = held.member, held.at
        if not _link_free(destination):
            raise _Stop("link_in_path", f'A link is on the way to "{destination}".', member)
        if files.entry_spelling(destination) is not None:
            raise _Stop("destination_occupied", f'"{destination}" is already taken.', member)
        if os.name == "nt":
            if destination.name.startswith(".") and held.visibility is None:
                held.visibility = safety.own_visibility(origin, os.fstat(held.fd))
            exact_files._rename_handle(held.fd, destination)
            if origin.name.startswith("."):
                safety.finish_file(destination, os.fstat(held.fd), held.visibility or 0)
        else:
            try:
                no_replace.move_posix(origin, destination, sys.platform)
            except OSError as error:
                if error.errno in no_replace.NO_EXCLUSIVE_MOVE:
                    raise _Stop(
                        "unsupported_file_system",
                        f'This drive cannot move "{origin.name}" without risk.',
                        member,
                    ) from error
                raise
        held.at = destination
        # A fresh open by the new name: the same volume or share, the same nonzero file ID, size
        # and time, one link; the exact spelling; the old name free; and the open file's full
        # final path is the library root's plus the planned folders and name (no link swapped in).
        source = files.id_source(member.identity.file_id)
        now = files.handle_facts(held.fd, destination, source=source)
        named = files.path_facts(destination, source=source)
        expected = _expected_final(held, destination)
        if (
            expected is None
            or files.final_path(held.fd) != expected
            or not now.same_object(held.facts)
            or (now.size, now.modified_ns, now.links)
            != (held.facts.size, held.facts.modified_ns, 1)
            or named is None
            or not named.same_object(held.facts)
            or not named.volume.same(held.facts.volume)
            or (named.size, named.modified_ns, named.links)
            != (held.facts.size, held.facts.modified_ns, 1)
            or files.entry_spelling(destination) != destination.name
            or files.entry_spelling(origin) is not None
        ):
            raise _Stop(
                "mismatch", f'The move of "{origin.name}" could not be proved. Check it.', member
            )
        return named

    @staticmethod
    def _require_at(held: _Held, path: Path) -> None:
        named = files.path_facts(path, source=files.id_source(held.member.identity.file_id))
        if (
            named is None
            or not named.same_object(held.facts)
            or files.entry_spelling(path) != (path.name)
        ):
            raise _Stop("mismatch", f'"{path.name}" is not where it was put.', held.member)

    def _commit(
        self,
        operation_id: str,
        plan: AlbumMovePlan,
        *,
        by: str,
        details: dict[str, object] | None = None,
    ) -> None:
        moves = [(member, member.source, member.target) for member in plan.members]
        with self._session_factory.begin() as session:
            event = {"by": by, **(details or {})}
            if self._projection is not None:
                # Bind the IDs returned by the actual relocations, including during recovery.
                # A failed append rolls the projection back in the same transaction.
                ids = self._projection(session, moves)
                if ids:
                    event["inventory_ids"] = ids
            move_journal.append_in(session, operation_id, "COMMITTED", details=event)

    # -- recovery ---------------------------------------------------------------------------------

    def recover_pending(self) -> MoveRecoverySummary:
        """Settle every unfinished album not running in this process (start, before Continue)."""

        results: list[AlbumMoveResult] = []
        with availability.settling, availability.recovery_run():
            for operation_id in self._journal.unfinished():
                if availability.is_running(operation_id):
                    continue
                # One album's trouble is its own result; the others are settled all the same.
                results.append(self._settle_safely(operation_id, force_back=False, cause=None))

        def outcome(name: Outcome) -> tuple[str, ...]:
            return tuple(result.operation_id for result in results if result.outcome == name)

        return MoveRecoverySummary(
            examined=len(results),
            committed=outcome("committed"),
            rolled_back=outcome("rolled_back"),
            waiting=outcome("waiting"),
            attention=outcome("recovery_required"),
            results=tuple(results),
        )

    def _settle_safely(
        self,
        operation_id: str,
        *,
        force_back: bool,
        cause: BaseException | None,
        created: tuple[Path, ...] | None = None,
    ) -> AlbumMoveResult:
        """:meth:`_settle`, always with a result: what waits waits; anything else that stops the
        settling sends the album to a person (or, if even that cannot be journaled, waits)."""
        try:
            return self._settle(operation_id, force_back=force_back, cause=cause, created=created)
        except Exception as error:
            if _waits(error):
                return self._waiting(operation_id, (_problem_of(error),), str(error))
            message = f"The album could not be settled: {error}"
            try:
                return self._attention(
                    operation_id, [{"code": "failed", "message": str(error)}], message
                )
            except Exception:
                return self._waiting(operation_id, (_problem_of(error),), message)

    def _settle(
        self,
        operation_id: str,
        *,
        force_back: bool,
        cause: BaseException | None,
        created: tuple[Path, ...] | None = None,
    ) -> AlbumMoveResult:
        """Find every member by its identity and bytes, then finish the album or put it back.
        ``created``: the folders this process made and has not journaled (None: another process
        or an earlier run did the move)."""
        stored = self._journal.load(operation_id)
        if stored is None:
            raise ValueError("No such album operation.")
        if not stored.open:
            return self._closed_result(stored)
        reason = "interrupted" if cause is None else str(cause) or type(cause).__name__
        problems = () if cause is None else (_problem_of(cause),)
        try:
            journaled = _decode(stored)
        except ValueError as damaged:
            return self._attention(stored.operation_id, [], str(damaged))
        plan, layout = journaled.plan, journaled.layout
        names = [
            path
            for member in plan.members
            for path in (member.source, member.target, layout.intermediates.get(member.ordinal))
            if path is not None
        ]
        with availability.recovery_run(), ExitStack() as stack:
            if not availability.accessible(names):
                return self._waiting(operation_id, problems, "A drive of this album is away.")
            try:
                root_final = files.final_folder(plan.library_root)
                located = [
                    self._locate(
                        member,
                        layout.intermediates.get(member.ordinal),
                        journaled.hashes[member.ordinal],
                        journaled.held_changed.get(member.ordinal, member.identity.changed_ns),
                        journaled.moved_changed.get(member.ordinal),
                        stack,
                        root=plan.library_root,
                        root_final=root_final,
                    )
                    for member in plan.members
                ]
            except Exception as error:
                if _waits(error) or isinstance(error, FileNotFoundError):
                    return self._waiting(operation_id, (_problem_of(error),), str(error))
                raise
            states = [state for state, _held in located]
            if "neither" in states and not availability.accessible(names, again=True):
                return self._waiting(operation_id, problems, "A drive of this album is away.")
            if any(state in {"both", "neither", "mismatch"} for state in states):
                report = [
                    {"ordinal": member.ordinal, "state": state, "path": str(member.source)}
                    for member, state in zip(plan.members, states, strict=True)
                ]
                return self._attention(operation_id, report, "The files do not prove their place.")
            try:
                return self._resolve(
                    journaled,
                    located,
                    force_back=force_back,
                    reason=reason,
                    problems=problems,
                    created=created,
                )
            except Exception as error:
                if _waits(error):
                    return self._waiting(operation_id, (_problem_of(error),), str(error))
                if isinstance(error, _Stop):
                    return self._attention(
                        operation_id, [{"code": error.code, "message": str(error)}], str(error)
                    )
                raise

    def _resolve(
        self,
        journaled: _Journaled,
        located: list[tuple[str, _Held | None]],
        *,
        force_back: bool,
        reason: str,
        problems: tuple[MemberProblem, ...],
        created: tuple[Path, ...] | None,
    ) -> AlbumMoveResult:
        stored, plan, layout = journaled.stored, journaled.plan, journaled.layout
        operation_id = stored.operation_id
        made, pending = _made_folders(journaled, created)

        def first(details: dict[str, object]) -> dict[str, object]:
            """The first step this settling journals also records the folders it knows of."""
            if not pending:
                return details
            merged = {**details, **pending}
            pending.clear()
            return merged

        moved = set(stored.ordinals("MEMBER_MOVED"))
        returned = set(stored.ordinals("MEMBER_RETURNED"))
        reversing = stored.reversing
        if not reversing:
            for member, (state, held) in zip(plan.members, located, strict=True):
                if state == "destination" and member.ordinal not in moved and held is not None:
                    self._journal.append(
                        operation_id,
                        "MEMBER_MOVED",
                        ordinal=member.ordinal,
                        details=first({"by": "recovery", "changed_ns": held.facts.changed_ns}),
                    )
                    moved.add(member.ordinal)
        states = [state for state, _held in located]
        forward = (
            not reversing
            and not force_back
            and all(state in {"destination", "intermediate"} for state in states)
        )
        if forward:
            try:
                for member, (state, held) in zip(plan.members, located, strict=True):
                    if state == "intermediate" and held is not None:
                        changed = self._rename(held, member.target).changed_ns
                        self._journal.append(
                            operation_id,
                            "MEMBER_MOVED",
                            ordinal=member.ordinal,
                            details=first({"by": "recovery", "changed_ns": changed}),
                        )
                        moved.add(member.ordinal)
                        located[member.ordinal] = ("destination", held)
                self._commit(operation_id, plan, by="recovery", details=first({}))
                if stored.kind == "undo" and stored.parent_operation_id is not None:
                    self._tidy_after_undo(stored.parent_operation_id)
                return AlbumMoveResult(
                    operation_id,
                    "committed",
                    message="The album was finished at the next start.",
                    moved=tuple((member.source, member.target) for member in plan.members),
                )
            except Exception as error:
                # An occupied new name sends the album back; anything unproved stops it.
                if _waits(error) or (
                    isinstance(error, _Stop) and error.code != "destination_occupied"
                ):
                    raise
                reason = f"The album could not be finished: {error}"
                problems = (*problems, _problem_of(error))
        if not reversing and not moved and all(state == "original" for state in states):
            self._journal.append(
                operation_id,
                "ROLLED_BACK",
                details=first({"reason": reason, "moved": 0}),
            )
            self._remove_folders(made)
            return AlbumMoveResult(
                operation_id, "rolled_back", problems, "Nothing had moved. The album stays."
            )
        if not reversing:
            self._journal.append(operation_id, "REVERSING", details=first({"reason": reason}))
        for member, (state, held) in reversed(list(zip(plan.members, located, strict=True))):
            ordinal = member.ordinal
            if state == "original":
                if ordinal in moved and ordinal not in returned:
                    self._journal.append(
                        operation_id, "MEMBER_RETURNED", ordinal=ordinal, details=first({})
                    )
                continue
            if held is None:
                raise _Stop("mismatch", f'"{member.source.name}" could not be held.', member)
            step = layout.intermediates.get(ordinal)
            if state == "destination" and step is not None:
                self._back(held, step)
            self._back(held, member.source)
            self._journal.append(
                operation_id, "MEMBER_RETURNED", ordinal=ordinal, details=first({})
            )
        self._journal.append(operation_id, "ROLLED_BACK", details=first({"reason": reason}))
        self._remove_folders(made)
        return AlbumMoveResult(
            operation_id, "rolled_back", problems, "The album went back to its old names."
        )

    def _back(self, held: _Held, destination: Path) -> None:
        """One step of a reversal. An occupied return path, or a folder that is gone, stops it
        for a person: nothing is ever put over another file, and no folder is made back."""
        occupied = _Stop(
            "occupied",
            f'Another file has "{destination}". The album stays where it is.',
            held.member,
        )
        if files.entry_spelling(destination) is not None:
            raise occupied
        try:
            self._rename(held, destination)
        except FileExistsError as error:  # Taken after the check, by another program.
            raise occupied from error
        except (FileNotFoundError, NotADirectoryError) as error:
            raise _Stop(
                "folder_missing",
                f'The folder of "{destination}" is gone. The album stays where it is.',
                held.member,
            ) from error

    def _locate(
        self,
        member: MoveMember,
        step: Path | None,
        recorded: str,
        held_changed: int,
        moved_changed: int | None,
        stack: ExitStack,
        *,
        root: Path,
        root_final: str,
    ) -> tuple[str, _Held | None]:
        """Where the member's very file is: ``original``, ``destination``, ``intermediate``, or
        ``both``, ``neither`` or ``mismatch``.

        The stored file ID (with its source), size, modification time and one link prove the
        file. The file is held so nobody else can change it. The change time only saves a read:
        where it equals the one the journal knows (when the move held the file at its old name;
        from the member's own step at the new one, as a rename moves it), the bytes are not read.
        Otherwise (none known, or another one, as after an attribute change) they are read once
        and compared with ``recorded``, the SHA-256 read before the intent; so is another file of
        the same size at one of the names. A change time alone never decides anything.
        """
        identity = member.identity
        source = files.id_source(identity.file_id)
        places = [("original", member.source), ("destination", member.target)]
        if step is not None:
            places.append(("intermediate", step))
        ours: list[tuple[str, Path]] = []
        copies = 0
        for label, name in places:
            spelling = files.entry_spelling(name)
            if spelling is None:
                continue
            others = [other for _label, other in places if str(other) != str(name)]
            if spelling != name.name and any(
                str(other.parent) == str(name.parent) and other.name == spelling for other in others
            ):
                continue  # One entry, seen under another of the member's own names.
            facts = files.path_facts(name, source=source)
            if facts is None:
                continue
            if facts.volume.serial == identity.volume_serial and facts.file_id == identity.file_id:
                if spelling != name.name:
                    return "mismatch", None
                ours.append((label, name))
            elif facts.regular and facts.size == identity.size_bytes:
                _facts, digest = files.fresh_content(name, source=source)
                copies += digest == recorded
        if copies or len(ours) > 1:
            return "both", None
        if not ours:
            return "neither", None
        label, name = ours[0]
        known = {"original": held_changed, "destination": moved_changed}.get(label)
        facts = files.path_facts(name, source=source)
        uncertain = facts is None or known is None or facts.changed_ns != known
        try:
            held = self._hold(
                member, name, read=uncertain, expected=recorded, root=root, root_final=root_final
            )
        except _Stop as stop:
            if stop.code in {"in_use", "drive_away"}:
                raise availability.RecoveryUnavailable(str(stop)) from stop
            return "mismatch", None
        stack.callback(os.close, held.fd)
        return label, held

    def _closed_result(self, stored: StoredMove) -> AlbumMoveResult:
        phase = stored.last.phase
        outcome: Outcome = (
            "committed"
            if phase == "COMMITTED"
            else "rolled_back"
            if phase == "ROLLED_BACK"
            else "kept"
            if phase == "KEPT"
            else "recovery_required"
        )
        return AlbumMoveResult(stored.operation_id, outcome, message=f"Already {phase.lower()}.")

    def _waiting(
        self, operation_id: str, problems: tuple[MemberProblem, ...], message: str
    ) -> AlbumMoveResult:
        return AlbumMoveResult(operation_id, "waiting", problems, message)

    def _attention(
        self, operation_id: str, report: list[dict[str, object]], message: str
    ) -> AlbumMoveResult:
        self._journal.append(
            operation_id, "RECOVERY_REQUIRED", details={"reason": message, "members": report}
        )
        problems = tuple(
            MemberProblem(
                cast(int | None, item.get("ordinal")),
                Path(str(item["path"])) if "path" in item else None,
                str(item.get("state", item.get("code", "attention"))),
                message,
            )
            for item in report
        )
        return AlbumMoveResult(operation_id, "recovery_required", problems, message)

    # -- Undo -------------------------------------------------------------------------------------

    def check_undo(self, operation_id: str) -> UndoCheck:
        """Whether a committed album can go back now: every file at its new name with the bytes
        read at the move (one read per file), and every old name free. Read only."""

        try:
            _journaled, problems, _current = self._undo_layout(operation_id, read_bytes=True)
        except _Stop as stop:
            return UndoCheck(operation_id, False, (_problem_of(stop),), str(stop))
        if problems:
            return UndoCheck(operation_id, False, tuple(problems), _undo_message(problems))
        return UndoCheck(operation_id, True, (), "The album can go back to its old names.")

    def undo(
        self, operation_id: str, *, undo_id: str, on_intent: IntentHook | None = None
    ) -> AlbumMoveResult:
        """Move one committed album back under the fresh operation ``undo_id``.

        Each file is held and read once; its SHA-256 must equal the one read at the move. A
        file changed since then leaves the whole album in place, and the result names it. A
        later Rename and its Undo can give a song another file number. Require the same Library
        record and the same bytes, and prove the file by its current number. Other members
        must still have their original numbers.
        """

        _require_operation_id(undo_id)
        try:
            journaled, problems, current = self._undo_layout(operation_id, read_bytes=False)
        except _Stop as stop:
            return AlbumMoveResult(undo_id, "refused", (_problem_of(stop),), str(stop))
        if problems:
            return AlbumMoveResult(undo_id, "refused", tuple(problems), _undo_message(problems))
        moved = journaled.plan
        members = [
            MoveMember(ordinal, member.kind, member.target, member.source, current[member.ordinal])
            for ordinal, member in enumerate(reversed(moved.members))
        ]
        plan = AlbumMovePlan(moved.album_key, moved.library_root, tuple(members))
        renewed = [
            member
            for member in moved.members
            if current[member.ordinal].file_id != member.identity.file_id
        ]

        def check_records(session: Session, key: str) -> None:
            if on_intent is not None:
                on_intent(session, key)
            # The file reads may take time. Check again under the intent's write lock.
            for member in renewed:
                if not _same_record(session, journaled.stored, member):
                    message = f'"{member.target.name}" was replaced by another file.'
                    problem = MemberProblem(member.ordinal, member.target, "replaced", message)
                    raise MoveRefused((problem,), message)

        result = self._execute(
            plan,
            operation_id=undo_id,
            kind="undo",
            parent=operation_id,
            on_intent=check_records if renewed else on_intent,
            protected=None,
        )
        if result.outcome == "refused":
            renamed = tuple(
                replace(problem, code="changed") if problem.code == "hard_link" else problem
                for problem in result.problems
            )
            return replace(result, problems=renamed, message=_undo_message(list(renamed)))
        if result.outcome == "committed":
            self._tidy_after_undo(operation_id)
            return replace(result, message="The album is back at its old names.")
        return result

    def _undo_layout(
        self, operation_id: str, *, read_bytes: bool
    ) -> tuple[_Journaled, list[MemberProblem], dict[int, FileIdentity]]:
        """What stops an Undo, and the identity each file has now (with the move's SHA-256).

        A file at its new name is the move's when it is the same file object with the same size
        and time, or a renewed song with the same inventory record, volume, size and bytes.
        Check the bytes here with ``read_bytes`` or during the Undo's one protected read."""
        stored = self._journal.load(operation_id)
        if stored is None or stored.kind != "move" or stored.last.phase != "COMMITTED":
            raise _Stop("not_committed", "Only a committed album move can be undone.")
        children = self._journal.children(operation_id)
        if any(phase == "COMMITTED" for _child, phase in children):
            raise _Stop("already_undone", "This album has already gone back.")
        if any(phase != "ROLLED_BACK" for _child, phase in children):
            raise _Stop("pending", "An Undo of this album is not finished.")
        journaled = _decode(stored)
        problems: list[MemberProblem] = []
        current: dict[int, FileIdentity] = {}
        for member in journaled.plan.members:
            name = member.target.name
            identity = member.identity
            recorded = journaled.hashes[member.ordinal]
            source = files.id_source(identity.file_id)
            try:
                facts = files.path_facts(member.target, source=source)
                if facts is None or files.entry_spelling(member.target) != name:
                    problems.append(
                        MemberProblem(
                            member.ordinal, member.target, "missing", _not_at_new_names([name])
                        )
                    )
                    continue
                same = _same_volume(facts, identity) and facts.file_id == identity.file_id
                if same:
                    differs = _identity_differs(facts, identity)
                else:
                    with self._session_factory() as session:
                        matches = _same_record(session, stored, member)
                    differs = (
                        _renewed_differs(facts, identity)
                        if matches
                        else "was replaced by another file"
                    )
                if (
                    differs is None
                    and read_bytes
                    and files.fresh_content(member.target, source=source)[1] != recorded
                ):
                    differs = "has other bytes"
                if differs is not None:
                    code = "replaced" if differs in _NOT_THE_SONG else "changed"
                    problems.append(
                        MemberProblem(
                            member.ordinal,
                            member.target,
                            code,
                            f'"{name}" {differs} since the move. Undo that change first.',
                        )
                    )
                else:
                    current[member.ordinal] = (
                        replace(identity, changed_ns=facts.changed_ns, sha256_hex=recorded)
                        if same
                        else _identity(facts, recorded)
                    )
                spelling = files.entry_spelling(member.source)
                if spelling is not None and not (
                    _case_only(member.target, member.source) and spelling == name
                ):
                    problems.append(
                        MemberProblem(
                            member.ordinal,
                            member.source,
                            "occupied",
                            f'Another file now has "{member.source}".',
                        )
                    )
            except OSError as error:
                if not _unavailable(error):
                    raise
                problems.append(
                    MemberProblem(member.ordinal, member.target, "in_use", f'"{name}" is in use.')
                )
        return journaled, problems, current

    # -- attention --------------------------------------------------------------------------------

    def keep(
        self,
        operation_id: str,
        *,
        note: str,
        guard: Callable[[Session], None] | None = None,
    ) -> AlbumMoveResult:
        """A person checked an album that needed attention and leaves its files as they are.

        Writes KEPT, with ``note`` as given, only after RECOVERY_REQUIRED. ``guard(session)`` runs
        in the same transaction right before; if it raises, nothing is written and the exception
        propagates. Nothing is moved or read. Outcomes: ``kept``; ``refused`` with one problem
        coded ``unknown``, ``not_attention``, ``already_kept`` or ``note_too_long`` (more than
        :data:`KEEP_NOTE_LIMIT` characters); ``waiting`` (``journal_unavailable``) while the
        library is busy or the writing role is taken.
        """

        _require_operation_id(operation_id)

        def refused(code: str, message: str) -> AlbumMoveResult:
            return AlbumMoveResult(
                operation_id, "refused", (MemberProblem(None, None, code, message),), message
            )

        if len(note) > KEEP_NOTE_LIMIT:
            return refused("note_too_long", f"A note has at most {KEEP_NOTE_LIMIT} characters.")
        try:
            with self._session_factory.begin() as session:
                stored = move_journal.load_in(session, operation_id)
                if stored is None:
                    return refused("unknown", "There is no such album move.")
                if stored.last.phase == "KEPT":
                    return refused("already_kept", "This album was already kept as it is.")
                if stored.last.phase != "RECOVERY_REQUIRED":
                    return refused("not_attention", "This album does not need attention.")
                if guard is not None:
                    guard(session)
                move_journal.append_in(session, operation_id, "KEPT", details={"note": note})
        except SQLAlchemyError as error:
            if not _waits(error):
                raise
            problem = MemberProblem(None, None, "journal_unavailable", str(error))
            return AlbumMoveResult(
                operation_id, "waiting", (problem,), "The library cannot record it now."
            )
        except WriterLeaseUnavailableError as error:
            problem = MemberProblem(None, None, "journal_unavailable", str(error))
            return AlbumMoveResult(
                operation_id, "waiting", (problem,), "The library cannot record it now."
            )
        return AlbumMoveResult(operation_id, "kept", message="The album's files stay as they are.")

    def locate(self, operation_id: str) -> tuple[MemberLocation, ...]:
        """Where each member's file is now, by the recorded file ID, size and modification time
        only: read only, nothing hashed or held. Raises ValueError for an unknown operation or
        a damaged journal."""

        _require_operation_id(operation_id)
        stored = self._journal.load(operation_id)
        if stored is None:
            raise ValueError("There is no such album move.")
        journaled = _decode(stored)
        return tuple(
            _where(member, journaled.layout.intermediates.get(member.ordinal))
            for member in journaled.plan.members
        )

    # -- reading ----------------------------------------------------------------------------------

    def pending(self) -> tuple[str, ...]:
        """Unfinished operations, oldest first."""

        return self._journal.unfinished()

    def needing_attention(self) -> tuple[str, ...]:
        """Operations that stopped for Recovery attention."""

        return self._journal.needing_attention()

    def is_undone(self, operation_id: str) -> bool:
        return any(phase == "COMMITTED" for _child, phase in self._journal.children(operation_id))


_PLACES: Final = {
    "original": "its old name",
    "destination": "its new name",
    "intermediate": "its temporary name",
}


def _where(member: MoveMember, step: Path | None) -> MemberLocation:
    """One member's place by ID, size and modification time (see :class:`MemberLocation`)."""
    identity = member.identity
    source = files.id_source(identity.file_id)
    places = [("original", member.source), ("destination", member.target)]
    if step is not None:
        places.append(("intermediate", step))

    def found(where: Where, message: str) -> MemberLocation:
        return MemberLocation(
            member.ordinal, member.kind, member.source, member.target, where, message
        )

    ours: list[tuple[str, Path]] = []
    try:
        for label, name in places:
            spelling = files.entry_spelling(name)
            if spelling is None:
                continue
            others = [other for _label, other in places if str(other) != str(name)]
            if spelling != name.name and any(
                str(other.parent) == str(name.parent) and other.name == spelling for other in others
            ):
                continue  # One entry, seen under another of the member's own names.
            facts = files.path_facts(name, source=source)
            if (
                facts is None
                or not facts.stable_id
                or (facts.volume.serial, facts.file_id)
                != (identity.volume_serial, identity.file_id)
            ):
                continue
            if spelling != name.name or (facts.size, facts.modified_ns) != (
                identity.size_bytes,
                identity.modified_ns,
            ):
                return found(
                    "mismatch", f'The file at "{name}" is spelled or sized otherwise. Check it.'
                )
            ours.append((label, name))
    except OSError as error:
        if _unavailable(error):
            return found("unreachable", "The drive did not answer now.")
        raise
    if len(ours) > 1:
        return found("both", "The file answers at two of its names. Check it.")
    if not ours:
        return found("neither", "The file is at none of its names.")
    label, name = ours[0]
    where = cast(Where, label)
    return found(where, f'At {_PLACES[label]}: "{name}".')


# What another object at a song's new name can be that is surely not the song.
_NOT_THE_SONG: Final = frozenset(
    {
        "is no longer a plain file",
        "is on another drive now",
        "has no lasting number now",
        "was replaced by another file",
    }
)


def _renewed_differs(facts: ObjectFacts, identity: FileIdentity) -> str | None:
    """Another file object at a song's new name may still be the song (a later Rename made a new
    file, and its Undo another): a plain file on the same volume with one link and the same size.
    The caller checks its Library record and bytes separately."""
    if not facts.regular or facts.delete_pending:
        return "is no longer a plain file"
    if not _same_volume(facts, identity):
        return "is on another drive now"
    if not facts.stable_id:
        return "has no lasting number now"
    if facts.links != 1:
        return "got a second name (a hard link)"
    if facts.size != identity.size_bytes:
        return "was changed"
    return None


def _not_at_new_names(names: Sequence[str]) -> str:
    quoted = ", ".join(f'"{name}"' for name in names)
    if len(names) == 1:
        return (
            f"{quoted} is no longer at its new name. "
            "If a later Rename moved it, undo that Rename first."
        )
    return (
        f"{quoted} are no longer at their new names. "
        "If a later Rename moved them, undo that Rename first."
    )


def _undo_message(problems: Sequence[MemberProblem]) -> str:
    changed = [problem for problem in problems if problem.code in {"changed", "replaced"}]
    missing = [problem for problem in problems if problem.code == "missing"]
    others = [problem for problem in problems if problem not in changed and problem not in missing]
    sentences: list[str] = []
    if changed:
        names = ", ".join(f'"{problem.path.name}"' for problem in changed if problem.path)
        sentences.append(f"These files changed since the move: {names}.")
    if missing:
        sentences.append(
            _not_at_new_names([problem.path.name for problem in missing if problem.path])
        )
    sentences.extend(problem.message for problem in others[:3])
    return "The album stays. " + " ".join(sentences)


__all__ = [
    "KEEP_NOTE_LIMIT",
    "MAX_MEMBERS",
    "AlbumMovePlan",
    "AlbumMoveResult",
    "FileIdentity",
    "Ineligible",
    "IneligibleReason",
    "IntentHook",
    "MemberKind",
    "MemberLocation",
    "MemberProblem",
    "MoveMember",
    "MoveRecoverySummary",
    "MoveRefused",
    "MoveWithoutCopy",
    "Outcome",
    "Projection",
    "ProtectedAlbum",
    "UndoCheck",
    "Where",
    "album_plan",
    "capture_member",
    "capture_member_quick",
    "check_eligibility",
    "document_digest",
    "project_inventory",
    "target_name_problems",
]
