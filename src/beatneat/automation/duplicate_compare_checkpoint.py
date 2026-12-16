"""A paused Duplicates comparison, kept so Continue picks up at the next group (0.8.61).

A whole-library comparison must resume from the last completed group.
Until 0.8.61 a comparison of the whole library was one pass whose
groups went to a temporary file that was deleted when the pass ended early. A Stop, a closed window
or a restart lost all of it, and the next Compare began at the first group again.

Every long job has Start, Pause, Continue and Cancel. For the comparison:

* **The checkpoint.** The groups are written to ``duplicate-patterns-v1.partial`` in the cache
  folder, beside the saved comparison. After every ``BATCH_GROUPS`` look-alike groups (or
  ``BATCH_SECONDS``) a line is added to ``duplicate-patterns-v1.checkpoint``:

  - how many groups are done and where the partial file ends;
  - the counts so far;
  - the album groups held for the whole-album rules (by their place in the comparison);
  - what was measured from files since the last line: file checks, integrity verdicts and codec
    answers, also in a read-only window that stores none of them in the database.

  Its first line says what the comparison is keyed to: the database, the inventory and
  identification counters, the write journal, the comparison settings, the pairs kept apart and
  the app version (``ComparisonKeys``).
* **Pause** holds after the group being compared: a checkpoint at that boundary, then the
  comparison's workers end and it returns. Closing the window pauses it the same way. A crash or a
  power cut leaves the last checkpoint, at most ``BATCH_GROUPS`` groups back.
* **Continue** checks the keys (``ComparisonCheckpoint.status``), indexes the partial file up to
  the checkpoint, takes back the counts and the measurements, decides the held album groups' look-
  alike groups again from what was measured (no file is read again), and compares from the next
  group. The result is the one an uninterrupted comparison gives. An audio-quality analysis while
  paused does not stop it continuing: the result is then marked as changed during the comparison,
  as 0.8.60 marks a comparison another process wrote during.
* **Cancel** discards the partial file and the checkpoint; the saved comparison stays.
* **One at a time.** A comparison holds ``duplicate-patterns-v1.running`` (its heartbeat every few
  seconds) while it runs, so the automation server and a window never write one partial file at
  once. ``duplicate-patterns-v1.control`` carries a Pause or Cancel asked by another process.

**Controls from another process (0.8.62).** Each comparison has its own identity, written in its
lock when it starts. A Pause or Cancel asked by another process is bound to the identity of the
comparison it found running, so a new comparison never clears a request made for it while it was
starting, and a request left for an earlier comparison never reaches a later one. Every reading
and writing of the control file happens under a small lock of its own
(``duplicate-patterns-v1.control.lock``), and so does the comparison's decision to complete,
pause or cancel: a request is either honoured or answered with what really happened
(``ComparisonCheckpoint.control``):

- ``requested``: the comparison holds (Pause) or ends (Cancel) after the groups it is comparing.
  A Pause asked during its last group is honoured too: it pauses with every group compared.
- ``already_cancelling``: a Cancel is on its way, so a Pause does not replace it (Cancel wins
  until the comparison ends; a Cancel that reaches a comparison writing its pause discards it).
- ``already_completed``: too late, the comparison had compared every group and is saving.
- ``cancelled``: no comparison was running, and the paused one's progress was discarded.
- ``already_finished``: no comparison was running (and none was paused, for a Cancel).

**A Cancel that is never lost (0.8.64, T1017f).** The window's Cancel is first written as a small
file of its own in ``duplicate-patterns-v1.intents``, naming the comparison and its exact pause or
segment, before the window waits for the control lock. Every later look at the comparison
honours the Cancels left there, in the order they were asked: a Continue or a new comparison as it
starts, a segment as it ends, a status read, another control. One that names the pause (or the
segment) the checkpoint still ends with discards it; any other is answered ``continued`` or
``replaced`` and goes. A Cancel accepted by a segment that then ended without applying it (the
process stopped) is honoured the same way when its lock is found stale. A Cancel the files can't
be removed for yet stays, and the status says why the comparison can't continue meanwhile.

**Removal is all or nothing.** The checkpoint (the index) goes first and the partial file after
it; when the partial file is refused, the checkpoint is put back, so a refusal never leaves a
checkpoint without its partial file. The status offers Continue only while both files are there
and readable.

**One reader.** The status, a control and a Continue read the checkpoint's lines the same way, up
to the first line that is cut short or doesn't parse. A Continue keeps a copy of anything after
that line beside the checkpoint (``.torn``) and cuts it off before it adds its own lines.

Only the cache folder is written; no media file and no database row.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Final, Literal, cast
from uuid import uuid4

from beatneat import __version__
from beatneat.application.duplicate_copies import HashBudget, run_audit
from beatneat.application.job_progress import percent_of
from beatneat.automation.duplicate_pattern_snapshot import ComparisonIndex
from beatneat.domain import duplicate_albums as albums

if TYPE_CHECKING:
    from beatneat.application.duplicate_copies import (
        CopyRow,
        DuplicateCopiesAuditor,
        GroupItem,
        Summary,
    )
    from beatneat.application.file_checks import FileCheckMemory

CHECKPOINT_VERSION: Final = 1
PARTIAL_NAME: Final = "duplicate-patterns-v1.partial"
JOURNAL_NAME: Final = "duplicate-patterns-v1.checkpoint"
RUNNING_NAME: Final = "duplicate-patterns-v1.running"
CONTROL_NAME: Final = "duplicate-patterns-v1.control"
# 0.8.64 (T1017f): the window's Cancels, one small file each, until they are honoured.
INTENTS_NAME: Final = "duplicate-patterns-v1.intents"
# 0.8.64 (T1017f): what followed the checkpoint's last whole line, kept beside it.
TORN_NAME: Final = JOURNAL_NAME + ".torn"
# 0.8.64 (T1017g): the checkpoint while its removal waits for the partial file to go.
DISCARDING_NAME: Final = JOURNAL_NAME + ".discarding"
_STILL_IN_USE: Final = (
    "The paused comparison is still in use (the comparison is running in the automation server "
    "or another window)."
)
_PARTLY_REMOVED: Final = (
    "The paused comparison's checkpoint was removed, but another program holds its partial "
    "file, so it could not be removed yet. It can't be continued; Cancel again in a moment to "
    "finish."
)
_NOT_REMOVED: Final = (
    "The paused comparison's files could not be removed just now ({reason}), so it stays as it "
    "was. Try Cancel again in a moment."
)
_UNREADABLE_CANCEL: Final = (
    "The kept Cancel could not be read just now (another program held its file for a moment)."
)
# A checkpoint after this many look-alike groups or seconds, whichever comes first.
BATCH_GROUPS: Final = 25
BATCH_SECONDS: Final = 2.0
# The checkpoint and the partial file reach the disk at least this often (a power cut).
SYNC_SECONDS: Final = 10.0
# A running comparison touches its lock this often; a lock older than the stale age is a
# comparison that ended without releasing it (a crash).
HEARTBEAT_SECONDS: Final = 5.0
RUNNING_STALE_SECONDS: Final = 30.0
# How often a running comparison looks for a Pause or Cancel another process asked for.
CONTROL_POLL_SECONDS: Final = 0.5
# 0.8.62: the control file's own lock. It is held for a few milliseconds; one older than the
# stale age was left by a process that ended while holding it, and is broken. A request waits
# at most ``CONTROL_LOCK_WAIT_SECONDS`` for it.
CONTROL_LOCK_NAME: Final = "duplicate-patterns-v1.control.lock"
CONTROL_LOCK_STALE_SECONDS: Final = 10.0
CONTROL_LOCK_WAIT_SECONDS: Final = 10.0
CONTROL_LOCK_BUSY: Final = (
    "The duplicates comparison is busy answering another request. Try again in a moment."
)
# How long one wait for the control lock lasts (tests replace the wait itself).
_LOCK_RETRY_SECONDS: Final = 0.005
_lock_wait: Callable[[float], None] = time.sleep
# The clock the wait's deadline is measured on (tests replace it).
_lock_clock: Callable[[], float] = time.monotonic
# 0.8.64 (T1017e): removing the checkpoint waits out a handle a status read holds open.
_REMOVE_ATTEMPTS: Final = 20
_REMOVE_PAUSE_SECONDS: Final = 0.05
_remove_wait: Callable[[float], None] = time.sleep
# 0.8.64 (T1017f): a status read finishes what was accepted only when the control lock is free
# within this long (it never waits the full ``CONTROL_LOCK_WAIT_SECONDS``).
RECONCILE_WAIT_SECONDS: Final = 0.5
# An answer to a window's Cancel nobody collected (the window closed) is kept this long.
_ANSWER_KEEP_SECONDS: Final = 24 * 3600.0
# How long withdrawing a Cancel waits for one being honoured right then, and its wait.
_WITHDRAW_SECONDS: Final = 1.0
_intent_wait: Callable[[float], None] = time.sleep

type Decision = Literal["completed", "paused", "cancelled"]
# What a Pause or Cancel asked by another process did (``ComparisonCheckpoint.control``), and
# why, in the words of the answer's ``message`` (the public ``outcome`` drops the prefix).
CONTROL_MESSAGES: Final[Mapping[str, str]] = {
    "pause_requested": (
        "Pause was asked for. The comparison holds after the groups it is comparing and keeps "
        "its progress for Continue."
    ),
    "cancel_requested": (
        "Cancel was asked for. The comparison ends after the groups it is comparing and its "
        "progress is discarded. The saved comparison stays."
    ),
    "cancelled": "The paused comparison's progress was discarded. The saved comparison stays.",
    "already_cancelling": (
        "Cancel was already asked for, so the comparison is not paused. It ends after the groups "
        "it is comparing and its progress is discarded."
    ),
    "pause_already_completed": (
        "Too late to pause: the comparison had already compared every group, so it completed."
    ),
    "cancel_already_completed": (
        "Too late to cancel: the comparison had already compared every group, so it completed "
        "and nothing was cancelled."
    ),
    "pause_already_finished": "No comparison is running, so there was nothing to pause.",
    "cancel_already_finished": (
        "No comparison is running or paused, so there was nothing to cancel."
    ),
    # 0.8.64 (T1017c): the request named the comparison it was about (``checkpoint_id``).
    "pause_replaced": (
        "The comparison you asked to pause has ended and another one took its place, so nothing "
        "was paused."
    ),
    "cancel_replaced": (
        "The comparison you asked to cancel has ended and another one took its place, so nothing "
        "was cancelled."
    ),
    # 0.8.64 (T1017e): the request named a pause (its receipt) or a segment, and the comparison
    # went on since in a newer segment.
    "pause_continued": (
        "The comparison you asked to pause went on since (in the automation server or another "
        "window), so nothing was paused."
    ),
    "cancel_continued": (
        "The comparison you asked to cancel went on since (in the automation server or another "
        "window), so nothing was cancelled."
    ),
    # 0.8.64 (T1017f): the window that asked took its Cancel back (it was not confirmed in time).
    "cancel_withdrawn": (
        "The Cancel was taken back by the window that asked for it, so nothing was cancelled."
    ),
}


def control_answer(outcome: str) -> tuple[str, str]:
    """The public ``outcome`` of a control and its ``message`` (``CONTROL_MESSAGES``)."""

    public = outcome.split("_", 1)[1] if outcome.startswith(("pause_", "cancel_")) else outcome
    return public, CONTROL_MESSAGES[outcome]


# Why a paused comparison can't continue, in the words the window, the API and Help use.
CANNOT_CONTINUE: Final[Mapping[str, str]] = {
    "version_changed": (
        "BeatNeat was updated since the comparison paused, so it compares groups in another "
        "way now."
    ),
    "other_database": "The paused comparison belongs to another library database.",
    "settings_changed": (
        "The comparison settings changed since it started (Settings > Duplicates), so the groups "
        "compared so far were ranked another way."
    ),
    "saved_pairs_changed": (
        "The pairs kept apart with Not duplicates changed since the comparison started."
    ),
    "library_changed": (
        "The library changed since the comparison started (a scan, a tag write, a removal, a "
        "restore or new identifications), so the groups compared so far may not match it now."
    ),
    "no_change_counters": (
        "This library database can't tell whether the library changed since the comparison started."
    ),
    "unreadable": "The paused comparison's saved progress could not be read.",
    # 0.8.64 (T1017f): one of its two files is missing or can't be opened.
    "incomplete": "Part of the paused comparison's saved progress is missing or can't be opened.",
    # 0.8.64 (T1017f): a Cancel was accepted, and its files were still in use.
    "cancelling": (
        "Cancel was asked for this comparison. Its progress is discarded as soon as its files "
        "are no longer in use."
    ),
}


class ComparisonPaused(Exception):
    """Raised at a group boundary when the comparison holds (Pause, closing, ``max_groups``)."""

    def __init__(self, done: int) -> None:
        super().__init__(f"The comparison paused after {done:,} groups.")
        self.done = done


class ComparisonCancelled(Exception):
    """Raised at a group boundary when another process asked to cancel the comparison."""


class CheckpointMismatch(ValueError):
    """The paused comparison's groups do not match the library read to continue it."""


def _refusal(exc: OSError) -> ValueError:
    """A removal refused: by another handle (Windows' sharing refusal, "still in use") or by
    any other error (a network share's), said as such (0.8.64, T1017h)."""

    if isinstance(exc, PermissionError):
        return ValueError(_STILL_IN_USE)
    reason = exc.strerror or type(exc).__name__
    return ValueError(_NOT_REMOVED.format(reason=reason))


class CancelTakenBack(Exception):
    """0.8.64 (T1017g): a window's Cancel taken back before it was kept (``record_intent``'s
    ``still_wanted``): nothing was written."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _line(document: Mapping[str, Any]) -> bytes:
    return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


@dataclass(frozen=True, slots=True)
class ComparisonKeys:
    """What a comparison's groups depend on, each as a digest (``DuplicateCopyOperations``).

    ``generation`` is the saved comparison's own generation (it goes stale when it changes);
    ``library`` covers the inventory and identification counters and the write journal;
    ``quality`` the audio-quality counter (an analysis meanwhile marks the result as changed but
    does not stop a Continue); ``settings`` the comparison settings; ``pairs`` the pairs kept
    apart. ``stable`` is False when the database has no change counters."""

    generation: str
    database: str
    library: str
    quality: str
    settings: str
    pairs: str
    stable: bool = True

    def document(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_document(cls, value: object) -> ComparisonKeys | None:
        if not isinstance(value, Mapping):
            return None
        try:
            return cls(
                generation=str(value["generation"]),
                database=str(value["database"]),
                library=str(value["library"]),
                quality=str(value["quality"]),
                settings=str(value["settings"]),
                pairs=str(value["pairs"]),
                stable=bool(value.get("stable", True)),
            )
        except KeyError:
            return None


def cannot_continue(start: Mapping[str, Any], now: ComparisonKeys | None) -> str | None:
    """Why the comparison that started with ``start`` (its first checkpoint line) can't continue
    with the library as it is now (``now``), as a ``CANNOT_CONTINUE`` key; None: it can."""

    if start.get("version") != CHECKPOINT_VERSION or start.get("app") != __version__:
        return "version_changed"
    then = ComparisonKeys.from_document(start.get("keys"))
    if then is None:
        return "unreadable"
    if now is None or not now.stable or not then.stable:
        return "no_change_counters"
    if then.database != now.database:
        return "other_database"
    if then.settings != now.settings:
        return "settings_changed"
    if then.pairs != now.pairs:
        return "saved_pairs_changed"
    if then.library != now.library:
        return "library_changed"
    return None


@dataclass(slots=True)
class CheckpointState:
    """A paused (or interrupted) comparison as its checkpoint holds it."""

    start: dict[str, Any]
    done: int = 0
    bytes: int = 0
    summary: dict[str, Any] = field(default_factory=dict)
    held: list[int] = field(default_factory=list)
    over_budget: set[str] = field(default_factory=set)
    measured: list[list[Any]] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    counters: dict[str, Any] = field(default_factory=dict)
    seconds: float = 0.0
    paused_at: str | None = None
    segments: int = 1
    # 0.8.64 (T1017f): where the checkpoint's last whole line ends (bytes after it are torn).
    end: int = 0

    @property
    def keys(self) -> ComparisonKeys | None:
        return ComparisonKeys.from_document(self.start.get("keys"))

    @property
    def total(self) -> int:
        return int(self.start.get("clusters_total") or 0)


def _parsed(raw: bytes) -> dict[str, Any] | None:
    try:
        found = json.loads(raw)
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def _lines(stream: BinaryIO, offset: int = 0) -> Iterator[tuple[dict[str, Any], bytes, int]]:
    """The checkpoint's whole lines from ``offset`` (a line's start), in order, each with where
    ends, up to the first one that is cut short or does not parse: a line a crash
    cut short ends the checkpoint there.

    0.8.64 (T1017f): the one reader of the checkpoint. The replay (``load``), the status and a
    control stop at the same line; the status read from the end skipped a torn line written
    over by a later segment, and counted groups a Continue then compared again."""

    stream.seek(offset)
    position = offset
    for raw in stream:
        if not raw.endswith(b"\n"):
            return
        record = _parsed(raw)
        if record is None:
            return
        position += len(raw)
        yield record, raw, position


def _records(path: Path) -> Iterator[dict[str, Any]]:
    """The checkpoint's whole lines, in order (``_lines``)."""

    with path.open("rb") as stream:
        for record, _raw, _end in _lines(stream):
            yield record


def _digest(raw: bytes) -> bytes:
    return hashlib.blake2b(raw, digest_size=16).digest()


@dataclass(slots=True)
class _Scan:
    """What a status read of one checkpoint file found, to read only what was added since (the
    lines between its first and last hold the measurements)."""

    device: int
    inode: int
    first_raw: bytes
    first: dict[str, Any] | None
    last: dict[str, Any] | None
    last_digest: bytes
    last_start: int
    end: int


_SCANS: dict[str, _Scan] = {}
_SCANS_LOCK = threading.Lock()


def _ends(path: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The checkpoint's first line and its last whole line, as the replay reads them (``_lines``).

    The lines read before are not read again while the file only grew: the same file (device and
    file number), the same first line, and the same last line where it ended."""

    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        first_raw = stream.readline()
        key = str(path)
        with _SCANS_LOCK:
            known = _SCANS.get(key)
        first: dict[str, Any] | None = None
        last: dict[str, Any] | None = None
        last_start = end = 0
        if (
            known is not None
            and known.device == info.st_dev
            and known.inode == info.st_ino
            and known.first_raw == first_raw
            and info.st_size >= known.end
        ):
            stream.seek(known.last_start)
            if _digest(stream.read(known.end - known.last_start)) == known.last_digest:
                first, last = known.first, known.last
                last_start, end = known.last_start, known.end
        digest = b"" if known is None or last is None else known.last_digest
        for record, raw, stop in _lines(stream, end):
            if first is None:
                first = record
            last, digest, last_start, end = record, _digest(raw), stop - len(raw), stop
        with _SCANS_LOCK:
            _SCANS[key] = _Scan(
                info.st_dev, info.st_ino, first_raw, first, last, digest, last_start, end
            )
        return first, last


def _checkpoint_id(start: Mapping[str, Any] | None) -> str | None:
    """Which comparison a checkpoint belongs to: the id its first line names (0.8.64, T1017c),
    or, written before it had one, when it started (None: no first line)."""

    if start is None or start.get("kind") != "start":
        return None
    named = start.get("checkpoint_id") or start.get("started_at")
    return str(named) if named else None


def _segment_of(record: Mapping[str, Any] | None) -> str | None:
    """The segment that wrote ``record`` (its nonce; None: written before 0.8.64, T1017e)."""

    named = (record or {}).get("segment")
    return named if isinstance(named, str) and named else None


def _receipt_matches(
    last: Mapping[str, Any] | None, segment: str | None, groups_done: int | None
) -> bool:
    """The checkpoint still ends with the pause a receipt names: the same segment wrote its last
    line, with the same groups done (0.8.64, T1017e)."""

    if last is None or _segment_of(last) != segment:
        return False
    return groups_done is None or int(last.get("done") or 0) == groups_done


def _target(
    first: Mapping[str, Any] | None,
    last: Mapping[str, Any] | None,
    checkpoint_id: str | None,
    segment: str | None,
) -> str | None:
    """The comparison a control is about: the one it names, else the checkpoint's when the
    segment it names began the comparison or wrote its last line (0.8.64, T1017f: the window's
    automatic Continue of a pause it never saw named no comparison, and its Cancel answered
    ``replaced``).

    0.8.64 (T1017g): the segment named decides first, when it began the comparison or wrote its
    last line: a segment works on one comparison, so a Cancel naming it is about that one, also
    when the window named the pause it knew before (the server had started over since)."""

    if first is None:
        return checkpoint_id
    if segment is not None and segment in {_segment_of(first), _segment_of(last)}:
        return _checkpoint_id(first)  # the segment began this comparison or wrote its last line
    if checkpoint_id is not None:
        return checkpoint_id
    if segment is None and _segment_of(first) is None:
        return _checkpoint_id(first)  # a pause written before 0.8.64 (its lines name no segment)
    return None


def _verdict(
    first: Mapping[str, Any] | None,
    last: Mapping[str, Any] | None,
    target: str | None,
    segment: str | None,
    groups_done: int | None,
    *,
    exact: bool,
) -> str | None:
    """With no segment running, why a control naming ``target`` (and a receipt, ``exact``) leaves
    the checkpoint (``already_finished``, ``replaced``, ``continued``); None: it names it."""

    if first is None:
        return "already_finished"
    if target is None or _checkpoint_id(first) != target:
        return "replaced"
    if exact and not _receipt_matches(last, segment, groups_done):
        return "continued"
    return None


# 0.8.64 (T1017f): a window's Cancel kept until honoured: its id (when it was asked, then a nonce).
_INTENT: Final = re.compile(r"\d{20}-[0-9a-f]{12}")


def _check_intent(intent: str) -> None:
    if not isinstance(intent, str) or not _INTENT.fullmatch(intent):
        raise ValueError("Unknown Cancel: its id is not one this app writes.")


def _intent_fields(
    document: Mapping[str, Any] | None,
) -> tuple[str | None, str | None, int | None]:
    """The comparison, segment and groups done a kept Cancel names (None: not named)."""

    found = document or {}
    named, segment, done = (
        found.get("checkpoint_id"),
        found.get("segment"),
        found.get("groups_done"),
    )
    return (
        named if isinstance(named, str) and named else None,
        segment if isinstance(segment, str) and segment else None,
        done if isinstance(done, int) and not isinstance(done, bool) else None,
    )


class _ReplayBudget(HashBudget):
    """The hashing budget of a held group's replay: the files the first pass left over budget
    stay over it; the others are read from what the checkpoint measured, at no cost."""

    def __init__(self, refused: set[str]) -> None:
        super().__init__(0)
        self._refused = refused

    def take(self, size: int, path: str | None = None) -> bool:
        del size
        return path is None or albums.path_key(path) not in self._refused


class ComparisonCheckpoint:
    """The checkpoint files of the comparison saved in ``directory`` (the cache folder)."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.partial_path = directory / PARTIAL_NAME
        self.journal_path = directory / JOURNAL_NAME
        self.running_path = directory / RUNNING_NAME
        self.control_path = directory / CONTROL_NAME
        self.control_lock_path = directory / CONTROL_LOCK_NAME
        self._beat: threading.Event | None = None
        # 0.8.62: this process's comparison (while it holds the lock): its identity.
        self.identity: str | None = None
        # 0.8.64 (T1017d): which comparison this process's segment works on (its checkpoint's
        # id), once it knows (``bind``): a request that names another one is not its own.
        self.segment_checkpoint: str | None = None
        # 0.8.64 (T1017g): this process's own Cancel whose discard was refused (its files in
        # use): ``release`` keeps it waiting (``cancel_once_free``).
        self._cancel_waits = False
        # How many removals here took progress away (a read that discarded says so).
        self._discards = 0

    # ---- reading ---------------------------------------------------------------------------

    def exists(self) -> bool:
        return self.journal_path.is_file()

    def load(self) -> CheckpointState | None:
        """Every line of the checkpoint, folded (None: none, or not readable)."""

        try:
            with self.journal_path.open("rb") as stream:
                return self._fold(_lines(stream))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def _fold(lines: Iterator[tuple[dict[str, Any], bytes, int]]) -> CheckpointState | None:
        found = next(lines, None)
        if found is None or found[0].get("kind") != "start":
            return None
        state = CheckpointState(start=found[0], end=found[2])
        for record, _raw, end in lines:
            state.end = end
            kind = record.get("kind")
            if kind == "batch":
                state.done = int(record["done"])
                state.bytes = int(record["bytes"])
                state.summary = dict(record["summary"])
                state.held.extend(int(position) for position in record.get("held") or ())
                state.over_budget.update(str(key) for key in record.get("over_budget") or ())
                state.measured.extend(record.get("measured") or ())
                state.checks.extend(record.get("checks") or ())
                state.counters = dict(record.get("counters") or {})
                state.seconds = float(record.get("seconds") or 0.0)
                state.paused_at = None
            elif kind == "paused":
                state.paused_at = str(record.get("at") or "") or None
            elif kind == "segment":
                state.segments += 1
        return state

    def status(self, keys: ComparisonKeys | None) -> dict[str, Any]:
        """The paused comparison in words and counts (read-only; reads only the lines added to
        the checkpoint since this process last read it): ``exists``, ``groups_done`` of
        ``groups_total`` (``percent``), ``paused`` (held by a Pause) or ``interrupted`` (the app
        or the server stopped first), ``can_continue`` and, when it can't, ``cannot_continue``
        with the ``reason``.

        0.8.64 (T1017f): Continue is offered only while the partial file is there and opens
        (``incomplete``), and while no accepted Cancel waits to discard it (``cancelling``)."""

        # This process's own comparison (it holds the lock) is not "another one running".
        running = self._beat is None and self.running()
        if not self.exists():
            return {"exists": False, "running": running, "can_continue": False}
        try:
            first, last = _ends(self.journal_path)
        except OSError:
            first, last = None, None
        if first is None or first.get("kind") != "start":
            return self._status_document({}, None, running=running, problem="unreadable", keys=keys)
        return self._status_document(first, last, running=running, problem=None, keys=keys)

    def _status_document(
        self,
        first: Mapping[str, Any],
        last: Mapping[str, Any] | None,
        *,
        running: bool,
        problem: str | None,
        keys: ComparisonKeys | None,
    ) -> dict[str, Any]:
        done = int((last or {}).get("done") or 0)
        total = int(first.get("clusters_total") or 0)
        paused = last is not None and last.get("kind") == "paused"
        mismatch = (
            (last or {}).get("cannot_continue") if (last or {}).get("kind") == "mismatch" else None
        )
        code = problem or (str(mismatch) if mismatch in CANNOT_CONTINUE else None)
        code = code or cannot_continue(first, keys)
        if code is None and not running:
            if not self._partial_opens():
                code = "incomplete"
            elif self._cancel_waiting(first, last):
                code = "cancelling"
        started = ComparisonKeys.from_document(first.get("keys"))
        changed = bool(
            started is not None and keys is not None and started.generation != keys.generation
        )
        return {
            "exists": True,
            "running": running,
            "paused": paused and not running,
            "interrupted": not paused and not running,
            "groups_done": done,
            "groups_total": total,
            "percent": percent_of(done, total),
            "started_at": first.get("started_at"),
            # 0.8.64 (T1017c): which comparison this is (each segment of it says the same).
            "checkpoint_id": _checkpoint_id(first) if first else None,
            # 0.8.64 (T1017e): the segment that wrote its last line; with ``checkpoint_id`` and
            # ``groups_done``, the receipt of the pause (or of the progress left) shown.
            "segment_id": _segment_of(last),
            "paused_at": (last or {}).get("at") if paused else None,
            "active_seconds": float((last or {}).get("seconds") or 0.0),
            "can_continue": code is None and not running,
            "cannot_continue": code,
            "reason": None if code is None else CANNOT_CONTINUE[code],
            # 0.8.60: the library changed since the comparison started (an audio-quality
            # analysis): a Continue finishes it marked as changed during the comparison.
            "changed_while_comparing": changed and code is None,
        }

    def _partial_opens(self) -> bool:
        """The partial file is there and can be opened (0.8.64, T1017f)."""

        try:
            with self.partial_path.open("rb"):
                return True
        except OSError:
            return False

    # ---- discarding --------------------------------------------------------------------------

    def discard(self) -> bool:
        """Cancel: the partial file and the checkpoint go (True when there was one). Raises
        ``ValueError`` while another process still writes them; then both stay."""

        found = self.exists() or self.partial_path.exists()
        self._remove_checkpoint_files()
        return found

    def _remove_checkpoint_files(self) -> None:
        """0.8.64 (T1017e): Windows refuses to remove a file another handle has open, also a
        status read's for a moment (the window's, the automation server's): it is tried again
        for a short while before it is refused.

        0.8.64 (T1017f): all or nothing. The checkpoint (the index) goes first; when the partial
        file is then refused, the checkpoint is put back as it was, so a refusal never leaves a
        checkpoint pointing at a partial file that is gone (its status offered Continue).

        0.8.64 (T1017g): the checkpoint is moved aside (``DISCARDING_NAME``), not deleted, until
        the partial file is gone; a refusal moves it back. When even that fails, the answer says
        the checkpoint went (never "still in use" with it gone), and the next Cancel finishes."""

        aside = self.directory / DISCARDING_NAME
        moved = self._move_aside(aside)
        had_partial = self.partial_path.exists()
        try:
            self._unlink_retrying(self.partial_path)
        except ValueError:
            if moved:
                self._move_back(aside)
            raise
        with suppress(OSError):
            aside.unlink(missing_ok=True)
        with suppress(OSError):
            (self.directory / TORN_NAME).unlink(missing_ok=True)
        if moved or had_partial:
            self._discards += 1

    def _move_aside(self, aside: Path) -> bool:
        """The checkpoint to ``aside`` (True: there was one), tried again while it is refused.
        A hard link and then the removal of its name, so a handle that refuses the removal
        refuses this too; a plain rename where the folder has no hard links."""

        if not self.journal_path.exists():
            with suppress(OSError):
                aside.unlink(missing_ok=True)  # a removal a stopped process left half done
            return False
        with suppress(OSError):
            aside.unlink(missing_ok=True)
        try:
            os.link(self.journal_path, aside)
        except OSError:
            # 0.8.64 (T1017h): any error is a refusal (a network share's I/O error too), so the
            # Cancel waits and the segment still lets go of its lock.
            for attempt in range(_REMOVE_ATTEMPTS):
                try:
                    os.replace(self.journal_path, aside)
                    return True
                except FileNotFoundError:
                    return False  # gone meanwhile: nothing to move
                except OSError as exc:
                    if attempt + 1 == _REMOVE_ATTEMPTS:
                        raise _refusal(exc) from exc
                    _remove_wait(_REMOVE_PAUSE_SECONDS)
        try:
            self._unlink_retrying(self.journal_path)
        except ValueError:
            with suppress(OSError):
                aside.unlink(missing_ok=True)
            raise
        return True

    def _move_back(self, aside: Path) -> None:
        """The checkpoint back from ``aside`` after the partial file was refused: renamed, or
        else copied. Raises ``ValueError`` saying the checkpoint went when neither works."""

        try:
            self._put_back(aside)
        except OSError:
            try:
                self._copy_back(aside.read_bytes())
            except OSError:
                self._discards += 1  # the checkpoint went: it can't be continued
                raise ValueError(_PARTLY_REMOVED) from None
            with suppress(OSError):
                aside.unlink(missing_ok=True)

    def _put_back(self, aside: Path) -> None:
        os.replace(aside, self.journal_path)

    @staticmethod
    def _unlink_retrying(path: Path) -> None:
        for attempt in range(_REMOVE_ATTEMPTS):
            try:
                path.unlink(missing_ok=True)
                return
            except OSError as exc:  # 0.8.64 (T1017h): any error is a refusal
                if attempt + 1 == _REMOVE_ATTEMPTS:
                    raise _refusal(exc) from exc
                _remove_wait(_REMOVE_PAUSE_SECONDS)

    def _copy_back(self, content: bytes) -> None:
        """The checkpoint written back from its copy (``_move_back``)."""

        spare = self.journal_path.with_name(JOURNAL_NAME + ".restore")
        with spare.open("wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(spare, self.journal_path)

    def set_aside_torn(self, end: int) -> None:
        """0.8.64 (T1017f): what follows the checkpoint's last whole line (``end``: a line a
        process stopped while writing) is kept beside it (``TORN_NAME``) and cut off, before a
        Continue adds its own lines. Written after it, those lines were joined to the torn one
        and the replay stopped there, so each Continue compared the same groups again."""

        with self.journal_path.open("r+b") as stream:
            stream.seek(end)
            torn = stream.read()
            if not torn:
                return
            with (self.directory / TORN_NAME).open("ab") as kept:
                kept.write(torn + b"\n")
                kept.flush()
                os.fsync(kept.fileno())
            stream.truncate(end)
            stream.flush()
            os.fsync(stream.fileno())

    # ---- the control file's own lock (0.8.62) ---------------------------------------------------

    @contextmanager
    def _control_lock(self, wait: float | None = None) -> Iterator[None]:
        """Hold the control file's lock (another process's request, this comparison's start,
        decision and end). A lock older than ``CONTROL_LOCK_STALE_SECONDS`` was left by a process
        that ended holding it, and is broken; after ``wait`` (``CONTROL_LOCK_WAIT_SECONDS``, read
        when the lock is asked for) the request is refused with words to try again."""

        self.directory.mkdir(parents=True, exist_ok=True)
        deadline = _lock_clock() + (CONTROL_LOCK_WAIT_SECONDS if wait is None else wait)
        while True:
            try:
                handle = os.open(self.control_lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except OSError:
                # Held (Windows answers PermissionError while its removal is still pending), or
                # the folder refuses it. 0.8.62 (T0991): every way round this loop is bounded by
                # the deadline, so a lock that can't be read or a stale one whose removal is
                # refused (an unwritable folder) ends in the plain busy answer, never a loop.
                try:
                    age: float | None = time.time() - self.control_lock_path.stat().st_mtime
                except OSError:
                    age = None  # it went meanwhile, or it can't be read
                stale = age is not None and age >= CONTROL_LOCK_STALE_SECONDS
                removed = False
                if stale:
                    try:
                        self.control_lock_path.unlink()
                        removed = True
                    except OSError:
                        removed = False
                if _lock_clock() >= deadline:
                    raise ValueError(CONTROL_LOCK_BUSY) from None
                if not removed:
                    _lock_wait(_LOCK_RETRY_SECONDS)
                continue
            os.close(handle)
            break
        try:
            yield
        finally:
            with suppress(OSError):
                self.control_lock_path.unlink()

    def _read_json(self, path: Path) -> dict[str, Any] | None:
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return found if isinstance(found, dict) else None

    def _running_identity(self) -> str | None:
        """The identity of the comparison holding the lock now (None: none runs). A lock without
        one (an earlier version's) is the identity ``""``."""

        if not self.running():
            return None
        found = self._read_json(self.running_path)
        identity = found.get("comparison") if found is not None else None
        return identity if isinstance(identity, str) else ""

    def _running_checkpoint(self) -> str | None:
        """Which comparison the segment holding the lock works on (None: not known yet, it is
        starting, or an earlier version holds the lock)."""

        found = self._read_json(self.running_path)
        named = found.get("checkpoint_id") if found is not None else None
        return named if isinstance(named, str) and named else None

    def _control_for(self, identity: str) -> dict[str, Any]:
        """The control document of the comparison ``identity``: its request and its decision
        (empty when the file belongs to another comparison, or there is none)."""

        found = self._read_json(self.control_path)
        if found is None or found.get("comparison") != identity:
            return {}
        return found

    def _own_request(self, control: Mapping[str, Any]) -> str | None:
        """The pending request in ``control`` when it is this segment's: one that names
        another comparison (asked while this one was starting) is not (0.8.64, T1017d)."""

        named = control.get("checkpoint_id")
        if named is not None and named != self.segment_checkpoint:
            return None
        request = control.get("request")
        return request if request in {"pause", "cancel"} else None

    def _write_control(
        self,
        identity: str,
        *,
        request: str | None,
        decision: Decision | None,
        checkpoint_id: str | None = None,
    ) -> None:
        document: dict[str, Any] = {
            "comparison": identity,
            "request": request,
            "decision": decision,
            "at": _now(),
        }
        if checkpoint_id is not None:
            document["checkpoint_id"] = checkpoint_id
        self.control_path.write_text(json.dumps(document), encoding="utf-8")

    def _request(
        self, identity: str, kind: Literal["pause", "cancel"], *, named_for: str | None
    ) -> tuple[str, bool]:
        """Write ``kind`` for the running segment ``identity``, with what it decided already.

        0.8.64 (T1017e): requests combine, Cancel over Pause, and one that names no comparison
        stays so: a named request written after an unnamed one (the API's Cancel) replaced it."""

        control = self._control_for(identity)
        decision = control.get("decision")
        if decision == "completed":
            return f"{kind}_already_completed", False
        if decision == "cancelled":
            return "already_cancelling", False
        pending = control.get("request")
        if kind == "pause" and pending == "cancel":
            return "already_cancelling", False  # Cancel wins until the comparison ends
        if kind == "pause" and decision == "paused":
            return "pause_requested", False  # it is writing its pause already
        merged = "cancel" if "cancel" in {kind, pending} else kind
        named = named_for
        if pending is not None and (control.get("checkpoint_id") is None or named_for is None):
            named = None
        self._write_control(identity, request=merged, decision=decision, checkpoint_id=named)
        return f"{kind}_requested", False

    def _journal_ends(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """The checkpoint's first and last lines (None, None: none, or not readable)."""

        try:
            return _ends(self.journal_path)
        except OSError:
            return None, None

    def bind(self, checkpoint_id: str) -> None:
        """This process's segment works on the comparison ``checkpoint_id`` (it continues it,
        or it is new): other processes see it on the lock, and a request asked while it was
        starting that names another comparison is dropped (0.8.64, T1017d). When the control
        file's lock stays busy, such a request is still never honoured (``_own_request``)."""

        if checkpoint_id == self.segment_checkpoint:
            return  # named so when it took the comparison (``acquire``)
        self.segment_checkpoint = checkpoint_id
        identity = self.identity
        if identity is None:
            return
        with suppress(ValueError, OSError), self._control_lock():
            found = self._read_json(self.running_path) or {}
            if found.get("comparison") == identity:
                found["checkpoint_id"] = checkpoint_id
                self.running_path.write_text(json.dumps(found), encoding="utf-8")
            control = self._control_for(identity)
            if control.get("request") is not None and self._own_request(control) is None:
                self._write_control(identity, request=None, decision=control.get("decision"))

    # ---- the window's Cancels, kept until honoured (0.8.64, T1017f) ---------------------------

    @property
    def intents_path(self) -> Path:
        return self.directory / INTENTS_NAME

    def record_intent(
        self,
        *,
        checkpoint_id: str | None,
        segment: str | None,
        groups_done: int | None,
        still_wanted: Callable[[], bool] | None = None,
    ) -> str:
        """Keep the window's confirmed Cancel until it is honoured, and return its id: a small
        file of its own, written without waiting for the control lock (so closing the window
        waits only for it). It names the comparison and its exact pause (``segment`` and
        ``groups_done``, its receipt) or the running segment (``segment``, its nonce).

        0.8.64 (T1017g): ``still_wanted`` is asked just before it lands: False (the window
        stopped waiting for it and said so) and nothing is kept (``CancelTakenBack``)."""

        if checkpoint_id is None and segment is None:
            raise ValueError("A Cancel names the comparison or the segment it is about.")
        folder = self.intents_path
        folder.mkdir(parents=True, exist_ok=True)
        intent = f"{time.time_ns():020d}-{uuid4().hex[:12]}"
        document = {
            "kind": "cancel",
            "checkpoint_id": checkpoint_id,
            "segment": segment,
            "groups_done": groups_done,
            "at": _now(),
        }
        spare = folder / f"{intent}.tmp"
        with spare.open("wb") as stream:
            stream.write(json.dumps(document).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if still_wanted is not None and not still_wanted():
            with suppress(OSError):
                spare.unlink()
            raise CancelTakenBack(intent)
        os.replace(spare, folder / f"{intent}.json")
        return intent

    def withdraw_intent(self, intent: str) -> dict[str, Any]:
        """Take back the window's Cancel ``intent`` before it is honoured (its control was not
        confirmed in time). ``withdrawn`` False, with the ``outcome`` (a ``CONTROL_MESSAGES`` key)
        and ``discarded``, when it was honoured first; with neither, what became of it is not
        known (it was being honoured for longer than the short wait)."""

        _check_intent(intent)
        folder = self.intents_path
        try:
            (folder / f"{intent}.json").unlink()
        except FileNotFoundError:
            pass
        except OSError:
            return {"withdrawn": False}
        else:
            return {"withdrawn": True}
        deadline = time.monotonic() + _WITHDRAW_SECONDS
        while True:
            answer = self._take_answer(intent)
            if answer is not None:
                return {"withdrawn": False, "outcome": answer[0], "discarded": answer[1]}
            if not (folder / f"{intent}.claim").exists() or time.monotonic() >= deadline:
                return {"withdrawn": False}
            _intent_wait(0.02)

    def withdrawal(self, intent: str) -> dict[str, Any]:
        """0.8.64 (T1017g): ``withdraw_intent`` as the window reads it, the cache folder only:
        the answer in the run controls' words (``outcome``, ``message``) and the receipt of what
        is paused now (``exists``, ``checkpoint_id``, ``segment_id``, ``groups_done``; no
        database read, so whether it can continue is not judged here)."""

        found = self.withdraw_intent(intent)
        outcome = found.pop("outcome", None)
        if isinstance(outcome, str):
            public, message = control_answer(outcome)
            found.update({"outcome": public, "message": message})
        status = self.status(None)
        receipt = {
            name: status.get(name) for name in ("checkpoint_id", "segment_id", "groups_done")
        }
        return {**found, "checkpoint": {"exists": bool(status.get("exists")), **receipt}}

    def _intent_names(self) -> list[tuple[str, str]]:
        """The Cancels waiting (``json``) and any a look was honouring (``claim``), oldest
        first: their ids and states, nothing read (0.8.64, T1017g: one is claimed first)."""

        try:
            names = sorted(os.listdir(self.intents_path))
        except OSError:
            return []
        found: list[tuple[str, str]] = []
        for name in names:
            intent, _dot, suffix = name.rpartition(".")
            if suffix in {"json", "claim"} and _INTENT.fullmatch(intent):
                found.append((intent, suffix))
        return found

    def _intent_documents(self) -> list[dict[str, Any] | None]:
        """(Read-only.) What the Cancels waiting name, oldest first."""

        return [
            self._read_json(self.intents_path / f"{intent}.{suffix}")
            for intent, suffix in self._intent_names()
        ]

    def _take_answer(self, intent: str) -> tuple[str, bool] | None:
        """The answer of the Cancel ``intent`` honoured while its window waited (collected once)."""

        path = self.intents_path / f"{intent}.answer"
        found = self._read_json(path)
        if found is None:
            return None
        with suppress(OSError):
            path.unlink()
        outcome = found.get("outcome")
        if not isinstance(outcome, str) or outcome not in CONTROL_MESSAGES:
            return None
        return outcome, bool(found.get("discarded"))

    def _write_answer(self, intent: str, answer: tuple[str, bool]) -> None:
        """The answer kept for its window. 0.8.64 (T1017g): never over an answer there already
        (a Cancel honoured again, its claim left behind, answered "already finished" over its
        own discard)."""

        folder = self.intents_path
        kept = folder / f"{intent}.answer"
        if kept.exists():
            return
        spare = folder / f"{intent}.answer-new"
        with suppress(OSError):
            document = {"outcome": answer[0], "discarded": answer[1], "at": _now()}
            spare.write_text(json.dumps(document), encoding="utf-8")
            os.replace(spare, kept)

    def _forget_old_answers(self) -> None:
        """Answers nobody collected (the window closed) and files a stopped write left."""

        try:
            names = os.listdir(self.intents_path)
        except OSError:
            return
        now = time.time()
        for name in names:
            if name.rpartition(".")[2] not in {"answer", "answer-new", "tmp"}:
                continue
            path = self.intents_path / name
            with suppress(OSError):
                if now - path.stat().st_mtime >= _ANSWER_KEEP_SECONDS:
                    path.unlink()

    def _honour_intents(self, *, named: str | None = None) -> tuple[str, bool] | None:
        """(The control lock held.) Honour the window's Cancels waiting, oldest first, as a
        control naming the same is decided (``_decide``): one naming the pause the checkpoint
        ends with discards it, one naming the segment running reaches it, any other is answered
        (``continued``, ``replaced``, ``already_finished``). Each answer is kept for its window.
        One whose files are still in use stays. Returns the answer of the Cancel ``named`` (and
        raises its refusal) instead of keeping it.

        0.8.64 (T1017g): each is claimed first, then read: one that can't be read right then (a
        scanner holds it) waits again, never answered "nothing to cancel". One answered already
        (its claim was left) is never decided again."""

        self._forget_old_answers()
        folder = self.intents_path
        result: tuple[str, bool] | None = None
        for intent, suffix in self._intent_names():
            waiting, claim = folder / f"{intent}.json", folder / f"{intent}.claim"
            if suffix == "json":
                try:
                    os.replace(waiting, claim)
                except OSError:
                    continue  # taken back meanwhile, or in use: nothing to honour now
            if (folder / f"{intent}.answer").exists():
                with suppress(OSError):
                    claim.unlink()  # answered before; its claim stayed behind
                continue
            document = self._read_json(claim)
            if document is None:
                self._wait_again(intent, claim, waiting)
                if intent == named:
                    raise ValueError(_UNREADABLE_CANCEL)
                continue
            try:
                answer = self._decide_intent(document)
            except (ValueError, OSError):
                with suppress(OSError):
                    os.replace(claim, waiting)
                if intent == named:
                    raise
                continue
            if intent == named:
                result = answer
            else:
                self._write_answer(intent, answer)
            with suppress(OSError):
                claim.unlink()
        return result

    def _wait_again(self, intent: str, claim: Path, waiting: Path) -> None:
        """A claimed Cancel that could not be read waits again; one unreadable for longer than
        an answer is kept (a damaged file) goes."""

        written_ns = int(intent[:20])
        if time.time_ns() - written_ns >= _ANSWER_KEEP_SECONDS * 1_000_000_000:
            with suppress(OSError):
                claim.unlink()
            return
        with suppress(OSError):
            os.replace(claim, waiting)

    def _decide_intent(self, document: Mapping[str, Any] | None) -> tuple[str, bool]:
        checkpoint_id, segment, groups_done = _intent_fields(document)
        if checkpoint_id is None and segment is None:
            return "cancel_already_finished", False  # it names nothing it could cancel
        return self._decide(
            "cancel", checkpoint_id=checkpoint_id, segment=segment, groups_done=groups_done
        )

    def _cancel_waiting(self, first: Mapping[str, Any], last: Mapping[str, Any] | None) -> bool:
        """(Read-only.) A Cancel accepted for this pause waits to discard it, its files in use:
        one of the windows', or one a segment accepted and then ended without applying."""

        for document in self._intent_documents():
            checkpoint_id, segment, groups_done = _intent_fields(document)
            if checkpoint_id is None and segment is None:
                continue
            target = _target(first, last, checkpoint_id, segment)
            exact = segment is not None or groups_done is not None
            if _verdict(first, last, target, segment, groups_done, exact=exact) is None:
                return True
        control = self._read_json(self.control_path)
        if control is None:
            return False
        lock = self._read_json(self.running_path)
        return self._dead_cancel(control, lock, first, last)

    def _dead_cancel(
        self,
        control: Mapping[str, Any],
        lock: Mapping[str, Any] | None,
        first: Mapping[str, Any] | None,
        last: Mapping[str, Any] | None,
    ) -> bool:
        """The control file holds a Cancel accepted by a segment that ended without applying it
        (the process stopped, or its end found the control lock busy), about the comparison the
        checkpoint holds: the one the request or the segment's lock names, else the one whose
        last line that segment wrote."""

        identity = control.get("comparison")
        if not isinstance(identity, str) or first is None:
            return False
        if self._running_identity() == identity or control.get("decision") == "completed":
            return False
        if control.get("request") != "cancel" and control.get("decision") != "cancelled":
            return False
        named = control.get("checkpoint_id")
        if not isinstance(named, str) and lock is not None and lock.get("comparison") == identity:
            named = lock.get("checkpoint_id")
        if isinstance(named, str) and named:
            return _checkpoint_id(first) == named
        return bool(identity) and _segment_of(last) == identity

    def _keep_waiting(
        self,
        first: Mapping[str, Any] | None,
        last: Mapping[str, Any] | None,
        *,
        identity: str | None = None,
    ) -> Literal["kept", "control"] | None:
        """An accepted Cancel whose files are in use waits as a window's does, naming the pause
        the checkpoint ends with (so it never discards a later one): ``kept`` (also when there
        is no checkpoint left to discard).

        0.8.64 (T1017g): when that write fails too, a segment's own Cancel (``identity``) waits
        in the control file instead, as one a stopped segment accepted (``_dead_cancel``):
        ``control``. None: neither could be written (the control file must stay as it is)."""

        if first is None or last is None:
            return "kept"  # no checkpoint: nothing waits to be discarded
        named = _checkpoint_id(first)
        try:
            self.record_intent(
                checkpoint_id=named,
                segment=_segment_of(last),
                groups_done=int(last.get("done") or 0),
            )
            return "kept"
        except (ValueError, OSError):
            if identity is None:
                return None
        try:
            self._write_control(
                identity, request="cancel", decision="cancelled", checkpoint_id=named
            )
        except OSError:
            return None
        return "control"

    def cancel_once_free(self) -> None:
        """0.8.64 (T1017g): this process's own Cancel ended the segment, and discarding its
        progress was refused (its files in use): it is never dropped. The segment's release
        tries once more and, still refused, keeps it waiting (``_keep_waiting``)."""

        self._cancel_waits = True

    def _reconcile_dead(self, lock: Mapping[str, Any] | None, *, keep_control: bool) -> bool:
        """(The control lock held, no segment running.) A Cancel the control file holds for a
        segment that ended without applying it is honoured now: the checkpoint it is about is
        discarded or, while its files are in use, waits (``_keep_waiting``). Any other request
        there was that segment's own and goes with it, unless ``keep_control`` (a status read,
        which takes nothing over). True: the control file stays (its Cancel waits there).

        0.8.64 (T1017g): a Cancel that could not be kept waiting stays in the control file."""

        if not self.control_path.exists():
            return False
        control = self._read_json(self.control_path)
        stays = keep_control
        if control is not None:
            first, last = self._journal_ends()
            if self._dead_cancel(control, lock, first, last):
                try:
                    self._remove_checkpoint_files()
                except ValueError:
                    stays = stays or self._keep_waiting(first, last) is None
        if not stays:
            with suppress(OSError):
                self.control_path.unlink(missing_ok=True)
        return stays

    def _clear_stale(self) -> bool:
        """(The control lock held, no segment running: ``acquire`` only.) A lock left by a
        segment that stopped goes, after its accepted Cancel is honoured (``_reconcile_dead``).
        True: that Cancel still waits in the control file."""

        lock = self._read_json(self.running_path)
        stays = self._reconcile_dead(lock, keep_control=False)
        with suppress(OSError):
            self.running_path.unlink(missing_ok=True)
        return stays

    def reconcile(self) -> bool:
        """0.8.64 (T1017f): before a status read, finish what was accepted and not applied yet:
        the windows' Cancels waiting, and a Cancel a segment accepted before it stopped (its lock
        stale after a restart). Only when the control lock is free within
        ``RECONCILE_WAIT_SECONDS``: a status read never waits longer for it.

        0.8.64 (T1017g): a read takes nothing over: a stale lock, and the control file with it,
        stay for the next comparison to take over (a lock can look stale for a moment after a
        system sleep or a clock step while its segment still runs). True: it discarded
        progress (the read was not read-only).

        0.8.64 (T1017h): while a lock is there at all, fresh or stale, a read leaves the
        windows' Cancels to the comparison that takes it over (``acquire``) or lets it go
        (``release``): a live segment whose lock looked stale before it opened its files had
        the pause it was continuing discarded under it."""

        if not (self.control_path.exists() or self.running_path.exists() or self._intent_names()):
            return False
        before = self._discards
        with suppress(ValueError, OSError), self._control_lock(RECONCILE_WAIT_SECONDS):
            if not self.running():
                self._reconcile_dead(self._read_json(self.running_path), keep_control=True)
            if not self.running_path.exists():
                self._honour_intents()
        return self._discards > before

    # ---- one comparison at a time ------------------------------------------------------------

    def running(self) -> bool:
        """A comparison holds the lock (its heartbeat is recent)."""

        try:
            age = time.time() - self.running_path.stat().st_mtime
        except OSError:
            return False
        return age < RUNNING_STALE_SECONDS

    def acquire(
        self, *, identity: str | None = None, plan: Callable[[], str] | None = None
    ) -> bool:
        """Hold the lock for this process's comparison (False: another one runs). A lock whose
        heartbeat stopped (a crash) is taken over.

        0.8.62: the lock names the comparison's own identity (``identity``), and a request left
        for an earlier comparison is dropped; a request made once this comparison holds the lock
        is its own, and is honoured (it is never cleared here).

        0.8.64 (T1017e): ``identity`` is the segment's nonce when the caller chose it (the
        window, so its Cancel can name its segment), and ``plan`` says which comparison the
        segment works on (the paused one's id when it continues it, else its new id). It is
        written on the lock with it, under the control lock, so a request that names a
        comparison is never left to depend on how the segment starts.

        0.8.64 (T1017f): before it plans, what was accepted and not applied is honoured: a
        Cancel the stale lock's segment accepted before it stopped (it was dropped, and the
        restarted server continued the cancelled comparison), and the windows' Cancels waiting
        (a Continue after a Cancel finds no checkpoint to continue)."""

        nonce = identity
        with self._control_lock():
            if self.running():
                return False
            cancel_stays = self._clear_stale()
            with suppress(OSError):
                self._honour_intents()
            try:
                handle = os.open(self.running_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                return False
            identity = nonce or uuid4().hex
            lock: dict[str, Any] = {"pid": os.getpid(), "at": _now(), "comparison": identity}
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(lock))
            self.identity = identity
            # Every request left in the file was made for an earlier comparison (one it accepted
            # and never applied was honoured above). 0.8.64 (T1017g): one whose files were in use
            # and that could not be kept otherwise stays (another identity's: never this one's).
            if not cancel_stays:
                with suppress(OSError):
                    self.control_path.unlink(missing_ok=True)
            stop = threading.Event()
            self._beat = stop
            threading.Thread(
                target=self._heartbeat, args=(stop,), name="dup-checkpoint-beat", daemon=True
            ).start()
            if plan is not None:
                try:
                    planned = plan()
                except BaseException:
                    self._unlock()
                    raise
                self.segment_checkpoint = planned
                lock["checkpoint_id"] = planned
                self.running_path.write_text(json.dumps(lock), encoding="utf-8")
            return True

    def _heartbeat(self, stop: threading.Event) -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            with suppress(OSError):
                os.utime(self.running_path)

    def release(
        self, *, paused: bool = False, cancelled_here: Callable[[], bool] | None = None
    ) -> bool:
        """This comparison ends: its lock and its requests go. 0.8.62: a Cancel that reached a
        comparison ending ``paused`` (its pause written) still wins: the paused progress is
        discarded, and True says so.

        0.8.64 (T1017c): ``cancelled_here``, this process's own Cancel, wins the same way. It
        came while the pause was being written, after the comparison's last look at it, and the
        progress stayed for Continue. The comparison still holds its lock here, so only its own
        progress is discarded (also when the control file's lock stays busy). 0.8.64 (T1017d):
        it is looked at once the control lock is held (or the wait for it ended): one that came
        during that wait was looked at before it, and the paused progress stayed.

        0.8.64 (T1017f): a Cancel whose files are still in use is never dropped: it waits, naming
        this pause, and both files stay as they were (``_keep_waiting``). Then the windows'
        Cancels waiting are honoured (one can name this segment's pause).

        0.8.64 (T1017g): also this process's Cancel that ended the segment and found its files
        in use (``cancel_once_free``), and one whose files are in use when the control lock
        stays busy: each waits, never dropped (the next status offered Continue).

        0.8.64 (T1017h): the lock goes whatever fails (``finally``): an error that escaped
        before it left the heartbeat running, and every later comparison was refused until the
        process ended."""

        def asked_here() -> bool:
            return cancelled_here is not None and cancelled_here()

        cancelled = False
        unlocked = False
        identity = self.identity
        waits = self._cancel_waits
        self._cancel_waits = False
        try:
            with self._control_lock():
                if identity is not None:
                    control = self._control_for(identity)
                    stays = False
                    own = paused and (asked_here() or self._own_request(control) == "cancel")
                    if own or waits:
                        try:
                            self._remove_checkpoint_files()
                            cancelled = True
                        except ValueError:
                            kept = self._keep_waiting(*self._journal_ends(), identity=identity)
                            stays = kept != "kept"  # it waits in the control file
                    if control and not stays:
                        with suppress(OSError):
                            self.control_path.unlink(missing_ok=True)
                had_checkpoint = self.exists()
                self._unlock()
                unlocked = True
                with suppress(OSError):
                    self._honour_intents()
                if paused and had_checkpoint and not self.exists():
                    cancelled = True  # a window's Cancel named this pause
        except ValueError:
            # The control lock stayed busy: the lock still goes. A Cancel accepted meanwhile
            # stays in the control file, and the next look honours it (``_reconcile_dead``).
            if not unlocked and not cancelled and ((paused and asked_here()) or waits):
                try:
                    self._remove_checkpoint_files()
                    cancelled = True
                except ValueError:
                    # Kept before the lock goes: no comparison can take it over meanwhile.
                    self._keep_waiting(*self._journal_ends(), identity=identity)
        finally:
            if not unlocked:
                self._unlock()
        return cancelled

    def _unlock(self) -> None:
        beat, self._beat = self._beat, None
        if beat is not None:
            beat.set()
        self.identity = None
        self.segment_checkpoint = None
        with suppress(OSError):
            self.running_path.unlink()

    # ---- another process's Pause or Cancel ------------------------------------------------------

    def control(
        self,
        kind: Literal["pause", "cancel"],
        *,
        checkpoint_id: str | None = None,
        segment: str | None = None,
        groups_done: int | None = None,
        intent: str | None = None,
    ) -> tuple[str, bool]:
        """Ask the running comparison (any process with this cache folder) to pause or cancel at
        its next group boundary; with none running, a Cancel discards the paused one's progress.

        Returns the outcome (a ``CONTROL_MESSAGES`` key) and whether progress was discarded now.
        The request is bound to the running comparison's identity and decided under the control
        lock, as its decision is (see the module).

        0.8.64 (T1017c): ``checkpoint_id`` names the comparison the request is about (any of its
        segments): when another comparison took its place (``replaced``), or none is left
        (``already_finished``), nothing is done.

        0.8.64 (T1017e): ``segment`` (and ``groups_done``) name an exact pause, its receipt, or
        a running segment. The request reaches that segment while it runs (also while it writes
        its pause: it is applied as it lets go), and deletes the progress only while the
        checkpoint still ends with that pause: compare and delete, under the control lock. When
        the comparison went on in a newer segment the answer is ``continued``; another
        comparison, ``replaced``; nothing is done either way. A late Cancel deleted another
        comparison's progress, or cancelled a newer Continue of the same one.

        0.8.64 (T1017f): ``intent`` is the window's Cancel kept first (``record_intent``): it is
        decided by what it names, and when a Continue, a segment's end or a status read honoured
        it already, its answer is that one's (``cancel_withdrawn``: the window took it back).
        The windows' Cancels waiting are honoured before any other request. A receipt's group
        count is compared before a request reaches the segment it names (one with another count
        names a pause that segment did not write)."""

        if intent is not None:
            _check_intent(intent)
        with self._control_lock():
            if intent is not None:
                answered = self._take_answer(intent)
                if answered is not None:
                    return answered
                if all(name != intent for name, _suffix in self._intent_names()):
                    return "cancel_withdrawn", False
                found = self._honour_intents(named=intent)
                return found if found is not None else ("cancel_withdrawn", False)
            with suppress(OSError):
                self._honour_intents()
            return self._decide(
                kind, checkpoint_id=checkpoint_id, segment=segment, groups_done=groups_done
            )

    def _decide(
        self,
        kind: Literal["pause", "cancel"],
        *,
        checkpoint_id: str | None,
        segment: str | None,
        groups_done: int | None,
    ) -> tuple[str, bool]:
        """(The control lock held.) What a control naming these does (``control``)."""

        exact = segment is not None or groups_done is not None
        identity = self._running_identity()
        if segment is not None and identity == segment:
            if groups_done is not None:
                _first, last = self._journal_ends()
                if not _receipt_matches(last, segment, groups_done):
                    return f"{kind}_continued", False
            return self._request(identity, kind, named_for=None)  # its own segment
        if checkpoint_id is not None or exact:
            first, last = self._journal_ends()
            target = _target(first, last, checkpoint_id, segment)
            if identity is not None:
                running_on = self._running_checkpoint() or _checkpoint_id(first)
                if target is None or running_on != target:
                    return f"{kind}_replaced", False
                if exact:
                    return f"{kind}_continued", False
                return self._request(identity, kind, named_for=target)
            verdict = _verdict(first, last, target, segment, groups_done, exact=exact)
            if verdict is not None:
                return f"{kind}_{verdict}", False
        if identity is None:
            if kind == "cancel":
                found = self.discard()
                return ("cancelled", True) if found else ("cancel_already_finished", False)
            return "pause_already_finished", False
        return self._request(identity, kind, named_for=None)

    def poll(self, identity: str) -> str | None:
        """The comparison ``identity``'s pending request (``pause`` or ``cancel``). A Cancel is
        its decision at once (recorded, so a later request is answered ``already_cancelling``)."""

        with self._control_lock():
            request = self._own_request(self._control_for(identity))
            if request == "cancel":
                self._write_control(identity, request=request, decision="cancelled")
                return "cancel"
            return request

    def decide(self, identity: str, *, complete: bool) -> Decision:
        """The comparison ``identity`` has compared its segment's groups: decide, once, how it
        ends. A pending Cancel wins, then a pending Pause (also when every group is compared:
        it was answered ``requested``); else it completes when ``complete``, or pauses. The
        decision is recorded, so a request after it is answered with what happened."""

        with self._control_lock():
            request = self._own_request(self._control_for(identity))
            decision: Decision
            if request == "cancel":
                decision = "cancelled"
            elif request == "pause" or not complete:
                decision = "paused"
            else:
                decision = "completed"
            self._write_control(identity, request=request, decision=decision)
            return decision

    # Before 0.8.62: the unbound request (``control`` binds it to the running comparison).
    def request(self, kind: str) -> None:
        """Ask the running comparison to pause or cancel (``control`` without its answer)."""

        if kind not in {"pause", "cancel"}:
            raise ValueError("Choose 'pause' or 'cancel' to control a comparison.")
        self.control(cast(Literal["pause", "cancel"], kind))

    def requested(self) -> str | None:
        """The request pending for the running comparison (read-only)."""

        identity = self._running_identity()
        if identity is None:
            return None
        kind = self._control_for(identity).get("request")
        return kind if kind in {"pause", "cancel"} else None

    # ---- a segment -------------------------------------------------------------------------------

    def session(
        self,
        keys: ComparisonKeys,
        *,
        state: CheckpointState | None,
        pause_requested: Callable[[], bool] | None = None,
        max_groups: int | None = None,
        cancel_requested: Callable[[], bool] | None = None,
        checkpoint_id: str | None = None,
    ) -> CheckpointSession:
        session = CheckpointSession(
            self,
            keys,
            state,
            pause_requested=pause_requested,
            max_groups=max_groups,
            cancel_requested=cancel_requested,
            new_id=checkpoint_id,
        )
        # 0.8.64 (T1017d): which comparison this segment works on, before any request is read.
        self.bind(session.checkpoint_id)
        return session


class CheckpointSession:
    """One segment of a comparison: from the first group, or from a paused one's next group."""

    def __init__(
        self,
        store: ComparisonCheckpoint,
        keys: ComparisonKeys,
        state: CheckpointState | None,
        *,
        pause_requested: Callable[[], bool] | None,
        max_groups: int | None,
        cancel_requested: Callable[[], bool] | None = None,
        new_id: str | None = None,
    ) -> None:
        self.store = store
        self.keys = keys
        self.state = state
        self.resuming = state is not None
        self.start = 0 if state is None else state.done
        self.done = self.start
        # 0.8.64 (T1017c, T1017d): which comparison this is: the paused one's, or a new id its
        # first line will hold.
        self.checkpoint_id = (
            (_checkpoint_id(state.start) if state is not None else None) or new_id or uuid4().hex
        )
        self._pause_requested = pause_requested
        # 0.8.64 (T1017b): this process's Cancel, honoured where another process's is.
        self._cancel_requested = cancel_requested
        self._max_groups = max_groups
        self._lock = threading.Lock()
        self._checks: list[dict[str, Any]] = []
        self._held: list[int] = []
        self._over_budget: set[str] = set()
        self._auditor: DuplicateCopiesAuditor | None = None
        self._summary: Summary | None = None
        self._began = time.monotonic()
        self._carried = 0.0 if state is None else state.seconds
        self._last_done = self.start
        self._last_at = self._began
        self._last_sync = self._began
        self._last_poll = 0.0
        self.paused = False
        # 0.8.64 (T1017c): the comparison became the saved comparison (``published``).
        self.saved = False
        # A Pause asked for: no further group starts, those in progress are finished.
        self.pausing = False
        # The comparison's look-alike groups are known and its first line written.
        self.began = state is not None
        store.directory.mkdir(parents=True, exist_ok=True)
        if state is None:
            store.partial_path.unlink(missing_ok=True)
            self.stream: BinaryIO = cast(BinaryIO, store.partial_path.open("w+b"))
            self._journal: BinaryIO = cast(BinaryIO, store.journal_path.open("wb"))
        else:
            self.stream = cast(BinaryIO, store.partial_path.open("r+b"))
            # 0.8.64 (T1017f): a line a stopped process left cut short is kept beside the
            # checkpoint and cut off, so this segment's lines are read after it.
            if state.end:
                store.set_aside_torn(state.end)
            self._journal = cast(BinaryIO, store.journal_path.open("ab"))
            self._append(
                {
                    "kind": "segment",
                    "at": _now(),
                    "done": self.start,
                    "seconds": state.seconds,
                    "segment": store.identity,
                }
            )

    @property
    def partial_path(self) -> Path:
        return self.store.partial_path

    @property
    def generation(self) -> str:
        """The saved comparison's generation: the one its first segment started from."""

        if self.state is not None:
            keys = self.state.keys
            if keys is not None:
                return keys.generation
        return self.keys.generation

    # ---- set-up ------------------------------------------------------------------------------

    def started(self, *, clusters_total: int, digest: str, compared_at: str) -> str:
        """The comparison's look-alike groups are known: a first segment writes its first line;
        a later one checks that they are the paused comparison's (``CheckpointMismatch``).
        Returns when the comparison started (the saved comparison's ``compared_at``).

        0.8.62: a Pause or Cancel asked while the comparison was starting (reading the library)
        is honoured here, before its first group."""

        if self.state is None:
            self.began = True
            self._append(
                {
                    "kind": "start",
                    "version": CHECKPOINT_VERSION,
                    "app": __version__,
                    "keys": self.keys.document(),
                    "clusters_total": clusters_total,
                    "clusters_digest": digest,
                    "started_at": _now(),
                    "compared_at": compared_at,
                    # 0.8.64 (T1017c): which comparison this is (``control(checkpoint_id=)``).
                    "checkpoint_id": self.checkpoint_id,
                    # 0.8.64 (T1017e): the segment that began it (each line names its segment).
                    "segment": self.store.identity,
                }
            )
            self._honour_requests(time.monotonic(), force=True)
            return compared_at
        start = self.state.start
        if (
            int(start.get("clusters_total") or -1) != clusters_total
            or start.get("clusters_digest") != digest
            or self.start > clusters_total
        ):
            raise CheckpointMismatch(CANNOT_CONTINUE["library_changed"])
        self._honour_requests(time.monotonic(), force=True)
        return str(start.get("compared_at") or compared_at)

    def index(self, generation: str) -> ComparisonIndex:
        if self.state is None:
            return ComparisonIndex(self.stream, generation)
        try:
            return ComparisonIndex.resume(self.stream, generation, self.state.bytes)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CheckpointMismatch(CANNOT_CONTINUE["unreadable"]) from exc

    def attach_checks(self, checks: FileCheckMemory) -> None:
        """The comparison's file checks: those the checkpoint kept are recalled first, and each
        new one is kept for the next checkpoint (in a read-only window too)."""

        if self.state is not None:
            for row in self.state.checks:
                checks.overlay[(str(row["path"]), str(row["kind"]))] = dict(row)
        checks.sink = self._keep_check

    def _keep_check(self, row: Mapping[str, Any]) -> None:
        with self._lock:
            self._checks.append(dict(row))

    def attach(self, auditor: DuplicateCopiesAuditor, summary: Summary) -> None:
        """Take back the paused comparison's counts and measurements (a later segment), and
        record what this one measures."""

        self._auditor = auditor
        self._summary = summary
        state = self.state
        if state is not None:
            summary.restore(state.summary)
            auditor.restore_measurements(state.measured)
            auditor.restore_counters(state.counters)
        auditor.measurements = []

    def replay_held(
        self,
        auditor: DuplicateCopiesAuditor,
        clusters: Sequence[Sequence[CopyRow]],
        held: Callable[[GroupItem], bool],
        *,
        workers: int,
    ) -> list[GroupItem]:
        """The album groups the paused comparison held for the whole-album rules, decided again
        from what it measured: their look-alike groups are compared once more with the checkpoint's
        file checks and verdicts, so no file is read again (the counts stay the checkpoint's)."""

        state = self.state
        if state is None or not state.held:
            return []
        budget = auditor.budget
        auditor.budget = _ReplayBudget(state.over_budget)
        try:
            run = run_audit(
                auditor, [clusters[position] for position in state.held], workers=workers
            )
        finally:
            auditor.budget = budget
            auditor.restore_counters(state.counters)
            auditor.measurements = []
        return [item for item in run.items if held(item)]

    # ---- each group --------------------------------------------------------------------------

    def end(self, total: int) -> int:
        """Where this segment's look-alike groups end: ``max_groups`` past its start, or the
        last one."""

        if self._max_groups is None:
            return total
        return min(total, self.start + self._max_groups)

    def should_stop(self) -> bool:
        """Start no further group (a Pause or this process's Cancel was asked for):
        ``run_audit``'s ``stop``. The Cancel itself ends the comparison at the next group's end
        (``_honour_requests``)."""

        if not self.pausing and (
            (self._pause_requested is not None and self._pause_requested())
            or self._cancelled_here()
        ):
            self.pausing = True
        return self.pausing

    def _cancelled_here(self) -> bool:
        return self._cancel_requested is not None and self._cancel_requested()

    def consumed(self, position: int, held: Sequence[GroupItem]) -> None:
        """The look-alike group at ``position`` is compared and its groups written (the album
        groups among them ``held``): a checkpoint when one is due, and another process's Pause
        or Cancel noticed."""

        self.done = position + 1
        if held:
            self._held.append(position)
            for item in held:
                for member in item.members:
                    if member.signature.over_budget:
                        self._over_budget.add(albums.path_key(member.row.path))
        now = time.monotonic()
        if self.done - self._last_done >= BATCH_GROUPS or now - self._last_at >= BATCH_SECONDS:
            self.checkpoint()
        self._honour_requests(now)

    def _honour_requests(self, now: float, *, force: bool = False) -> None:
        """Another process's Pause or Cancel for this comparison (bound to its identity,
        0.8.62): a Cancel ends it here, a Pause starts no further group. ``force``: look now,
        whatever the poll interval (before the first group)."""

        if self._cancelled_here():
            raise ComparisonCancelled("The comparison was cancelled.")
        self.should_stop()
        identity = self.store.identity
        if identity is None or not (force or now - self._last_poll >= CONTROL_POLL_SECONDS):
            return
        if not force:
            # The look before the first group leaves the first group's own look due.
            self._last_poll = now
        try:
            asked = self.store.poll(identity)
        except ValueError:
            return  # the control file stayed busy: the next poll looks again
        if asked == "cancel":
            raise ComparisonCancelled("Another process cancelled the comparison.")
        if asked == "pause":
            self.pausing = True

    def consumed_all(self, total: int) -> None:
        """The segment's look-alike groups are compared: it pauses (a Pause, ``max_groups``)
        unless every group is done; then a checkpoint before the whole-album rules decide the
        held album groups (that last step holds no group boundary).

        0.8.62: the decision is made once, under the control file's lock, with another process's
        last request read there: a Cancel wins, then a Pause (one asked during the last group too:
        it was answered ``requested``, so the comparison pauses with every group compared).
        A request after the decision is answered with it (``already_completed``)."""

        if self._cancelled_here():
            raise ComparisonCancelled("The comparison was cancelled.")
        complete = self.done >= total
        identity = self.store.identity
        decision: Decision = "completed" if complete else "paused"
        if identity is not None:
            # A control file that stayed busy answered no request meanwhile: decide here.
            with suppress(ValueError):
                decision = self.store.decide(identity, complete=complete)
        if decision == "cancelled":
            raise ComparisonCancelled("Another process cancelled the comparison.")
        if decision == "paused":
            self.pause()
        self.checkpoint()

    def pause(self) -> None:
        """Hold here: a checkpoint at this boundary, on disk, then ``ComparisonPaused``."""

        self.checkpoint(sync=True)
        self._append(
            {
                "kind": "paused",
                "at": _now(),
                "done": self.done,
                "seconds": self.seconds,
                "segment": self.store.identity,
            }
        )
        self._sync()
        self.paused = True
        raise ComparisonPaused(self.done)

    @property
    def seconds(self) -> float:
        """The comparison's active seconds: its earlier segments' and this one's so far."""

        return round(self._carried + time.monotonic() - self._began, 3)

    def checkpoint(self, *, sync: bool = False) -> None:
        auditor = self._auditor
        summary = self._summary
        if auditor is None or summary is None:
            return
        self.stream.flush()
        with self._lock:
            checks, self._checks = self._checks, []
        held, self._held = self._held, []
        over_budget, self._over_budget = sorted(self._over_budget), set()
        self._append(
            {
                "kind": "batch",
                "done": self.done,
                "bytes": self.stream.tell(),
                "summary": summary.state(),
                "held": held,
                "over_budget": over_budget,
                "measured": auditor.take_measurements(),
                "checks": checks,
                "counters": auditor.counters(),
                "seconds": self.seconds,
                "at": _now(),
                "segment": self.store.identity,
            }
        )
        now = time.monotonic()
        self._last_done = self.done
        self._last_at = now
        if sync or now - self._last_sync >= SYNC_SECONDS:
            self._sync()

    def _append(self, record: Mapping[str, Any]) -> None:
        self._journal.write(_line(record))
        self._journal.flush()

    def _sync(self) -> None:
        self._last_sync = time.monotonic()
        for stream in (self.stream, self._journal):
            with suppress(OSError, ValueError):
                stream.flush()
                os.fsync(stream.fileno())

    # ---- the end ---------------------------------------------------------------------------

    def close_stream(self) -> None:
        """Before the partial file becomes the saved comparison, or when the segment ends (a
        Pause has synced both already; a complete comparison needs no sync, as before)."""

        for stream in (self.stream, self._journal):
            with suppress(OSError, ValueError):
                stream.flush()
            with suppress(OSError):
                stream.close()

    def mismatch(self) -> None:
        """The paused comparison's groups did not match the library (``CheckpointMismatch``): it
        can't continue, which its status says from now on."""

        with suppress(OSError), self.store.journal_path.open("ab") as journal:
            journal.write(
                _line(
                    {
                        "kind": "mismatch",
                        "at": _now(),
                        "done": self.start,
                        "cannot_continue": "library_changed",
                    }
                )
            )

    def published(self) -> None:
        """The comparison is complete and saved: its checkpoint goes."""

        self.saved = True
        with suppress(OSError):
            self.store.journal_path.unlink(missing_ok=True)
        with suppress(OSError):
            (self.store.directory / TORN_NAME).unlink(missing_ok=True)


__all__ = [
    "BATCH_GROUPS",
    "BATCH_SECONDS",
    "CANNOT_CONTINUE",
    "CHECKPOINT_VERSION",
    "CONTROL_LOCK_NAME",
    "CONTROL_MESSAGES",
    "CONTROL_NAME",
    "INTENTS_NAME",
    "JOURNAL_NAME",
    "PARTIAL_NAME",
    "RUNNING_NAME",
    "TORN_NAME",
    "CheckpointMismatch",
    "CheckpointSession",
    "CheckpointState",
    "ComparisonCancelled",
    "ComparisonCheckpoint",
    "ComparisonKeys",
    "ComparisonPaused",
    "Decision",
    "cannot_continue",
    "control_answer",
]
