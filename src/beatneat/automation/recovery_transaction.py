"""How a repair puts a new file in a song's place, and what the files say after a stop (0.9.1).

The trim and the other lossless repairs (``audio_repair_operations``), the MPEG Layer II conversion
(``mp2_in_mp3_operations``) and the RIFF-wrapped MP3 remux (``riff_wrapped_mp3_operations``) all
replace a song's file, and so does their Undo, the other way round. Each replacement is one
:class:`Swap`, done in the same steps (``media_repairs`` journals them):

1. The new file is made and proven beside the song under a hidden name (``incoming``).
2. The song's file is copied to the backup folder and proven there (:func:`copy_to_backup`).
3. The song's file gets a hidden name (``aside``), an atomic rename (:func:`take_off`).
4. The new file takes the free place, never over another file (:func:`put_in_place`), and the hidden
   song gets its second name (``replaced``). If the song goes back instead (:func:`give_back`), the
   new file gets its second name (``unused``) first.
5. The hidden files go (:func:`discard`). One that cannot go now is left for a later start and
   changes nothing about the result.

Nothing is deleted before step 5, so after a stop anywhere the files themselves say what happened,
and :func:`standing` reads it from them:

* The place has the old bytes (``old``): the new file never took it.
* The place has the new bytes (``new``): it did.
* The place is empty and BeatNeat's to fill (``halfway``): the song still has its first hidden name,
  a stop between steps 3 and 4. Or that file is missing, but the new one is still hidden, and the
  journal says that the song had left its place (``taken_off``).
* The place is empty and nothing of this is so (``gone``): the song was moved or deleted since.
* The place has other bytes (``taken``): another song, or a later change of this one.

For the last two, BeatNeat's own path history can lead to the old or the new bytes at another
place. That counts like the song's own place.

Only bytes (their SHA-256) identify a file, never a name. A look that fails says nothing:
:func:`seen` raises for every error, and for a file that is missing together with its folder, which
is how Windows reports a share that just went away. A start reads no file twice (:class:`Looks`).
"""

from __future__ import annotations

import errno
import os
import stat
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy.exc import SQLAlchemyError

from beatneat.application import exact_files
from beatneat.application import filesystem_safety as safety
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_recycle import _copy_to_managed_recovery, _copy_verified
from beatneat.application.metadata_mutation import (
    _assert_no_reparse_components,
    _retry_access_denied,
    capture_file_identity,
)
from beatneat.db.operation_run_repository import is_busy
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.platform_paths import managed_path
from beatneat.writing_authority import changes_files

type Standing = Literal["old", "new", "halfway", "taken", "gone", "unknown"]


class CannotSee(OSError):
    """A look at a file that says nothing about it."""


class SongChanged(OSError):
    """The song is not the one BeatNeat began with. It is back at its place, as it is now."""

    def __init__(self) -> None:
        super().__init__("The song changed while BeatNeat worked on it.")


@dataclass(frozen=True, slots=True)
class Swap:
    """One file put in another's place (see the module). ``old`` and ``new`` are SHA-256 digests.
    An older BeatNeat had no ``aside``: it deleted the song from its place.
    ``sizes``: what is known of their sizes; a file with another one need not be read.
    ``visibility``: the song's Hidden and System bits. A start doesn't know them: visible."""

    place: Path
    old: str
    new: str
    incoming: Path | None = None
    aside: Path | None = None
    sizes: tuple[int, ...] = ()
    visibility: int = 0

    # The second names tell a song that somebody moves or deletes later from one that BeatNeat took
    # away: a stop can come right after a file got the place, before the journal says so.

    @property
    def replaced(self) -> Path | None:
        """The name ``aside`` gets once the new file is in the place."""

        return _marked(self.aside, "replaced")

    @property
    def unused(self) -> Path | None:
        """The name ``incoming`` gets right before the song goes back to its place."""

        return _marked(self.incoming, "unused")

    @property
    def copied(self) -> Path | None:
        """Where a copy of the backup is made; proven, it gets the name ``aside``."""

        return _marked(self.aside, "copied")

    @property
    def probe(self) -> Path | None:
        """The second name that ``incoming`` has while its drive is asked for hard links."""

        return None if self.incoming is None else _probe(self.incoming)


def _marked(path: Path | None, marker: str) -> Path | None:
    """The hidden name ``path`` with another marker."""

    return None if path is None else path.with_name(f"{Path(path.stem).stem}.{marker}{path.suffix}")


def _probe(incoming: Path) -> Path:
    """A name that a later start knows from the journal: a stop can come before it is gone."""

    return incoming.with_name(f"{Path(incoming.stem).stem}.probe{incoming.suffix}")


class Looks:
    """The files one start has read. It reads none twice: size, time and file id tell that a file is
    the one it knows. What an earlier start had read (``earlier``, from the journal) counts as long
    as nothing is decided on it."""

    def __init__(self) -> None:
        self._read: dict[tuple[Any, ...], str] = {}
        self._earlier: dict[tuple[Any, ...], str] = {}
        self._used: dict[tuple[Any, ...], str] = {}

    def begin(self, earlier: object) -> None:
        """The next entry begins, with what its journal knows (:meth:`document`)."""

        known = earlier if isinstance(earlier, list) else []
        self._earlier = {tuple(look[:-1]): str(look[-1]) for look in known}
        self._used = {}

    def document(self) -> list[list[Any]]:
        return [[*look, digest] for look, digest in self._used.items()]

    def digest(self, path: Path, decides: tuple[str, ...]) -> str:
        look = self._look(path)
        found = self._read.get(look) or self._earlier.get(look)
        if found is None or (found in decides and look not in self._read):
            found = capture_file_identity(path).sha256_hex
            if look != self._look(path):  # it changes at this moment: nothing to remember
                return found
            self._read[look] = found
        self._used[look] = found
        return found

    @staticmethod
    def _look(path: Path) -> tuple[Any, ...]:
        there = path.lstat()
        name = there.st_ino or os.path.normcase(path)  # some drives give a file no id
        return there.st_dev, name, there.st_size, there.st_mtime_ns


_LOOKS: Final[ContextVar[Looks | None]] = ContextVar("repair_looks", default=None)


@contextmanager
def remembering() -> Iterator[Looks]:
    """One start: each file is read once (:class:`Looks`)."""

    looks = Looks()
    token = _LOOKS.set(looks)
    try:
        yield looks
    finally:
        _LOOKS.reset(token)


def looked() -> list[list[Any]]:
    """What this start has read for its current entry; nothing outside a start."""

    looks = _LOOKS.get()
    return [] if looks is None else looks.document()


def is_write_protected(path: Path) -> bool:
    """Whether the person protected the file. BeatNeat never takes that protection away."""

    try:
        return not path.stat().st_mode & stat.S_IWRITE
    except OSError:
        return False  # the step that follows says what is wrong with it


def hidden_name(path: Path, token: str, marker: str) -> Path:
    """A hidden name beside ``path``. Scans leave it out, and ``token`` makes it this step's own."""

    return path.parent / bounded_operation_name(
        stem=path.stem, token=token, marker=marker, suffix=path.suffix, parent=path.parent
    )


def _named(path: Path) -> list[str]:
    """The names in the folder that are ``path``'s: Windows takes upper and lower case for one."""

    wanted = os.path.normcase(path.name)
    with os.scandir(path.parent) as entries:
        return [entry.name for entry in entries if os.path.normcase(entry.name) == wanted]


def on_disk(path: Path) -> Path:
    """``path`` in the upper and lower case that the folder has."""

    names = _named(path)
    return path if path.name in names or len(names) != 1 else path.with_name(names[0])


def seen(path: Path, *decides: str) -> str | None:
    """The SHA-256 of the file at ``path``; None when its folder is there and it is not. Anything
    else raises. ``decides``: the digests that something is done on. A start reads a file again
    before it takes it for one of them."""

    if not availability.drives_answer(path):
        raise CannotSee(_away(path))
    try:
        if path_present(path):
            looks = _LOOKS.get()
            return (
                capture_file_identity(path).sha256_hex
                if looks is None
                else (looks.digest(path, decides))
            )
        names = _named(path)
    except FileNotFoundError as error:
        raise CannotSee(
            _away(path)
            if availability.unavailable(error)  # a lost share can look like a missing file too
            else f"The folder {path.parent} is not there. It was moved or renamed, or its drive is "
            "not connected."
        ) from error
    if names:
        raise CannotSee(f"{path} could not be read.")
    return None


def standing(
    swap: Swap,
    elsewhere: Callable[[str], Path | None],
    *,
    never_placed: bool = False,
    taken_off: bool = False,
) -> tuple[Standing, Path]:
    """What the files say about ``swap``, and where its file is now. ``elsewhere`` follows bytes to
    the place BeatNeat moved them to. What the journal knows: the song had left its place
    (``taken_off``), and the new file did not get it (``never_placed``)."""

    at = _at_place(swap)
    if at is not None and at in (swap.old, swap.new):
        return ("old" if at == swap.old else "new"), swap.place
    if at is None and swap.aside is not None and seen(swap.aside, swap.old) is not None:
        return "halfway", swap.place
    if swap.new and (found := elsewhere(swap.new)) is not None:
        return "new", found
    if swap.old and (found := elsewhere(swap.old)) is not None:
        return "old", found
    if at is None and ours(swap, never_placed=never_placed, taken_off=taken_off):
        return "halfway", swap.place
    return ("gone" if at is None else "taken"), swap.place


def _at_place(swap: Swap) -> str | None:
    """The SHA-256 of the file at the place; "other" for one that its size already tells apart."""

    if swap.sizes and availability.drives_answer(swap.place):
        with suppress(OSError):
            if swap.place.lstat().st_size not in swap.sizes:
                return "other"
    return seen(swap.place, swap.old, swap.new)


def ours(
    swap: Swap, *, never_placed: bool = False, taken_off: bool = False, now: bool = True
) -> bool:
    """Whether the place is BeatNeat's to fill once it is empty: the song left it, and the new file
    never got it. ``now``: it is empty, so the answer decides something."""

    old, new = ((swap.old,), (swap.new,)) if now else ((), ())
    if never_placed or (swap.aside is not None and seen(swap.aside, *old) is not None):
        return True
    return taken_off and swap.incoming is not None and seen(swap.incoming, *new) == swap.new


def require_publication_without_replace(staged: Path) -> None:
    """On POSIX a free name is taken with a hard link, never over a file. A file system without
    hard links refuses here, before anything at the name moves, not once it is free."""

    if os.name == "nt":
        return  # rename refuses an occupied name
    probe = _probe(staged)
    try:
        probe.unlink(missing_ok=True)
        os.link(staged, probe, follow_symlinks=False)
    except (OSError, NotImplementedError):
        raise OSError(
            "This folder's file system cannot take a name without the risk of replacing a file, "
            "so nothing was changed."
        ) from None
    os.unlink(probe)


def copy_to_backup(path: Path, copy: Path, *, size: int, modified: int, sha256: str) -> None:
    """A proven copy of ``path`` at ``copy``, in a folder of its own. ``path`` stays."""

    try:
        _copy_to_managed_recovery(
            source=path,
            recovery_path=copy,
            source_stat=path.lstat(),
            expected_size=size,
            expected_mtime_ns=modified,
            expected_sha256=sha256,
        )
    except BaseException:
        _drop_unfinished(copy, sha256)
        raise


def stage_copy(path: Path, copy: Path, sha256: str, *, staging: Path | None = None) -> Path:
    """A proven copy of the backup ``copy`` beside ``path``, under a hidden name. The backup must
    hold ``sha256`` before anything is written, and the new copy after. ``path`` stays."""

    copy = managed_path(copy)
    # The drive first: a folder that cannot be seen is not a missing copy.
    held = seen(copy, sha256) if seen_folder(copy) else None
    if held != sha256:
        what = "is missing" if held is None else "does not hold the original's bytes"
        raise CannotSee(f"The copy in the backup folder {what}: {copy}")
    staging = staging or hidden_name(path, uuid.uuid4().hex, "restore")
    try:
        if _copy_verified(copy, staging) != sha256:
            raise OSError("The copy in the backup folder changed while it was read.")
    except FileExistsError:
        raise  # never this step's file
    except BaseException:
        _drop_unfinished(staging, None)
        raise
    return staging


def seen_folder(path: Path) -> bool:
    """Whether the folder of ``path`` is there, on a drive that answers."""

    if not availability.drives_answer(path):
        raise CannotSee(_away(path))
    return path.parent.is_dir()


def _away(path: Path | None) -> str:
    drive = "The drive" if path is None or not path.anchor else f"The drive {path.anchor}"
    return f"{drive} is not connected or does not answer."


def _drop_unfinished(path: Path, sha256: str | None) -> None:
    """Remove the copy that a failed step was making here; one that holds ``sha256`` stays."""

    try:
        if sha256 is None:
            path.unlink(missing_ok=True)
        elif capture_file_identity(path).sha256_hex != sha256:
            path.unlink()
            path.parent.rmdir()
    except (OSError, ValueError, RuntimeError):
        return


@changes_files
def take_off(swap: Swap) -> None:
    """Give the file at the place its hidden name. If it is another file by now, it goes back."""

    if swap.aside is None:  # narrowed: every new swap has one
        raise ValueError("A file leaves its place only for a hidden name.")
    aside = swap.aside
    # A scanner or a player has a file it just noticed open for a moment (an Undo right after its
    # repair). Whatever is at the place by then, its bytes are proven after the move.
    _retry_access_denied(lambda: os.rename(swap.place, aside))
    if (held := seen(swap.aside, swap.old)) != swap.old:
        give_back(swap)
        if held is not None and seen(swap.place) == held:
            raise SongChanged
        raise CannotSee(f"{swap.place} could not be read.")


@changes_files
def _publish_without_replace(hidden: Path, place: Path, visibility: int = 0) -> None:
    """Give a hidden file the free ``place``, never over another file, by the same means that
    :func:`require_publication_without_replace` asked for. The bytes are looked at before and
    after. So a file that another program has open, or that its drive gives no id, goes back too."""

    _assert_no_reparse_components(hidden)
    _assert_no_reparse_components(place)
    if os.name == "nt":
        os.rename(hidden, place)
        with suppress(OSError):  # the bytes are looked at after this
            safety.finish_file(place, place.lstat(), visibility)
        return
    # A new file can arrive at either name even after the link succeeds. Never
    # remove that file as cleanup. On a drive with no IDs compare the bytes.
    before = hidden.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise CannotSee(f"{hidden} is not a regular file.")
    os.link(hidden, place, follow_symlinks=False)
    _assert_no_reparse_components(hidden)
    _assert_no_reparse_components(place)
    source, target = hidden.lstat(), place.lstat()
    if not (
        before.st_ino and os.path.samestat(before, source) and os.path.samestat(source, target)
    ) and (capture_file_identity(hidden).sha256_hex != capture_file_identity(place).sha256_hex):
        raise CannotSee(f"Check {hidden} and {place}. A file changed while it was being moved.")
    with suppress(OSError):  # a second name of the same file; a later start removes it
        hidden.unlink()


@changes_files
def give_back(swap: Swap, copy: Path | None = None) -> None:
    """Put the song back at its free place: what :func:`take_off` took, or else a copy of the backup
    ``copy``."""

    aside = swap.aside or hidden_name(swap.place, uuid.uuid4().hex, "original")
    copied, incoming, unused = _marked(aside, "copied"), swap.incoming, swap.unused
    if copied is not None and not path_present(aside):
        if copy is None:
            raise CannotSee("The journal names no copy in the backup folder.")
        discard(copied, None, [])  # an unfinished one, after a stop right here
        os.rename(stage_copy(swap.place, copy, swap.old, staging=copied), aside)
    if incoming is not None and unused is not None:
        with suppress(OSError):
            os.rename(incoming, unused)
    try:
        # A player opens a file again that it had open before: as in put_in_place, but a start
        # waits for nobody.
        _patiently(lambda: _publish_without_replace(aside, swap.place, swap.visibility))
    except OSError:
        if swap.aside is None:
            discard(aside, swap.old, [])  # nobody would look for it
        raise


@changes_files
def put_in_place(swap: Swap) -> None:
    """The new file takes the free place, never over a file, and is proven there."""

    incoming, aside, replaced = swap.incoming, swap.aside, swap.replaced
    if incoming is None:  # narrowed: every new swap has one
        raise ValueError("There is no new file for this place.")
    # A scanner that opens the new file at once has it for a moment.
    _retry_access_denied(lambda: _publish_without_replace(incoming, swap.place, swap.visibility))
    if aside is not None and replaced is not None:
        with suppress(OSError):
            _retry_access_denied(lambda: os.rename(aside, replaced))
    if seen(swap.place, swap.new) != swap.new:
        raise CannotSee("The new file could not be verified at its place.")


def _patiently(step: Callable[[], None]) -> None:
    """``step``, tried again while another program has the file for a moment; a start tries once."""

    step() if _LOOKS.get() is not None else _retry_access_denied(step)


def discard_old(swap: Swap, left: list[dict[str, Any]], copy: Path | None = None) -> None:
    """:func:`discard` for the hidden song, whichever name it has."""

    for path in (swap.aside, swap.replaced):
        discard(path, swap.old, left, copy)
    discard(swap.copied, None, left)


def discard_new(swap: Swap, left: list[dict[str, Any]]) -> None:
    """:func:`discard` for the hidden new file, whichever name it has."""

    for path in (swap.incoming, swap.unused, swap.probe):
        discard(path, swap.new or None, left)


def discard(
    path: Path | None, sha256: str | None, left: list[dict[str, Any]], copy: Path | None = None
) -> None:
    """Remove a hidden file of BeatNeat's that nothing needs any more: only the bytes it was made
    with (``sha256`` None: an unfinished file, known by the entry's id in its name), and with
    ``copy`` only when that backup copy was seen with the same bytes. Never raises: one that has to
    stay is added to ``left``, for a later start. A start tries it once and waits for nobody."""

    if path is None:
        return
    try:
        there = seen_folder(path) and path_present(path)
        before = path.lstat() if there else None
        if there and is_write_protected(path):
            raise CannotSee(f"{path} is write-protected.")
        if not (there if sha256 is None else seen(path, sha256) == sha256):
            return
        if copy is not None and seen(managed_path(copy), str(sha256)) != sha256:
            raise CannotSee(f"The copy in the backup folder is not complete: {copy}")
        # Reading both files can take long. The last look at the name comes after that.
        if before is None or not exact_files.still_there(path, before):
            raise CannotSee(f"Another program changed or replaced {path}.")
        _patiently(path.unlink)
    except Exception:
        left.append(
            {"path": str(path), "sha256": sha256, "copy": None if copy is None else str(copy)}
        )


# What went wrong, as a person reads it ---------------------------------------------------------

_IN_USE: Final = frozenset({5, 32, 33})
_FULL: Final = frozenset({39, 112, 1295})
_WRITE_PROTECTED: Final = 19
_EXISTS: Final = 183


def words(error: BaseException) -> str:
    """Why a step failed, without class names and error numbers: the system's reason behind it when
    there is one, else BeatNeat's own sentence."""

    for cause in _causes(error):
        if isinstance(cause, CannotSee):
            return str(cause)
        if is_busy(cause):
            return "Another program keeps the library locked."
        if isinstance(cause, SQLAlchemyError):
            return "The library could not be written."
        if isinstance(cause, OSError) and (cause.errno or getattr(cause, "winerror", None)):
            return _system_words(cause)
    if isinstance(error, (ValueError, OSError)) or type(error).__module__.startswith("beatneat."):
        return str(error)[:700]
    return "An unexpected problem stopped it."


def not_registered(error: BaseException) -> dict[str, Any]:
    """What a registration says of ``error``. A library that could not be written, such as one that
    another program keeps locked, gets it at the next start (``retry_at_start``)."""

    library = any(isinstance(cause, SQLAlchemyError) for cause in _causes(error))
    return {"error": words(error), **({"retry_at_start": True} if library else {})}


def _causes(error: BaseException) -> Iterator[BaseException]:
    known: set[int] = set()
    cause: BaseException | None = error
    while cause is not None and id(cause) not in known:
        known.add(id(cause))
        yield cause
        cause = cause.__cause__ or (None if cause.__suppress_context__ else cause.__context__)


def _system_words(error: OSError) -> str:
    code, number = getattr(error, "winerror", None), error.errno
    path = Path(error.filename) if isinstance(error.filename, (str, Path)) else None
    name = "A file" if path is None else str(path)
    if code in _FULL or number in {errno.ENOSPC, errno.EDQUOT}:
        return "There is not enough free space on the drive."
    if code == _WRITE_PROTECTED or number == errno.EROFS:
        return "The drive is write-protected."
    if code in _IN_USE or (code is None and number in {errno.EACCES, errno.EPERM, errno.EBUSY}):
        return f"{name} is open in another program, or BeatNeat may not change it."
    if code == _EXISTS or number == errno.EEXIST:
        return f"Another file has the name {name if path is None else error.filename2 or name}."
    if availability.unavailable(error):  # first: Windows counts a lost share as a missing file too
        return _away(path)
    if number == errno.ENOENT:
        return f"{name} is not there."
    return f"{name} could not be changed: {error.strerror or 'the system refused it'}."


__all__ = [
    "CannotSee",
    "Looks",
    "SongChanged",
    "Standing",
    "Swap",
    "copy_to_backup",
    "discard",
    "discard_new",
    "discard_old",
    "give_back",
    "hidden_name",
    "is_write_protected",
    "looked",
    "not_registered",
    "on_disk",
    "ours",
    "put_in_place",
    "remembering",
    "require_publication_without_replace",
    "seen",
    "stage_copy",
    "standing",
    "take_off",
    "words",
]
