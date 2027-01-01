"""Copies from the Sound workshop follow the later corrections of their original (0.9.11).

The conversion journal knows every copy that was made beside its original. When the original has
other tags than it had then, its copies are behind. A copy takes them over only while it is still
what BeatNeat last wrote, byte for byte. One that a person or another program changed is listed
and never written. Nothing of a copy's sound changes.

:meth:`SoundCopies.was_removed` says whether a person took a copy away, so that a saved recipe
doesn't make it again.
"""

from __future__ import annotations

import os
import shutil
import stat
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any, Final, Literal, Protocol
from uuid import uuid4

from mutagen import File as MutagenFile
from mutagen import MutagenError
from sqlalchemy import bindparam, select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import recovery_availability as availability
from beatneat.application.audio_origins import AudioOrigins, original_of, same_time
from beatneat.application.format_conversion_transactions import (
    ConversionStage,
    ConversionWork,
    StageAudioProof,
    StagePreparation,
    StageVerifier,
)
from beatneat.application.media_fields_set import FIELDS_SET_KEY, document, fields_of_names
from beatneat.application.metadata_mutation import MetadataMutationError, capture_file_identity
from beatneat.application.mutation_plan import PathIdentity
from beatneat.audio.fingerprint import ChromaprintAdapter, FingerprintGenerationError
from beatneat.audio.followed_tags import Followed, can_follow, follow_tags
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.media import media_audio_payload_digest
from beatneat.db.audio_origin_repository import ByteKey, ByteState, MadeFile
from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.written_twin_repository import ByteEvent, WrittenTwinRepository
from beatneat.domain.chromaprint import (
    MIN_OVERLAP_ITEMS,
    decompress_fingerprint,
    fingerprint_bit_error_rate,
)
from beatneat.domain.identification import (
    LYRICS_WRITE_PROVIDER,
    TAG_EDITOR_WRITE_PROVIDER,
    TRANSACTION_ONLY_PROVIDERS,
)
from beatneat.domain.sound_chain import StepKind
from beatneat.domain.sound_plan import SoundRecord
from beatneat.media_reads import read_slot

type CopyStatus = Literal["behind", "edited", "missing", "away", "unsure"]
type UpdateStatus = CopyStatus | Literal["updated", "current", "failed"]
type SameSong = Callable[[Path, Path], bool | None]

EDITED: Final = "Somebody changed this copy since. It stays as it is."
NO_ORIGINAL: Final = "The original isn't there any more."
MISSING: Final = "The copy isn't there any more."
AWAY: Final = "The drive of this copy or of its original doesn't answer."
UNSURE: Final = (
    "Another program changed the original, and BeatNeat can't tell whether it is still the same "
    "song. The copy stays as it is."
)
NO_WRITER: Final = "The tags of this format can't be written."

# Decisions that stand for a tool's work and not for a person who changed this very file.
_TOOLS: Final = TRANSACTION_ONLY_PROVIDERS - {LYRICS_WRITE_PROVIDER, TAG_EDITOR_WRITE_PROVIDER}
_MAXIMUM_WRITES: Final = 256
# An encoder may add this much; a real cut is longer.
_SAME_LENGTH_SECONDS: Final = 0.2
# Below this many parts of a fingerprint (about two seconds) nothing can be told.
_FEWEST_ITEMS: Final = 16
_ERRORS: Final = (OSError, ValueError, MutagenError, MetadataMutationError, ID3WriteError)


@dataclass(frozen=True, slots=True)
class SoundCopy:
    """One copy whose original has changed. ``made_by``: the journal entry that made it."""

    made_by: str
    copy: Path
    original: Path
    status: CopyStatus
    reason: str = ""


@dataclass(frozen=True, slots=True)
class CopiesBehind:
    """``copies``: those that can follow, and those that can't with the reason. ``checked``: how
    many copies there are in all."""

    copies: tuple[SoundCopy, ...] = ()
    checked: int = 0

    @property
    def behind(self) -> tuple[SoundCopy, ...]:
        return tuple(copy for copy in self.copies if copy.status == "behind")


@dataclass(frozen=True, slots=True)
class CopyUpdate:
    """What became of one copy. ``changed`` and ``stays``: tags by their plain names."""

    copy: SoundCopy
    status: UpdateStatus
    reason: str = ""
    operation_id: str | None = None
    changed: tuple[str, ...] = ()
    stays: tuple[str, ...] = ()


class CopyTransactions(Protocol):
    """The conversion writer. A copy is bound to itself in place, with a backup and an Undo."""

    def begin_copy_tags(
        self,
        copy: PathIdentity,
        *,
        copy_tags: Mapping[str, Any],
        recovery_root: Path,
        run_id: str,
        operation_id: str,
    ) -> ConversionWork | JournalEntry: ...

    def stage_prepared(
        self, work: ConversionWork, prepare: StagePreparation
    ) -> ConversionStage: ...

    def publish(self, stage: ConversionStage) -> JournalEntry: ...


@dataclass(slots=True)
class _Reached:
    """A state that BeatNeat's own writes gave a copy."""

    times: set[int] = field(default_factory=set)
    by_hand: bool = False
    own_tags: bool = False


@dataclass(frozen=True, slots=True)
class _Original:
    path: Path
    size: int
    modified_ns: int


_Seen = tuple[str, str, int, int, str, int, int]


class _Current:
    """Copies that turned out to have all tags already, so they aren't read again (bounded)."""

    def __init__(self, most: int = 1 << 17) -> None:
        self._most, self._lock = most, threading.Lock()
        self._seen: dict[_Seen, None] = {}

    def add(self, key: _Seen) -> None:
        with self._lock:
            if len(self._seen) >= self._most:
                self._seen.clear()
            self._seen[key] = None

    def __contains__(self, key: _Seen) -> bool:
        return key in self._seen


_CURRENT: Final = _Current()


class SoundCopies:
    """The workshop's copies, read from the journals once for each instance."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        answers: Callable[[Iterable[Path]], bool] = availability.accessible,
    ) -> None:
        self._sessions = session_factory
        self._index = AudioOrigins(session_factory)._loaded()
        self._answers = answers
        self._roots: dict[str, bool] = {}
        self._made = {
            file.entry_id: file
            for file in self._index.holders
            if file.sound is not None and file.kept_source and file.entry_id
        }
        self._last = {write.made_by: write for write in self._index.corrections if not write.undone}
        self._undone: dict[str, list[tuple[int, int]]] = {}
        for write in self._index.corrections:
            if write.undone:
                self._undone.setdefault(write.made_by, []).append(
                    (write.original_size, write.original_modified_ns)
                )

    # -- which copies are behind ---------------------------------------------------------------

    def behind(self, originals: Collection[Path] | None = None) -> CopiesBehind:
        """The copies whose original has changed since they were last written. ``originals``: only
        the copies of these files, as after a job that wrote them."""

        wanted = None if originals is None else {normalize_path(path) for path in originals}
        found: list[SoundCopy] = []
        checked = 0
        for file in self._made.values():
            if wanted is not None and wanted.isdisjoint(self._names(file)):
                continue
            checked += 1
            original = self._original(file, look=wanted is not None)
            if original is None or self._followed(file, original):
                continue
            copy = self._where(file)
            if not self._reachable(copy) or not self._reachable(original.path):
                status: tuple[CopyStatus, str] = ("away", AWAY)
            elif (there := _stat(copy)) is None:
                status = ("missing", MISSING)
            elif self._seen(file, copy, there, original) in _CURRENT:
                continue
            else:
                status = self._look(file, copy, there)
            found.append(SoundCopy(file.entry_id, copy, original.path, *status))
        return CopiesBehind(tuple(found), checked)

    def _look(self, file: MadeFile, copy: Path, found: os.stat_result) -> tuple[CopyStatus, str]:
        """What size and time say of a copy, and its bytes where they leave a doubt. They are read
        once more before a copy is written."""

        if not can_follow(copy):
            return "unsure", NO_WRITER
        states = self._states(file)
        there = _matching(states, found.st_size, found.st_mtime_ns)
        if not there and any(size == found.st_size for size, _sha256 in states):
            try:
                there = _same_bytes(states, copy)
            except _ERRORS as error:
                return "unsure", str(error)
        if not there or all(state.by_hand for state in there):
            return "edited", EDITED
        return "behind", ""

    def _followed(self, file: MadeFile, original: _Original) -> bool:
        """Whether the copy has what this state of the original says, or a person took just that
        back."""

        if any(
            size == original.size and same_time(modified, original.modified_ns)
            for size, modified in self._undone.get(file.entry_id, ())
        ):
            return True
        size, modified = file.source_size, file.source_modified_ns
        if (last := self._last.get(file.entry_id)) is not None:
            size, modified = last.original_size, last.original_modified_ns
        if size != original.size:
            return False
        if modified is None:
            # A file that was last changed before it was read is the one that was read.
            return original.modified_ns <= int(file.started_at.timestamp() * 1e9)
        return same_time(modified, original.modified_ns)

    def _names(self, file: MadeFile) -> set[str]:
        """The places a copy's original has or had."""

        record = original_of(self._index, file)
        return {file.source_path} | ({normalize_path(record.path)} if record else set())

    @cached_property
    def _of_original(self) -> dict[str, list[MadeFile]]:
        """The copies by the places that their original has or had."""

        found: dict[str, list[MadeFile]] = {}
        for file in self._made.values():
            for name in self._names(file):
                found.setdefault(name, []).append(file)
        return found

    def _original(self, file: MadeFile, *, look: bool = False) -> _Original | None:
        """The original as the Library knows it, or as it is there now (``look``)."""

        record = original_of(self._index, file)
        path = Path((file.source_name or file.source_path) if record is None else record.path)
        if record is not None and not look:
            size, modified = record.size_bytes, record.modified_time_ns
            return _Original(path, size, modified) if record.present else None
        there = _stat(path) if self._reachable(path) else None
        return None if there is None else _Original(path, there.st_size, there.st_mtime_ns)

    def _is_same_song(self, file: MadeFile, original: _Original) -> bool:
        """Whether only BeatNeat changed the original since the copy was made."""

        starts = [ByteState((file.source_size, file.source_sha256 or ""), file.source_modified_ns)]
        source = self._index.sources[file]
        now = original_of(self._index, file)
        if now is not None and source is not None and now.record_id != source.record_id:
            # A conversion put another file in its place, which BeatNeat then wrote.
            starts = [
                ByteState((made.size_bytes, made.sha256), made.modified_time_ns)
                for made in self._index.by_record.get(now.record_id, ())
            ]
        states: dict[ByteKey, _Reached] = {}
        for start in starts:
            states |= self._walk(start)
        if _matching(states, original.size, original.modified_ns):
            return True
        return any(size == original.size for size, _sha256 in states) and bool(
            _same_bytes(states, original.path)
        )

    def _where(self, file: MadeFile) -> Path:
        """Where the copy is now, also after a rename or a move, by BeatNeat or by a person."""

        holder = self._index.holders[file]
        record = None if holder is None else self._index.known.get(holder)
        place = Path((file.target_name or file.target_path) if record is None else record.path)
        if not self._reachable(place) or _stat(place) is not None:
            return place
        for key, state in self._states(file).items():
            for path, modified in self._elsewhere.get(key[0], ()):
                if path.suffix.casefold() == place.suffix.casefold() and any(
                    same_time(at, modified) for at in state.times
                ):
                    return path
        return place

    @cached_property
    def _elsewhere(self) -> dict[int, list[tuple[Path, int]]]:
        """The Library's files that are as large as a copy is or was, read only when a copy isn't
        at its place."""

        sizes = {file.size_bytes for file in self._made.values()}
        sizes |= {state.key[0] for states in self._index.writes.values() for state in states}
        found: dict[int, list[tuple[Path, int]]] = {}
        with self._sessions() as session:
            record = InventoryRecordModel
            for path, size, modified in session.execute(
                select(record.path, record.size_bytes, record.modified_time_ns).where(
                    record.status.not_in(("unavailable", "missing", "error")),
                    *library_files(session),
                )
            ):
                if size in sizes:
                    found.setdefault(size, []).append((Path(path), int(modified)))
        return found

    def _reachable(self, path: Path) -> bool:
        root = path.anchor.casefold()
        if root not in self._roots:
            self._roots[root] = self._answers((path,))
        return self._roots[root]

    def _seen(
        self, file: MadeFile, copy: Path, there: os.stat_result, original: _Original
    ) -> _Seen:
        return (
            file.entry_id,
            str(copy),
            there.st_size,
            there.st_mtime_ns,
            str(original.path),
            original.size,
            original.modified_ns,
        )

    # -- what BeatNeat wrote -------------------------------------------------------------------

    def _states(self, file: MadeFile) -> dict[ByteKey, _Reached]:
        return self._walk(ByteState((file.size_bytes, file.sha256), file.modified_time_ns))

    def _walk(self, start: ByteState) -> dict[ByteKey, _Reached]:
        """Every state BeatNeat's writes gave a file that started as ``start``, and whether a
        person's own edit lies on every way there."""

        first = _Reached()
        if start.modified_time_ns is not None:
            first.times.add(start.modified_time_ns)
        reached: dict[ByteKey, _Reached] = {start.key: first}
        waiting = [start.key]
        with self._sessions() as session:
            writes = WrittenTwinRepository(session)
            while waiting and len(reached) < _MAXIMUM_WRITES:
                key = waiting.pop(0)
                here = reached[key]
                events = writes.events_from(*key)
                hands = _by_hand(session, events)
                steps = [
                    (ByteState(event.after.key, event.after.modified_time_ns), event in hands, True)
                    for event in events
                ]
                steps += [(state, False, False) for state in self._index.writes.get(key, ())]
                for state, by_hand, tags in steps:
                    new = reached.get(state.key)
                    if new is None:
                        new = reached[state.key] = _Reached(by_hand=True, own_tags=False)
                        waiting.append(state.key)
                    elif new.by_hand and not (here.by_hand or by_hand):
                        waiting.append(state.key)  # a way without a person's edit
                    new.by_hand = new.by_hand and (here.by_hand or by_hand)
                    new.own_tags = new.own_tags or here.own_tags or tags
                    if state.modified_time_ns is not None:
                        new.times.add(state.modified_time_ns)
        return reached

    # -- one copy ------------------------------------------------------------------------------

    def update(
        self,
        copy: SoundCopy,
        transactions: CopyTransactions,
        *,
        recovery_root: Path,
        run_id: str,
        operation_id: str,
        same_song: SameSong,
        cover_max_dimension: int | None = None,
    ) -> CopyUpdate:
        """Write the original's tags into one copy, or say why not."""

        file = self._made.get(copy.made_by)
        if file is None:
            return CopyUpdate(copy, "missing", MISSING)
        if not self._reachable(copy.copy) or not self._reachable(copy.original):
            return CopyUpdate(copy, "away", AWAY)
        there, now = _stat(copy.copy), self._original(file, look=True)
        if there is None or now is None:
            return CopyUpdate(copy, "missing", NO_ORIGINAL if there else MISSING)
        if not can_follow(copy.copy):
            return CopyUpdate(copy, "unsure", NO_WRITER)

        def follow(target: Path, own_tags: bool, *, write: bool = False) -> Followed:
            return follow_tags(
                now.path,
                target,
                write=write,
                keep_own=own_tags,
                cut=other_times,
                cover_max_dimension=cover_max_dimension,
            )

        try:
            other_times = _other_times(file.sound, now.path, copy.copy)
            identity = capture_file_identity(copy.copy)
            state = self._states(file).get((identity.size_bytes, identity.sha256_hex))
            if state is None or state.by_hand:
                return CopyUpdate(copy, "edited", EDITED)
            planned = follow(copy.copy, state.own_tags)
            if not planned.changed:
                _CURRENT.add(self._seen(file, copy.copy, there, now))
                return CopyUpdate(copy, "current", stays=planned.stays)
            if not self._is_same_song(file, now) and same_song(now.path, copy.copy) is not True:
                return CopyUpdate(copy, "unsure", UNSURE)
            work = transactions.begin_copy_tags(
                identity,
                copy_tags={
                    "made_by": file.entry_id,
                    "original": {
                        "path": str(now.path),
                        "size": now.size,
                        "modified_time_ns": now.modified_ns,
                    },
                    "changed": list(planned.changed),
                    FIELDS_SET_KEY: document(fields_of_names(planned.changed)),
                },
                recovery_root=recovery_root,
                run_id=run_id,
                operation_id=operation_id,
            )
        except _ERRORS as error:
            return CopyUpdate(copy, "failed", str(error))

        def prepare(backup: Path, stage: Path) -> StageVerifier:
            with read_slot():
                shutil.copyfile(backup, stage)
            follow(stage, state.own_tags, write=True)
            again = _stat(now.path)
            if again is None or (again.st_size, again.st_mtime_ns) != (now.size, now.modified_ns):
                raise ValueError("The original changed while its copy was updated.")

            def verify() -> StageAudioProof:
                if media_audio_payload_digest(stage) != media_audio_payload_digest(backup):
                    raise ValueError("The copy's sound would have changed.")
                return StageAudioProof("identical_audio", "")

            return verify

        entry = (
            work
            if isinstance(work, JournalEntry)
            else transactions.publish(transactions.stage_prepared(work, prepare))
        )
        if entry.state != "COMMITTED":
            reason = str(entry.message or "The copy could not be updated.")
            return CopyUpdate(copy, "failed", reason, operation_id)
        return CopyUpdate(copy, "updated", "", operation_id, planned.changed, planned.stays)

    # -- what a person took away ---------------------------------------------------------------

    def was_removed(self, original: Path, recipe_id: str | None = None) -> bool | None:
        """Whether a copy was made of ``original`` (with this recipe) and somebody took it away
        since: in Duplicates, or outside BeatNeat. None: its drive doesn't answer, so nobody can
        say. A write that a person took back with Undo doesn't count: they may want it again with
        other choices."""

        removed = False
        for file in self._of_original.get(normalize_path(original), ()):
            if recipe_id is not None and _recipe(file.sound) != recipe_id:
                continue
            place = self._where(file)
            if not self._reachable(place):
                return None
            if _stat(place) is not None:
                return False
            removed = True
        return removed


def copies_behind(
    session_factory: sessionmaker[Session], originals: Collection[Path] | None = None
) -> CopiesBehind:
    """The copies whose original has other tags now (:meth:`SoundCopies.behind`)."""

    return SoundCopies(session_factory).behind(originals)


def update_copies(
    session_factory: sessionmaker[Session],
    transactions: CopyTransactions,
    copies: Sequence[SoundCopy],
    *,
    recovery_root: Path,
    run_id: str,
    same_song: SameSong | None = None,
    cover_max_dimension: int | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> Iterator[CopyUpdate]:
    """Update each copy that is behind, one after the other. Those with another status come back
    as they are. Each write has its own backup and Undo under ``run_id``."""

    found = SoundCopies(session_factory)
    for copy in copies:
        if should_stop():
            return
        if copy.status != "behind":
            yield CopyUpdate(copy, copy.status, copy.reason)
            continue
        yield found.update(
            copy,
            transactions,
            recovery_root=recovery_root,
            run_id=run_id,
            operation_id=uuid4().hex,
            same_song=same_song or sounds_alike,
            cover_max_dimension=cover_max_dimension,
        )


def was_removed(
    session_factory: sessionmaker[Session], original: Path, recipe_id: str | None = None
) -> bool | None:
    """:meth:`SoundCopies.was_removed` for one song. For many songs keep one ``SoundCopies``."""

    return SoundCopies(session_factory).was_removed(original, recipe_id)


def sounds_alike(original: Path, copy: Path) -> bool | None:
    """Whether two files hold the same recording, by their fingerprints. None: can't be told."""

    adapter = ChromaprintAdapter()
    try:
        first, second = (
            decompress_fingerprint(adapter.fingerprint(path).fingerprint)
            for path in (original, copy)
        )
    except (FingerprintGenerationError, OSError, ValueError):
        return None
    if first is None or second is None or first.algorithm != second.algorithm:
        return None
    if first.items == second.items:
        return True
    shorter = min(len(first.items), len(second.items))
    if shorter < _FEWEST_ITEMS:
        return None
    compared = fingerprint_bit_error_rate(
        first.items, second.items, min_overlap=min(MIN_OVERLAP_ITEMS, max(8, shorter // 2))
    )
    return None if compared is None else compared.matches()


def _matching(states: Mapping[ByteKey, _Reached], size: int, modified_ns: int) -> list[_Reached]:
    return [
        state
        for key, state in states.items()
        if key[0] == size and any(same_time(at, modified_ns) for at in state.times)
    ]


def _same_bytes(states: Mapping[ByteKey, _Reached], path: Path) -> list[_Reached]:
    identity = capture_file_identity(path)
    state = states.get((identity.size_bytes, identity.sha256_hex))
    return [] if state is None else [state]


def _by_hand(session: Session, events: Sequence[ByteEvent]) -> list[ByteEvent]:
    """The writes that a person decided for this very file: a tag edit, a cover or lyrics they
    chose, an answer in Review."""

    identifiers = sorted({event.decision_id for event in events if event.decision_id})
    if not identifiers:
        return []
    rows = session.execute(
        text("SELECT id, origin, provider FROM review_decisions WHERE id IN :ids").bindparams(
            bindparam("ids", expanding=True)
        ),
        {"ids": identifiers},
    )
    hands = {str(row[0]) for row in rows if row[1] == "manual" and row[2] not in _TOOLS}
    return [event for event in events if event.decision_id in hands]


def _other_times(sound: SoundRecord | None, original: Path, copy: Path) -> bool:
    """Whether a moment of the original lies elsewhere in the copy: cut, or not as long any
    more."""

    if sound is not None and any(step.get("step") == StepKind.CUT for step in sound.steps):
        return True
    first, second = _length(original), _length(copy)
    return first is None or second is None or abs(first - second) > _SAME_LENGTH_SECONDS


def _length(path: Path) -> float | None:
    seconds = getattr(getattr(MutagenFile(path), "info", None), "length", None)
    return float(seconds) if seconds else None


def _recipe(sound: SoundRecord | None) -> str | None:
    return None if sound is None or sound.recipe is None else sound.recipe.recipe_id


def _stat(path: Path) -> os.stat_result | None:
    """What is at a path (None: no file)."""

    try:
        found = path.stat()
    except OSError:
        return None
    return found if stat.S_ISREG(found.st_mode) else None


__all__ = [
    "CopiesBehind",
    "CopyTransactions",
    "CopyUpdate",
    "SoundCopies",
    "SoundCopy",
    "copies_behind",
    "sounds_alike",
    "update_copies",
    "was_removed",
]
