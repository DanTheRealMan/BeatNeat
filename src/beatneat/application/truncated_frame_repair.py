"""Repair a truncated final MPEG frame by trimming it (0.7.11).

Old rips often end with a final MPEG Layer III frame whose header declares more bytes than the
file holds. Decoders cannot play that partial frame (it is at most one frame, about 26 ms), and
the audio-integrity audit reports it as ``truncated_final_frame`` (severity *fail*), which made
Full Auto refuse the source. Trimming the partial frame, while keeping any ID3v1 / APEv2
trailer, leaves every complete frame byte-for-byte unchanged: on a sample of affected library
files the audit then passed and the Chromaprint fingerprint stayed identical.

The trim is its own verified transaction (the ID3 writer refuses audio-payload changes): a
backup copy is written first, the repaired bytes are staged beside the source, re-checked,
and promoted over it only while the source is still the exact bytes that were read. Whether
the backup is kept for Undo follows the Safety setting (full-file backups keep it).

0.8.37 (part LA): the repair is always undoable. The trimmed bytes (at most one partial frame,
:data:`_MAXIMUM_REPAIR_BYTES`) and where they started are returned with the result
(``removed_offset``, ``removed_data``) and stored in the repair's receipt (migration 0100), so
Undo (:func:`undo_truncated_frame_repair`) rebuilds the original from the repaired file and those
bytes, verified by both SHA-256 values, under "Database history only" too, like the other audio
repairs; a kept full-file backup still works as before.

0.8.63: the promotion and Undo's restore no longer replace whatever is at the name
(:func:`_promote_verified`): the file there moves aside, is proven to be the expected bytes, and
only then does the new file take the free name. A file that arrived after the last check stays.

0.8.64: ``before_changes`` hears the planned trim, or the planned Undo, before anything is written
(the service records the receipt as pending there, or its Undo as begun). After a stop in the
middle, :func:`resolve_pending_trim` and :func:`resolve_pending_undo` settle it from the receipt's
own evidence (start-up recovery and Undo).
"""

from __future__ import annotations

import hashlib
import os
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal

from beatneat.application import exact_files
from beatneat.application.audio_integrity import (
    _SUFFIX_LIMIT,
    _apev2_trailer_start,
    _find_frame_run,
    _id3v2_audio_start,
    _mpeg_frame_length,
)
from beatneat.application.filesystem_safety import open_denying_changes, visibility_at
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.media_reads import read_slot, read_song_bytes
from beatneat.writing_authority import changes_files

TRUNCATED_FINAL_FRAME = "truncated_final_frame"
TruncatedFrameHandling = Literal["repair", "write_as_is", "skip"]
TruncatedFrameRepairOutcome = Literal["repaired", "not_needed", "failed"]
_MAXIMUM_REPAIR_BYTES = (
    8_192  # a Layer III frame is at most 2,881 bytes; anything larger is not a frame tail
)
_REPLACE_ATTEMPTS = 6
# A sync point is trusted only after this many consecutive frames of the same stream (or a
# shorter run that ends exactly at the audio end), so tag text or artwork bytes inside a stray
# block are not mistaken for audio.
_CONFIRMED_SYNC_FRAMES = 4


class TruncatedFrameRepairError(RuntimeError):
    """A repair was refused or could not be verified; the source is unchanged."""


class UnrecordedTrimError(RuntimeError):
    """0.8.64 (T1010b): a trim was made, but neither its receipt could be recorded nor its
    original put back: the file keeps the trimmed bytes and nothing in Activity can undo it.
    Carries the bytes before and after and the verified copy of the original (``backup_path``),
    so the refusal can say where the original is."""

    def __init__(
        self,
        message: str,
        *,
        before_sha256: str,
        after_sha256: str,
        backup_path: Path | None,
    ) -> None:
        super().__init__(message)
        self.before_sha256 = before_sha256
        self.after_sha256 = after_sha256
        self.backup_path = backup_path


@dataclass(frozen=True, slots=True)
class TruncatedFrame:
    """The partial final frame: bytes ``[start, end)``; ``end`` is where any trailer begins."""

    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass(frozen=True, slots=True)
class TruncatedFrameRepairResult:
    path: Path
    outcome: TruncatedFrameRepairOutcome
    removed_bytes: int = 0
    before_size: int | None = None
    before_modified_time_ns: int | None = None
    before_sha256: str | None = None
    after_size: int | None = None
    after_sha256: str | None = None
    backup_path: Path | None = None
    message: str | None = None
    # 0.8.37 (part LA): where the trimmed bytes began in the original, and the bytes themselves.
    removed_offset: int | None = None
    removed_data: bytes | None = None


def locate_truncated_final_frame(data: bytes) -> TruncatedFrame | None:
    """Find the partial final frame with the audit's own frame-walk rules, or None.

    Like the audit, the walk starts at the first confirmed two-frame run inside the bounded tail
    window, stops before an ID3v1 ``TAG`` block and an exact APEv2 trailer, and reports a
    truncation only after at least two whole frames were confirmed.
    """

    end = len(data)
    if end >= 128 and data[-128:-125] == b"TAG":
        end -= 128
    trailer = _apev2_trailer_start(data, end)
    if trailer is not None:
        end = trailer
    window_start = max(0, end - _SUFFIX_LIMIT)
    run = _find_frame_run(data, window_start, end)
    if run is None:
        return None
    position = run[0]
    confirmed = 0
    while position + 4 <= end:
        length = _mpeg_frame_length(data[position : position + 4])
        if length is None:
            return None
        if position + length > end:
            if confirmed < 2 or end - position > _MAXIMUM_REPAIR_BYTES:
                return None
            return TruncatedFrame(start=position, end=end)
        confirmed += 1
        position += length
    return None


@dataclass(frozen=True, slots=True)
class CompleteFrameAudio:
    """The complete MPEG Layer III frames of a file, as ordered ``[start, end)`` byte segments.

    ``dropped_bytes`` counts the bytes of the audio region that are not complete frames of the
    stream: junk before the first frame, stray blocks between frames (a tag fragment, a Lyrics3
    block) and a truncated final frame (``truncated_final_frame``). Tags outside the audio
    region (the ID3v2 prefix, an ID3v1 or APEv2 trailer) are left out without being counted.
    """

    segments: tuple[tuple[int, int], ...]
    dropped_bytes: int
    truncated_final_frame: bool

    @property
    def audio_bytes(self) -> int:
        return sum(end - start for start, end in self.segments)


def locate_complete_frames(data: bytes) -> CompleteFrameAudio | None:
    """Walk every MPEG frame of ``data``, resynchronizing past non-frame bytes (0.7.18).

    This only plans a *temporary* fingerprinting copy; the source is never changed. Some old
    rips carry a stray block inside the audio stream, and fpcalc then stops with "Error reading
    from the audio source (Invalid data found when processing input)" a few seconds in, although
    every frame around the block decodes. Returns None when no confirmed frame stream exists.
    """

    start = _id3v2_audio_start(data[:10], len(data), []) or 0
    end = len(data)
    if end - start >= 128 and data[end - 128 : end - 125] == b"TAG":
        end -= 128
    trailer = _apev2_trailer_start(data, end)
    if trailer is not None and trailer >= start:
        end = trailer
    position = _confirmed_sync(data, start, end, signature=None)
    if position is None:
        return None
    signature = _stream_signature(data[position : position + 4])
    segments: list[tuple[int, int]] = []
    dropped = position - start
    truncated = False
    segment_start = position
    while True:
        header = data[position : position + 4]
        length = _mpeg_frame_length(header) if position + 4 <= end else None
        same_stream = length is not None and _stream_signature(header) == signature
        if same_stream and length is not None and position + length <= end:
            position += length
            continue
        if position > segment_start:
            segments.append((segment_start, position))
        if position >= end:
            break
        resume = _confirmed_sync(data, position + 1, end, signature=signature)
        if resume is None:
            # A same-stream header that overruns the audio end is the partial final frame.
            truncated = same_stream
            dropped += end - position
            break
        dropped += resume - position
        position = segment_start = resume
    return CompleteFrameAudio(
        segments=tuple(segments), dropped_bytes=dropped, truncated_final_frame=truncated
    )


def _stream_signature(header: bytes) -> tuple[int, int]:
    """MPEG version, layer and sample-rate bits: constant for every frame of one stream."""

    return header[1] & 0x1E, header[2] & 0x0C


def _confirmed_sync(
    data: bytes, start: int, end: int, *, signature: tuple[int, int] | None
) -> int | None:
    """The first position where a confirmed run of same-stream frames begins, or None."""

    candidate = data.find(b"\xff", start, max(start, end - 3))
    while candidate != -1:
        wanted = signature or _stream_signature(data[candidate : candidate + 4])
        position = candidate
        frames = 0
        while frames < _CONFIRMED_SYNC_FRAMES and position + 4 <= end:
            header = data[position : position + 4]
            length = _mpeg_frame_length(header)
            if length is None or _stream_signature(header) != wanted or position + length > end:
                break
            frames += 1
            position += length
        if frames >= _CONFIRMED_SYNC_FRAMES or (frames >= 2 and position == end):
            return candidate
        candidate = data.find(b"\xff", candidate + 1, max(candidate + 1, end - 3))
    return None


def staged_trim_path(source: Path, operation_id: str) -> Path:
    """Where the trim stages its repaired copy, beside the source under a hidden name."""

    return source.parent / f".{operation_id}.frame-repair{source.suffix}"


def retired_trim_folder(source: Path, token: str) -> Path:
    """The private folder the swap moves the file at the name into (0.8.63)."""

    return source.parent / f".{token}.frame-retired"


def undo_token(operation_id: str) -> str:
    """The token of the hidden names an Undo's swap of this repair uses (0.8.64): known before
    it begins, so a stop in the middle leaves nothing that has to be guessed."""

    return f"{operation_id}-undo"


def restored_copy_path(source: Path, token: str) -> Path:
    """Where a copy of the original is staged beside its name, hidden."""

    return source.parent / f".{token}.frame-restore{source.suffix}"


def repair_truncated_final_frame(
    path: Path,
    *,
    backup_root: Path,
    operation_id: str,
    expected_sha256: str | None = None,
    before_changes: Callable[[TruncatedFrameRepairResult], None] | None = None,
) -> TruncatedFrameRepairResult:
    """Trim a truncated final frame in place; the verified backup copy is left for the caller.

    The caller decides whether to keep the backup (full-file backups, Undo) or release it after
    its own bookkeeping committed (database-history backups).

    0.8.63: ``expected_sha256`` (an Apply's confirmed bytes, or the previous repair's verified
    result) is checked against the bytes read here, before the backup or the staged copy exists:
    a file replaced after an earlier check is refused, never trimmed on its own new hash.

    0.8.64: ``before_changes`` hears the planned result (both hashes, the trimmed bytes and where
    they began, where the backup goes) before the backup, the staged copy or the swap: the
    service records the receipt as pending there, so a stop at any later step leaves a receipt
    that names everything :func:`resolve_pending_trim` needs. If it raises, nothing was written.
    With a receipt, the original the swap moved aside stays in the private folder until the
    receipt is finished (:func:`release_moved_aside`): it is that receipt's own proof that its
    swap took the name.
    """

    source = path.expanduser().absolute()
    if not source.is_file() or source.is_symlink():
        raise TruncatedFrameRepairError("The source is not a regular file.")
    before_stat = source.stat()
    data = read_song_bytes(source)
    if len(data) != before_stat.st_size:
        raise TruncatedFrameRepairError("The source changed while it was read.")
    before_sha = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and before_sha != expected_sha256:
        raise TruncatedFrameRepairError(
            "The file changed after it was checked, so it was not repaired."
        )
    frame = locate_truncated_final_frame(data)
    if frame is None:
        return TruncatedFrameRepairResult(
            path=source,
            outcome="not_needed",
            before_size=len(data),
            before_sha256=before_sha,
            after_size=len(data),
            after_sha256=before_sha,
            message="No truncated final frame was found.",
        )
    repaired = data[: frame.start] + data[frame.end :]
    if locate_truncated_final_frame(repaired) is not None:
        raise TruncatedFrameRepairError("The trimmed audio still ends in a partial frame.")
    after_sha = hashlib.sha256(repaired).hexdigest()

    backup = backup_root.expanduser().absolute() / operation_id / source.name
    planned = TruncatedFrameRepairResult(
        path=source,
        outcome="repaired",
        removed_bytes=frame.length,
        before_size=len(data),
        before_modified_time_ns=before_stat.st_mtime_ns,
        before_sha256=before_sha,
        after_size=len(repaired),
        after_sha256=after_sha,
        backup_path=backup,
        removed_offset=frame.start,
        removed_data=data[frame.start : frame.end],
    )
    if before_changes is not None:
        before_changes(planned)
    backup.parent.mkdir(parents=True, exist_ok=True)
    _write_verified(backup, data, before_sha)
    staged = staged_trim_path(source, operation_id)
    try:
        _write_verified(staged, repaired, after_sha)
        _require_tags_unchanged(source, staged)
        current = source.stat()
        if (current.st_size, current.st_mtime_ns) != (
            before_stat.st_size,
            before_stat.st_mtime_ns,
        ) or hashlib.sha256(read_song_bytes(source)).hexdigest() != before_sha:
            raise TruncatedFrameRepairError(
                "The source changed before promotion; nothing was changed."
            )
        # 0.8.63: never an unconditional replace after that check (a file arriving in between
        # would be lost); the swap proves the bytes it takes from the name once more.
        _promote_verified(
            staged,
            source,
            current_sha256=before_sha,
            staged_sha256=after_sha,
            token=operation_id,
            changed="The source changed before promotion; nothing was changed.",
            backup=(backup, before_sha),
            keep_moved_aside=before_changes is not None,
        )
    finally:
        staged.unlink(missing_ok=True)
    return planned


def _require_tags_unchanged(source: Path, staged: Path) -> None:
    """The trim manages no tag: every tag value must be exactly the source's (0.7.54)."""

    from beatneat.audio import tag_preservation

    try:
        tag_preservation.require_preserved(
            tag_preservation.capture(source),
            tag_preservation.capture(staged, source.suffix),
            tag_preservation.WriteScope(frozenset(), "frame repair"),
            label="repaired",
        )
    except ID3WriteError as exc:
        raise TruncatedFrameRepairError(str(exc)) from exc


@read_slot()
def trim_truncated_final_frame_in_staged_copy(
    staged: Path, backup: Path, *, before_sha256: str
) -> None:
    """Trim only a private artwork staging copy, keeping the original backup intact."""

    flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(staged, flags), "r+b") as stream:
        opened = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or not os.path.samestat(staged.lstat(), opened)
        ):
            raise TruncatedFrameRepairError("The frame trim requires a private staging file.")
        data = stream.read()
        if hashlib.sha256(data).hexdigest() != before_sha256:
            raise TruncatedFrameRepairError("The staged copy has changed since it was backed up.")
        frame = locate_truncated_final_frame(data)
        if frame is None:
            raise TruncatedFrameRepairError(
                "The previewed truncated final frame could not be trimmed."
            )
        repaired = data[: frame.start] + data[frame.end :]
        if locate_truncated_final_frame(repaired) is not None:
            raise TruncatedFrameRepairError("The trimmed audio still ends in a partial frame.")
        stream.seek(0)
        stream.write(repaired)
        stream.truncate()
        stream.seek(0)
        if stream.read() != repaired or not os.path.samestat(staged.lstat(), opened):
            raise TruncatedFrameRepairError("The staged frame trim failed exact verification.")
    _require_tags_unchanged(backup, staged)


def undo_truncated_frame_repair(
    path: Path,
    *,
    backup_path: Path | None,
    before_sha256: str,
    after_sha256: str,
    removed_offset: int | None = None,
    removed_data: bytes | None = None,
    token: str | None = None,
    before_changes: Callable[[int], None] | None = None,
    new_backup: Path | None = None,
) -> Literal["trimmed_bytes", "backup"]:
    """Restore the exact original, if the file is still the repaired bytes.

    0.8.64: ``before_changes`` hears the repaired file's modification time once the original is
    proven and before anything is written (the service records the Undo as begun there); ``token``
    names the swap's hidden copies (:func:`undo_token`). If it raises, nothing was written.

    0.8.37 (part LA): from the trimmed bytes the receipt keeps (``removed_offset``,
    ``removed_data``) when it has them: the repaired file with those bytes put back must hash to
    ``before_sha256``. Otherwise from the kept full-file backup, as before. Returns which was used.

    ``new_backup``: where the original is saved first if there is no backup and the drive gives no
    lasting file number. There nothing proves the restored file for longer than a moment.
    """

    source = path.expanduser().absolute()
    modified_time_ns = source.stat().st_mtime_ns
    current = read_song_bytes(source)
    if hashlib.sha256(current).hexdigest() != after_sha256:
        raise TruncatedFrameRepairError("The file changed after the repair; Undo was refused.")
    swap = token or f"{os.getpid()}-{time.monotonic_ns()}"
    if removed_data is not None and removed_offset is not None:
        if not 0 <= removed_offset <= len(current) or len(removed_data) > _MAXIMUM_REPAIR_BYTES:
            raise TruncatedFrameRepairError("The repair's trimmed bytes are not usable.")
        original = current[:removed_offset] + removed_data + current[removed_offset:]
        if hashlib.sha256(original).hexdigest() != before_sha256:
            raise TruncatedFrameRepairError(
                "The repair's trimmed bytes do not rebuild the original; Undo was refused."
            )
        if backup_path is None and new_backup is not None and not _has_lasting_number(source):
            new_backup.parent.mkdir(parents=True, exist_ok=True)
            _write_verified(new_backup, original, before_sha256)
            backup_path = new_backup
        if before_changes is not None:
            before_changes(modified_time_ns)
        _restore_bytes(
            original,
            source,
            before_sha256,
            current_sha=after_sha256,
            token=swap,
            backup_path=backup_path,
        )
        return "trimmed_bytes"
    if backup_path is None:
        raise TruncatedFrameRepairError(
            "No backup was kept for this repair (database-history backups) and it keeps no "
            "trimmed bytes (a repair made before 0.8.37); it cannot be undone."
        )
    if hashlib.sha256(read_song_bytes(backup_path)).hexdigest() != before_sha256:
        raise TruncatedFrameRepairError("The repair backup does not match the original.")
    if before_changes is not None:
        before_changes(modified_time_ns)
    _restore_bytes(
        read_song_bytes(backup_path),
        source,
        before_sha256,
        current_sha=after_sha256,
        token=swap,
        backup_path=backup_path,
    )
    return "backup"


def _restore_bytes(
    data: bytes,
    source: Path,
    expected_sha: str,
    *,
    current_sha: str,
    token: str,
    backup_path: Path | None,
) -> None:
    """Put ``data`` (the original) at ``source`` while ``source`` still holds ``current_sha``
    (the repaired bytes Undo checked)."""

    staged = restored_copy_path(source, token)
    try:
        _write_verified(staged, data, expected_sha)
        _promote_verified(
            staged,
            source,
            current_sha256=current_sha,
            staged_sha256=expected_sha,
            token=token,
            changed="The file changed after the repair; Undo was refused.",
            backup=None if backup_path is None else (backup_path, expected_sha),
        )
    finally:
        staged.unlink(missing_ok=True)


def _write_verified(path: Path, data: bytes, expected_sha: str) -> None:
    with open(path, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    if hashlib.sha256(read_song_bytes(path)).hexdigest() != expected_sha:
        raise TruncatedFrameRepairError(f"A written copy failed verification: {path.name}")


def _promote_verified(
    staged: Path,
    target: Path,
    *,
    current_sha256: str,
    staged_sha256: str,
    token: str,
    changed: str,
    backup: tuple[Path, str] | None,
    keep_moved_aside: bool = False,
) -> None:
    """Swap the verified ``staged`` file in for ``target`` only while ``target`` still holds
    ``current_sha256`` (0.8.63).

    0.8.64: ``keep_moved_aside`` leaves the verified file the swap moved aside in the private
    folder (the trim's receipt deletes it once it is finished).

    ``os.replace`` takes whatever file is at the name, so a file that arrived after the last check
    was lost. Here the file at the name moves aside into a new private folder beside it and its
    bytes are checked there. Only then is the staged file published at the free name, never over
    a file, and verified. A file that is not the expected one goes back (``changed`` says why the
    swap was refused). The file moved aside is deleted only once the published one verifies
    (:func:`_let_go`, ``backup``: the original's backup and SHA-256); otherwise it goes back too,
    or stays in the folder (the error names it) when the name was taken in the meantime.
    """

    holder = retired_trim_folder(target, token)
    holder.mkdir(mode=0o700)
    retired = holder / "original"
    try:
        if os.name != "nt":
            # POSIX takes the free name with a hard link: a file system without them refuses
            # here, before the file at the name moves.
            try:
                os.link(staged, holder / "link-check")
            except OSError as error:
                raise TruncatedFrameRepairError(
                    "This folder's file system cannot take a name without the risk of replacing "
                    f"a file, so nothing was changed ({error.strerror or type(error).__name__})."
                ) from error
            os.unlink(holder / "link-check")
        _rename_with_retry(target, retired)
        try:
            if _sha256(retired) != current_sha256:
                raise TruncatedFrameRepairError(changed)
            try:
                _publish(staged, target)
                exact_files.keep_visibility(target, visibility_at(retired))
            except Exception as error:
                raise TruncatedFrameRepairError(
                    f"The repaired file could not take the name ({error}); nothing was changed."
                ) from error
        except Exception:
            _put_back(retired, target)
            raise
        verified = _sha256(target) == staged_sha256
        if verified and not keep_moved_aside:
            stays = _let_go((retired,), (target, staged_sha256), backup)
            verified = not stays or _sha256(target) == staged_sha256
        if not verified:
            raise TruncatedFrameRepairError(
                f"Another program changed {target.name} right after BeatNeat wrote it. That "
                f"version stays. The file from before is kept at {retired}."
            )
    finally:
        with suppress(OSError):
            holder.rmdir()


def _publish(source: Path, target: Path) -> None:
    """Move ``source`` to the free name ``target``, never over a file (0.8.63)."""

    from beatneat.application.filename_rename import _publish_without_replace

    _publish_without_replace(source, target)


def _put_back(retired: Path, target: Path) -> None:
    """Return the file moved aside to its free name (never over a file), or say where it is."""

    try:
        _publish(retired, target)
    except Exception as error:
        raise TruncatedFrameRepairError(
            f"Another file took the name while the repair ran; it was kept, and the file that was "
            f"there is at {retired}."
        ) from error


def _let_go(
    copies: tuple[Path, ...], name: tuple[Path, str] | None, backup: tuple[Path, str] | None
) -> tuple[Path, ...]:
    """Remove our own copies beside the song while another file makes them extra ones.

    ``name`` (the song and the SHA-256 it must have) counts where a lasting file number proves,
    right before each removal, that this file is still there. Otherwise only the original's
    verified ``backup`` counts, which then stays. Returns the copies that could not go: neither
    file qualified, or a program has one of them open (after short retries)."""

    for path, sha256 in filter(None, (name, backup)):
        song = name is not None and path == name[0]
        for attempt in range(_REPLACE_ATTEMPTS):
            left = tuple(copy for copy in copies if os.path.lexists(copy))
            if not left:
                return ()
            try:
                with exact_files.hold(path) as kept:
                    if kept.data[1] != sha256 or (song and not kept.provable()):
                        break
                    for copy in left:
                        exact_files.retire(
                            copy, exact_files.named_content(copy), keep=kept, last_original=song
                        )
            except PermissionError:
                if attempt < _REPLACE_ATTEMPTS - 1:
                    time.sleep(0.25 * (attempt + 1))
            except (OSError, RuntimeError):
                break
    return tuple(copy for copy in copies if os.path.lexists(copy))


def _has_lasting_number(path: Path) -> bool:
    with _open_for_proof(path) as handle:
        return exact_files.Opened(handle.fileno()).at(path)


def moved_aside(source: Path, token: str) -> Path:
    """Where a swap with this token keeps the file that it took from the name."""

    return retired_trim_folder(source.expanduser().absolute(), token) / "original"


def release_beside_backup(
    source: Path, operation_id: str, before_sha256: str, backup: Path
) -> None:
    """Delete the original that a finished trim moved aside, while its verified backup stays."""

    copy = moved_aside(source, operation_id)
    _let_go((copy,), None, (backup, before_sha256))
    with suppress(OSError):
        copy.parent.rmdir()


PendingTrimOutcome = Literal["finished", "rolled_back", "undone", "kept", "unresolved"]


@dataclass(frozen=True, slots=True)
class PendingTrimResolution:
    """How a receipt a stop left open was settled (0.8.64).

    Of a trim (:func:`resolve_pending_trim`):

    * ``finished``: the repaired bytes are at the name (the trim took it): the receipt is done.
    * ``rolled_back``: the trim is settled without it: the original is at its name
      (``original_at_name``: it never left, or it was put back now, from ``restored_from``), the
      file that was at the name when the swap moved it aside is back, or the swap at the name is
      another repair's.

    Of an Undo (:func:`resolve_pending_undo`):

    * ``undone``: the original is at its name (from ``restored_from`` when it was put back now).
    * ``kept``: the Undo is settled without it: the repair is in effect again.

    Of both, ``unresolved``: the evidence proves neither (another file holds the name, the file
    was moved away, its folder can't be reached, no copy of the original verifies). Nothing was
    changed; the receipt stays open.
    """

    outcome: PendingTrimOutcome
    message: str
    original_at_name: bool = False
    restored_from: str | None = None


def resolve_pending_trim(
    path: Path,
    *,
    operation_id: str,
    before_sha256: str,
    after_sha256: str,
    removed_offset: int | None,
    removed_data: bytes | None,
    backup_path: Path | None,
    put_back_from_copies: bool = False,
    swap_refused: bool = False,
    swap_owner: str | None = None,
) -> PendingTrimResolution:
    """Settle a trim whose receipt is still pending, from the receipt's evidence alone (0.8.64).

    A stop (a crash, a power cut, the process ended) between the pending receipt and its finish
    leaves the file in one of a few states, told apart only by the receipt's two SHA-256 values
    and the trim's own hidden names beside the file (the staged copy and the private
    ``.{operation}.frame-retired`` folder, both named by ``operation_id``):

    * the repaired bytes are at the name: the trim took it and is finished. The original it moved
      aside stays in the private folder until the finish is recorded (the receipt's completion
      deletes it): it is this receipt's proof that its swap took the name. When that folder does
      not hold the original and the journal says another repair made the same swap
      (``swap_owner``), the swap is that one's, and this trim is rolled back;
    * the original is at the name: the swap never moved it, or put it back; nothing changed;
    * the name is free and the private folder holds the file the swap moved aside: it goes back,
      never over a file (the swap frees the name only that way);
    * the name is free and the private folder is empty: the file was moved or removed since, so
      nothing is put there (unresolved), unless the owner asks for the original
      (``put_back_from_copies``, Undo): then it goes back from the verified backup, else rebuilt
      from the staged copy and the trimmed bytes, each proven by ``before_sha256``;
    * another file holds the name: unresolved, with the file the swap moved aside left in the
      private folder. With nothing there, the bytes prove neither that the trim took the name nor
      that it did not; only a swap this process saw refused (``swap_refused``: the trim raised
      before its file had the name) is rolled back, its backup kept;
    * the file's folder can't be reached (a NAS that is off looks like a free name): unresolved.

    The trim's own staged copy is deleted in every settled case. Nothing is ever written over a
    file, and no file is guessed to be the original.
    """

    source = path.expanduser().absolute()
    holder = retired_trim_folder(source, operation_id)
    retired = holder / "original"
    staged = staged_trim_path(source, operation_id)
    backup = None if backup_path is None else (backup_path, before_sha256)
    if not source.parent.is_dir():
        return _unreachable(source)
    current = _regular_sha256(source)
    retired_sha = _regular_sha256(retired)
    if current == after_sha256:
        if swap_owner is not None and retired_sha != before_sha256:
            kept = _tidy(staged, holder, retired, duplicate=False)
            return PendingTrimResolution(
                "rolled_back",
                "Another repair of this file made the change at the name; this one changed "
                "nothing." + kept,
            )
        # The original it moved aside stays until the finish is recorded (a stop in between must
        # still find this receipt's proof); the receipt's completion deletes it.
        kept = _tidy(staged, holder, None, duplicate=False)
        return PendingTrimResolution(
            "finished", "The repair had taken the name when it stopped; it is finished." + kept
        )
    if current == before_sha256:
        kept = _tidy(
            staged,
            holder,
            retired,
            duplicate=retired_sha == before_sha256,
            name=(source, before_sha256),
            backup=backup,
        )
        return PendingTrimResolution(
            "rolled_back",
            "The repair stopped before it changed the file; the original is at its name and "
            "nothing changed." + kept,
            original_at_name=True,
        )
    copies: list[tuple[str, Path | None, Callable[[], bytes | None]]] = [
        ("backup", backup_path, lambda: _proven_bytes(backup_path, before_sha256)),
        (
            "trimmed_bytes",
            staged,
            lambda: _rebuilt(staged, before_sha256, after_sha256, removed_offset, removed_data),
        ),
    ]
    blocked = _blocked_name(
        source,
        current,
        retired,
        retired_sha,
        proof=before_sha256,
        what="the original",
        action="the repair",
        put_back_from_copies=put_back_from_copies,
        swap_refused=swap_refused,
        backup_path=backup_path,
    )
    if blocked is not None:
        return blocked
    if current is not None or os.path.lexists(source):  # only a swap this process saw refused
        kept = _tidy(staged, holder, retired, duplicate=False)
        return PendingTrimResolution(
            "rolled_back",
            "The repair was refused before it took the name; the file there was left as it is."
            + kept,
        )
    if os.path.lexists(retired):
        failure = _put_moved_aside_back(retired, source)
        if failure is not None:
            return failure
        kept = _tidy(staged, holder, retired, duplicate=False)
        if _regular_sha256(source) == before_sha256:
            return PendingTrimResolution(
                "rolled_back",
                "The repair stopped with the original moved aside; it is back at its name and "
                "nothing changed." + kept,
                original_at_name=True,
                restored_from="private_folder",
            )
        return PendingTrimResolution(
            "rolled_back",
            "The repair stopped after it moved another program's file aside; that file is back "
            "at its name and the repair changed nothing." + kept,
        )
    restored = _put_back_copy(source, copies, before_sha256, f"{operation_id}-put-back")
    if isinstance(restored, PendingTrimResolution):
        return restored
    kept = _tidy(staged, holder, None, duplicate=False, name=(source, before_sha256), backup=backup)
    origin = (
        "from its verified backup"
        if restored == "backup"
        else "rebuilt from the staged copy and the trimmed bytes"
    )
    return PendingTrimResolution(
        "rolled_back",
        f"The repair stopped with the name free; the original is back {origin}, and nothing "
        "changed." + kept,
        original_at_name=True,
        restored_from=restored,
    )


def resolve_pending_undo(
    path: Path,
    *,
    operation_id: str,
    before_sha256: str,
    after_sha256: str,
    backup_path: Path | None,
    put_back_from_copies: bool = False,
    swap_refused: bool = False,
) -> PendingTrimResolution:
    """Settle an Undo whose swap began and did not finish (0.8.64), by the same rules:

    * the original is at the name: undone;
    * the repaired bytes are at the name: the swap never moved them, or put them back; the repair
      is in effect;
    * the name is free and the Undo's private folder holds the file it moved aside: it goes back
      (the repair is in effect again; the Undo can be asked again);
    * the name is free and that folder is empty: unresolved, unless the owner asks for the original
      (``put_back_from_copies``): from the verified backup, else the Undo's staged copy;
    * another file at the name, or a folder that can't be reached: unresolved, except for a swap
      this process saw refused (``swap_refused``): the repair's receipt stays in effect.
    """

    source = path.expanduser().absolute()
    token = undo_token(operation_id)
    holder = retired_trim_folder(source, token)
    retired = holder / "original"
    staged = restored_copy_path(source, token)
    backup = None if backup_path is None else (backup_path, before_sha256)
    if not source.parent.is_dir():
        return _unreachable(source)
    current = _regular_sha256(source)
    retired_sha = _regular_sha256(retired)
    if current == before_sha256:
        kept = _tidy(
            staged,
            holder,
            retired,
            duplicate=retired_sha == after_sha256,
            name=(source, before_sha256),
            backup=backup,
        )
        return PendingTrimResolution(
            "undone",
            "The original had its name when the Undo stopped; it is finished." + kept,
            original_at_name=True,
        )
    if current == after_sha256:
        kept = _tidy(
            staged,
            holder,
            retired,
            duplicate=retired_sha == after_sha256,
            name=(source, after_sha256),
            backup=backup,
        )
        return PendingTrimResolution(
            "kept", "The Undo stopped before it changed the file; the repair is in effect." + kept
        )
    blocked = _blocked_name(
        source,
        current,
        retired,
        retired_sha,
        proof=after_sha256,
        what="the repaired file",
        action="the Undo",
        put_back_from_copies=put_back_from_copies,
        swap_refused=swap_refused,
        backup_path=backup_path,
    )
    if blocked is not None:
        return blocked
    if current is not None or os.path.lexists(source):  # only a swap this process saw refused
        kept = _tidy(staged, holder, retired, duplicate=False)
        return PendingTrimResolution(
            "kept", "The Undo was refused; the file at the name was left as it is." + kept
        )
    if os.path.lexists(retired):
        failure = _put_moved_aside_back(retired, source)
        if failure is not None:
            return failure
        kept = _tidy(
            staged, holder, retired, duplicate=False, name=(source, after_sha256), backup=backup
        )
        return PendingTrimResolution(
            "kept",
            "The Undo stopped with the file moved aside; that file is back at its name." + kept,
        )
    restored = _put_back_copy(
        source,
        [
            ("backup", backup_path, lambda: _proven_bytes(backup_path, before_sha256)),
            ("staged_copy", staged, lambda: _proven_bytes(staged, before_sha256)),
        ],
        before_sha256,
        f"{operation_id}-put-back",
    )
    if isinstance(restored, PendingTrimResolution):
        return restored
    kept = _tidy(staged, holder, None, duplicate=False, name=(source, before_sha256), backup=backup)
    return PendingTrimResolution(
        "undone",
        "The Undo stopped with the name free; the original is back." + kept,
        original_at_name=True,
        restored_from=restored,
    )


def _unreachable(source: Path) -> PendingTrimResolution:
    return PendingTrimResolution(
        "unresolved",
        f"The file's folder can't be reached ({source.parent}); nothing was changed.",
    )


def _blocked_name(
    source: Path,
    current: str | None,
    retired: Path,
    retired_sha: str | None,
    *,
    proof: str,
    what: str,
    action: str,
    put_back_from_copies: bool,
    swap_refused: bool,
    backup_path: Path | None,
) -> PendingTrimResolution | None:
    """Why nothing can be settled while neither version is at the name, or None."""

    moved_aside = os.path.lexists(retired)
    if current is None and not os.path.lexists(source):
        if moved_aside or put_back_from_copies:
            return None
        return PendingTrimResolution(
            "unresolved",
            "The file is no longer at its name and the swap left nothing beside it, so it was "
            "moved or removed since. Nothing was put there; Undo puts the original back.",
        )
    if moved_aside:
        named = what if retired_sha == proof else "the file that was there"
        return PendingTrimResolution(
            "unresolved",
            f"Another file holds the name, and {named} is kept at {retired}. Move the file at "
            f"the name away, then Undo the repair again.",
        )
    if swap_refused:
        return None
    return PendingTrimResolution(
        "unresolved",
        "The file at the name is neither the original nor the repaired file, so whether "
        f"{action} finished can't be proven; nothing was changed."
        + ("" if backup_path is None else f" The original's backup is at {backup_path}."),
    )


def _put_moved_aside_back(retired: Path, source: Path) -> PendingTrimResolution | None:
    """What was at the name when a swap moved it aside goes back, whatever it is; None when it
    did."""

    try:
        _publish(retired, source)
    except Exception as error:
        return PendingTrimResolution(
            "unresolved",
            f"The file moved aside could not take its free name again ({error}); it is kept at "
            f"{retired}.",
        )
    return None


def _put_back_copy(
    source: Path,
    copies: list[tuple[str, Path | None, Callable[[], bytes | None]]],
    before_sha256: str,
    token: str,
) -> str | PendingTrimResolution:
    """The original goes back to its free name from the first of ``copies`` that proves: the
    copy's name, or why not."""

    proven = next(
        ((name, path, data) for name, path, read in copies if (data := read()) is not None), None
    )
    if proven is None:
        return PendingTrimResolution(
            "unresolved",
            "The name is free, but no copy of the original verifies; nothing was changed.",
        )
    chosen, copy, original = proven
    restoring = restored_copy_path(source, token)
    try:
        _write_verified(restoring, original, before_sha256)
        _publish(restoring, source)
    except Exception as error:
        return PendingTrimResolution(
            "unresolved",
            f"The original could not take its free name again ({error}). Its copy is kept at "
            f"{copy}.",
        )
    finally:
        restoring.unlink(missing_ok=True)
    if _regular_sha256(source) != before_sha256:
        return PendingTrimResolution(
            "unresolved",
            "The original was put back, but another file is at its name now; it was left as it is. "
            f"The copy that the original came from is kept at {copy}.",
        )
    return chosen


def _proven_bytes(path: Path | None, sha256: str) -> bytes | None:
    if path is None or _regular_sha256(path) != sha256:
        return None
    data = read_song_bytes(path)
    return data if hashlib.sha256(data).hexdigest() == sha256 else None


def _rebuilt(
    staged: Path,
    before_sha256: str,
    after_sha256: str,
    removed_offset: int | None,
    removed_data: bytes | None,
) -> bytes | None:
    repaired = _proven_bytes(staged, after_sha256)
    if repaired is None or removed_data is None or removed_offset is None:
        return None
    rebuilt = repaired[:removed_offset] + removed_data + repaired[removed_offset:]
    return rebuilt if hashlib.sha256(rebuilt).hexdigest() == before_sha256 else None


def _tidy(
    staged: Path,
    holder: Path,
    retired: Path | None,
    *,
    duplicate: bool,
    name: tuple[Path, str] | None = None,
    backup: tuple[Path, str] | None = None,
) -> str:
    """Delete the swap's staged copy and a moved-aside copy that is no longer needed
    (``duplicate``: proven, while the name holds the version the swap was about), and the
    private folder when empty. Returns the words for a copy that stays (``retired`` None: the
    moved-aside copy is left as it is, and not reported).

    ``name``: the song and the SHA-256 that make these copies extra ones. They go only as
    :func:`_let_go` allows. Without it no original depends on the staged copy."""

    extra = (staged, *([retired] if duplicate and retired is not None else []))
    if name is None:
        with suppress(OSError):
            staged.unlink(missing_ok=True)
    else:
        _let_go(extra, name, backup)
    kept = ""
    if retired is not None and os.path.lexists(retired):
        kept = f" A file the swap moved aside is kept at {retired}."
    if name is not None and os.path.lexists(staged):
        kept += f" The copy that BeatNeat prepared is kept at {staged}."
    with suppress(OSError):  # POSIX: the swap's hard-link check, when the stop came beside it
        (holder / "link-check").unlink(missing_ok=True)
    with suppress(OSError):
        holder.rmdir()
    return kept


class ProvenFile(tuple[int, int]):
    """A file whose bytes were proven (0.8.64): its size and modification time, the snapshot the
    Library knows a file by (it compares equal to that pair), and which file it was (``device``
    and ``file_id``). Another file can have the same size and time: each step that relies on the
    proof checks again that the name still holds this very file (:func:`still_proven`)."""

    device: int
    file_id: int

    def __new__(cls, found: os.stat_result) -> ProvenFile:
        proven = super().__new__(cls, (found.st_size, found.st_mtime_ns))
        proven.device = found.st_dev
        proven.file_id = found.st_ino
        return proven


def proven_identity(path: Path, sha256: str) -> ProvenFile | None:
    """The regular file at ``path`` whose bytes are ``sha256`` (0.8.64); None when it is another
    file, or changed while it was read.

    The bytes are read through one open file. Its identity (device, file number, size, time, a
    regular file and not a reparse point) must be the name's before the open and after the close,
    so a file put at the name before the open or after the read is never taken for the proven
    one. A file that can't be read now is no answer: the error is the caller's."""

    try:
        before = path.lstat()
        if not _plain_file(before):
            return None
        with _open_for_proof(path) as handle:
            opened = os.fstat(handle.fileno())
            digest = _sha256_of(handle)
        after = path.lstat()
    except FileNotFoundError:
        return None
    if not (_same_file(before, opened) and _same_file(opened, after)) or digest != sha256:
        return None
    return ProvenFile(after)


def still_proven(path: Path, proven: ProvenFile) -> bool:
    """Whether the name still holds the very file :func:`proven_identity` proved (0.8.64): the
    same device, file number, size and time, and a plain file. A name that can't be looked at now
    is no answer: the error is the caller's."""

    try:
        found = path.lstat()
    except FileNotFoundError:
        return False
    return _is_proven(found, proven)


def _is_proven(found: os.stat_result, proven: ProvenFile) -> bool:
    """One file as far as the drive can tell. Without a file number only the size and time are
    compared, so nothing is deleted on this answer alone (:func:`held_proof`)."""

    return _plain_file(found) and (
        found.st_dev,
        found.st_ino,
        found.st_size,
        found.st_mtime_ns,
    ) == (proven.device, proven.file_id, *proven)


class HoldNotProvenError(RuntimeError):
    """The drive gives no lasting file number, so holding a file proves nothing about its name."""


@contextmanager
def held_proof(
    path: Path, sha256: str, expected: ProvenFile | None = None
) -> Iterator[ProvenFile | None]:
    """Prove the file at ``path`` and keep it as it is while the caller relies on it (0.8.64: the
    release of the last full copy of an original).

    On Windows the file stays open until the block ends, so that no other program can write,
    rename, replace or delete it. Its bytes are read through that handle, and the name must hold
    that very file. Other systems can't refuse such changes (``files_can_be_held``): a caller that
    relies on the hold checks that first. Without a lasting file number a hold proves nothing on
    Windows either, because a program on the server is never asked: ``HoldNotProvenError``.

    Yields the proof; None when the name holds another file (other bytes, not ``expected``, a link)
    or none at all. A file another program is writing now, or that can't be read now, raises."""

    try:
        before = path.lstat()
    except FileNotFoundError:
        yield None
        return
    if not _plain_file(before):
        yield None
        return
    try:
        descriptor = open_denying_changes(path)
    except FileNotFoundError:
        yield None
        return
    try:
        stream = os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)  # the stream never took it: the file must not stay held
        raise
    with stream as handle:
        held = exact_files.Opened(handle.fileno())
        opened = held.info
        digest = _sha256_of(handle)
        proven = ProvenFile(opened)
        if (
            digest != sha256
            or not _same_file(before, opened)
            or not still_proven(path, proven)
            or (expected is not None and not _is_proven(opened, expected))
        ):
            yield None
            return
        if not held.at(path):
            raise HoldNotProvenError(f"This drive can't prove that {path.name} stays unchanged.")
        yield proven


@contextmanager
def _open_for_proof(path: Path) -> Iterator[IO[bytes]]:
    with path.open("rb") as handle:
        yield handle


@read_slot()
def _sha256_of(handle: IO[bytes]) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1 << 20), b""):
        digest.update(chunk)
    return digest.hexdigest()


_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _plain_file(found: os.stat_result) -> bool:
    """A regular file that is no link and no other reparse point."""

    return (
        stat.S_ISREG(found.st_mode) and not getattr(found, "st_file_attributes", 0) & _REPARSE_POINT
    )


def _same_file(first: os.stat_result, second: os.stat_result) -> bool:
    """One file, unchanged: the same device and file number (where the system gives them), size
    and modification time, still a plain file (as the audit compares its open file)."""

    return _plain_file(second) and (
        first.st_dev,
        first.st_ino,
        first.st_size,
        first.st_mtime_ns,
    ) == (second.st_dev, second.st_ino, second.st_size, second.st_mtime_ns)


def release_moved_aside(
    source: Path, operation_id: str, before_sha256: str, *, keep: ProvenFile | None = None
) -> bool:
    """Delete the original a finished trim moved aside, and its private folder (0.8.64): once its
    receipt is finished it is a copy the receipt no longer needs.

    * True when the original is gone: deleted now, or found missing.
    * False when another file has its name (other bytes, a link or a folder): it is left as it is.
      Its bytes are read through one open file, and each attempt to delete it first checks that
      the name still holds that very file, so another file put there meanwhile is never deleted.
      ``keep``: the song that makes this copy an extra one. Reading the copy takes time, so right
      before each attempt that very song must still be at its name, too.
    * A look at the name, a read or a deletion that fails now raises (a sharing violation after
      short retries): the caller keeps the cleanup owed.

    Once the original is gone the empty folder goes too, when it can: a folder that holds a file of
    another program's, or that can't be removed now, stays without keeping the receipt open."""

    holder = retired_trim_folder(source.expanduser().absolute(), operation_id)
    retired = holder / "original"
    try:
        os.lstat(retired)
    except FileNotFoundError:
        pass  # gone already
    else:
        proven = proven_identity(retired, before_sha256)
        if proven is None or not _delete_with_retry(
            retired, proven, still=lambda: keep is None or still_proven(source, keep)
        ):
            return False
    with suppress(OSError):
        holder.rmdir()
    return True


def _regular_sha256(path: Path) -> str | None:
    """The SHA-256 of the regular file at ``path``; None when there is none (or a link)."""

    try:
        found = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(found.st_mode):
        return None
    return _sha256(path)


def _sha256(path: Path) -> str:
    return hashlib.sha256(read_song_bytes(path)).hexdigest()


@changes_files
def _rename_with_retry(source: Path, destination: Path) -> None:
    """``os.rename`` to a new name with short retries for transient SMB/antivirus sharing
    violations."""

    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.rename(source, destination)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.25 * (attempt + 1))


@changes_files
def _delete_with_retry(
    path: Path, proven: ProvenFile, *, still: Callable[[], bool] = lambda: True
) -> bool:
    """Delete ``path``, with short retries for a transient SMB/antivirus sharing violation (0.8.64).
    True when it is gone (a file already gone counts); the last error is raised. Each attempt first
    checks that the name still holds that very file, and ``still``: whatever makes it an extra
    copy. False when one of them fails (the file is left as it is)."""

    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            if not (proven.file_id and _is_proven(os.lstat(path), proven) and still()):
                return False
            path.unlink()
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.25 * (attempt + 1))
    return False  # not reached: the last attempt returns or raises
