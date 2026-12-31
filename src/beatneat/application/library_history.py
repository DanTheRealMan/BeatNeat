"""What BeatNeat's records say happened to a Library path (0.8.37 part QX).

The comparison with backup copies (``application/backup_comparison``) and the scheduled Library
manifest check (``application/manifest_check``) both ask, for a path that is missing or changed,
whether the app did it. :class:`LibraryHistory` answers from the database alone, in one read:

* **seen**: every path an inventory record holds or held (``inventory_records`` and
  ``inventory_path_history``): a path the app never saw was gone (or changed) before its first
  scan of that folder;
* **where a song went** (``trails``): its inventory record goes with it through every rename and
  move (``inventory_path_history``), so the record is followed, not the path. A path can have had
  several songs, one after the other: each has a trail of its own, and a file stands only for the
  song whose record is at its path now. A record can have had several songs too (``lives``): a
  scan gives a file the record of its path, also when the app had removed or converted the song
  that was there. The write journal's moves (source and target, undone writes left out:
  ``credits_audit.journal_index``) and conversions (the source's FLAC) lead on where no record
  does;
* **written**: every path a committed write, cover write, MPEG Layer II conversion, RIFF or
  audio repair or truncated-frame repair changed in place (its bytes changed on purpose);
* **known**: each path's size at its last scan or write, and whether a scan saw it changed outside
  the app since; **steps** gives everything the app did to one song's file, newest first: its
  journaled writes, repairs and conversions, each with the size and hash before and after it. The
  writes are read only when asked for: a written path alone never proves that its file is whole;
* **removals**: every completed managed removal (``duplicate_recovery_events``: duplicate
  copies, Library Delete, unreadable files) by its path, with its recovery copy, its kept copy
  and whether a restore brought it back.

Nothing is read but the database; nothing is written.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat import platform_paths
from beatneat.application.gui_yield import pause_for_gui
from beatneat.filesystem.path_identity import library_key

if TYPE_CHECKING:
    from beatneat.application.credits_audit import JournalIndex, WriteSizes

# A removal of these kinds was a duplicate copy's (the duplicates pass, or the early August
# removal kind).
_DUPLICATE_KEYS: Final = ("duplicate_run_id", "duplicate_group_id", "duplicate_kept_path")
MAX_HOPS: Final = 64
# The end of a stay that has not ended (it sorts after every time).
_NOW: Final = "~"
# Records that were never a song of their own: a scan and a rename saw one file at once, and the
# other record has it (``InventoryRepository.project_committed_file``, ``relocate_filename_only``).
_SAME_FILE: Final = (
    "error_message LIKE 'Superseded by committed transaction target:%' "
    "OR error_message = 'Scan of a file now reunited with its Rename record.'"
)


def path_key(path: str) -> str:
    """A path as the inventory spells its ``normalized_path`` (case folded, a mapped drive's
    UNC spelling as the drive, a long-path prefix dropped)."""

    text = str(path)
    if text[:8].casefold() == "\\\\?\\unc\\":
        text = "\\\\" + text[8:]
    elif text.startswith("\\\\?\\"):
        text = text[4:]
    return library_key(text)


@dataclass(frozen=True, slots=True)
class Removal:
    """One completed managed removal of a Library file."""

    operation_id: str
    sequence: int
    kind: str
    path: str
    reason: str
    detail: str | None
    destination: str | None
    recovery_path: str | None
    size_bytes: int | None
    kept_path: str | None
    run_id: str | None
    occurred_at: str
    restored: bool = False
    sha256: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "kind": self.kind,
            "path": self.path,
            "reason": self.reason,
            "detail": self.detail,
            "destination": self.destination,
            "recovery_path": self.recovery_path,
            "size_bytes": self.size_bytes,
            "kept_path": self.kept_path,
            "run_id": self.run_id,
            "occurred_at": self.occurred_at,
            "restored": self.restored,
        }


@dataclass(frozen=True, slots=True)
class KnownFile:
    """What the Library last recorded of a file: its size, and a change made outside since."""

    size: int
    outside: bool = False
    modified_time_ns: int | None = None
    # When it last read the file's tags: a file that is new, or that was changed, is read again.
    read: str = ""


class Write(NamedTuple):
    """One thing the app did to a song's file: what the file was before and after it."""

    occurred_at: str
    kind: str
    sequence: int
    before_size: int  # less than 0: not recorded
    before_sha256: str | None
    after_size: int | None
    after_sha256: str | None
    after_modified_time_ns: int | None
    # A repair or a conversion: new tags leave the sound as it is, this did not.
    remade: bool = False
    # All that it did to the sound: this many bytes were cut off its end (a cut-off last frame).
    trimmed: int = 0
    # The recovery copy of the file before it.
    original: str | None = None


class Stay(NamedTuple):
    """The time a song was at one path (both ends as the database writes a time). ``start`` is
    empty when no other song had the path before, None when nothing says when it came."""

    key: str
    start: str | None = ""
    end: str = _NOW

    def had(self, moment: str) -> bool:
        """Whether it was there at ``moment`` for sure."""

        return self.start is not None and self.start <= moment <= self.end


class Life(NamedTuple):
    """One song of an inventory record.

    A scan gives a file the record of its path, also when the app had removed or converted the
    song that was there. So a record can have had several songs, one after another. ``start``:
    the time the song before it went (empty: it is the first). ``gone``: the removal, or the
    path of the conversion's result, that ended it."""

    record: int
    stays: tuple[Stay, ...]
    start: str = ""
    end: str = _NOW
    gone: Removal | str | None = None

    def was_at(self, key: str) -> bool:
        return any(stay.key == key for stay in self.stays)


@dataclass(frozen=True, slots=True)
class Trail:
    """Where one song went: its paths in order, and what is at the last of them.

    ``here``: a file is at the last path, and it is this song's. ``taken``: the file there has
    the record of another song. ``records``: every record it had on the way, and ``spans``: the
    time it had one that was another song's before or after it. ``unsure``: the records don't say
    whether it is the song that was asked for."""

    keys: tuple[str, ...]
    here: bool
    record: int | None = None
    removal: Removal | None = None
    taken: bool = False
    records: tuple[int, ...] = ()
    unsure: bool = False
    spans: tuple[tuple[int, str, str], ...] = ()

    @property
    def last(self) -> str:
        return self.keys[-1]


def _no_writes(_trail: Trail) -> Sequence[Write]:
    return ()


@dataclass(slots=True)
class LibraryHistory:
    """The records' answers (see the module); build it with :func:`load_history`."""

    seen: set[str] = field(default_factory=set)
    current: dict[str, int] = field(default_factory=dict)
    record_path: dict[int, str] = field(default_factory=dict)
    discovered: dict[int, datetime] = field(default_factory=dict)
    # The records that are not "ok" (an unavailable file, one a scan has yet to read again).
    resting: dict[str, int] = field(default_factory=dict)
    # The first record that left a path, and every one of a path that several left.
    former: dict[str, int] = field(default_factory=dict)
    shared: dict[str, list[int]] = field(default_factory=dict)
    # Each record's former paths, oldest first, with the time it left them.
    left: dict[int, list[tuple[str, str]]] = field(default_factory=dict)
    moves: dict[str, str] = field(default_factory=dict)
    # The path the last file that was moved to a path came from.
    arrived: dict[str, str] = field(default_factory=dict)
    # The results of a path's conversions, each with its time and whether the original went.
    results: dict[str, list[tuple[str, str, bool]]] = field(default_factory=dict)
    written: set[str] = field(default_factory=set)
    # The paths of writes that were undone since.
    undone: set[str] = field(default_factory=set)
    # The repairs and conversions at a path: these are not in the write journal.
    remade: dict[str, list[Write]] = field(default_factory=dict)
    known: dict[str, KnownFile] = field(default_factory=dict)
    # The committed writes of a song, newest first.
    writes: Callable[[Trail], Sequence[Write]] = _no_writes
    removals: dict[str, list[Removal]] = field(default_factory=dict)
    stats: Counter[str] = field(default_factory=Counter)

    def holders(self) -> tuple[dict[Any, Any] | set[Any], ...]:
        """Its long lists, for ``backup_comparison.let_go``: nothing may ask it afterwards."""

        return (
            self.seen,
            self.current,
            self.record_path,
            self.discovered,
            self.resting,
            self.former,
            self.shared,
            self.left,
            self.moves,
            self.arrived,
            self.results,
            self.written,
            self.undone,
            self.remade,
            self.known,
            self.removals,
            *(self.writes.holders() if isinstance(self.writes, _Writes) else ()),
        )

    def holder(self, key: str) -> int | None:
        """The inventory record that is at ``key`` now."""

        found = self.current.get(key)
        return found if found is not None else self.resting.get(key)

    def record_of(self, key: str) -> int | None:
        """The inventory record that holds (or held) ``key``."""

        found = self.current.get(key)
        return found if found is not None else self.former.get(key)

    def first_seen(self, key: str) -> datetime | None:
        record = self.record_of(key)
        return None if record is None else self.discovered.get(record)

    def songs(self, key: str) -> list[int]:
        """The record of every song that had the path ``key``, the first to leave it first."""

        found = self.shared.get(key)
        if found is None:
            first = self.former.get(key)
            found = [] if first is None else [first]
        now = self.holder(key)
        return found if now is None or now in found else [*found, now]

    def stays(self, record: int) -> list[Stay]:
        """The paths a record had, in order, with the time it was at each."""

        ways = list(self.left.get(record, ()))
        path = self.record_path.get(record)
        if path is not None and self.holder(key := path_key(path)) == record:
            ways.append((key, _NOW))
        found: list[Stay] = []
        for key, until in ways:
            since = found[-1].end if found else self._came(record, key)
            found.append(Stay(key, since, until))
        return found

    def _came(self, record: int, key: str) -> str | None:
        """Since when a song was at its first path: its first scan, or a little earlier, when the
        song before it had left (its file was there before a scan read it)."""

        before = [
            until
            for song in self.songs(key)
            if song != record
            for place, until in self.left.get(song, ())
            if place == key
        ]
        if not before:
            return ""
        first = self.discovered.get(record)
        if first is None:
            return None
        return max((until for until in before if until <= time_text(first)), default="")

    def _there(self, record: int, key: str, moment: str) -> bool:
        return any(stay.key == key and stay.had(moment) for stay in self.stays(record))

    def lives(self, record: int) -> list[Life]:
        """The songs that had a record, one after another."""

        stays = self.stays(record)
        ends = [
            (moment, at, gone)
            for at, stay in enumerate(stays)
            for moment, gone in self._ends(stay.key)
            if stay.had(moment)
        ]
        found: list[Life] = []
        start, began = "", 0
        for moment, at, gone in sorted(ends, key=lambda item: item[:2]):
            ways = _between(stays[began : at + 1], start, moment)
            found.append(Life(record, ways, start, moment, gone))
            start, began = moment, at
        return [*found, Life(record, _between(stays[began:], start, _NOW), start)]

    def _ends(self, key: str) -> Iterator[tuple[str, Removal | str]]:
        """When the app took a song away from ``key``, and to what. What a person deleted is not
        among them: a file that is there now is compared with the copy."""

        for removal in self.removals.get(key, ()):
            if removal.reason == "duplicate" and not removal.restored:
                yield time_text(removal.occurred_at), removal
        for moment, target, replaced in self.results.get(key, ()):
            if replaced:
                yield moment, target

    def _lives_at(self, key: str, present: Callable[[str], bool]) -> list[Life]:
        """Every song that had the path ``key``, those of one record in order."""

        return [
            life
            for record in self.songs(key)
            for life in self.lives(record)
            if life.was_at(key) and (not life.start or self._came_after(life, present))
        ]

    def _came_after(self, life: Life, present: Callable[[str], bool]) -> bool:
        """Whether a file took the record after the song before it was gone."""

        known = self.known_file(life.record)
        return (
            life.gone is not None
            or len(life.stays) > 1
            or present(life.stays[-1].key)
            or (known is not None and known.read > life.start)
        )

    def trails(self, key: str, present: Callable[[str], bool]) -> list[Trail]:
        """Where every song went that had the path ``key``, one trail for each."""

        found = [self._trail(key, life, present) for life in self._lives_at(key, present)]
        if not found:
            return [self._unrecorded(key, present)]
        if self.holder(key) is None and present(key):
            found.append(Trail((key,), here=True))  # no scan has read this file yet
        return found

    def trail_at(self, key: str, present: Callable[[str], bool], moment: str = "") -> Trail:
        """Where the song went that had the path ``key`` at ``moment`` (without one: the last
        song). ``Trail.unsure``: the records don't say which song that was."""

        lives = self._lives_at(key, present)
        if not lives:
            return self._unrecorded(key, present)
        at = time_text(moment)
        if at:
            for life in reversed(lives):
                if any(stay.key == key and stay.had(at) for stay in life.stays):
                    return self._trail(key, life, present)
        if self.holder(key) is None and present(key):
            return Trail((key,), here=True)
        return replace(self._trail(key, lives[-1], present), unsure=bool(at))

    def kept_copies(
        self, removal: Removal, present: Callable[[str], bool]
    ) -> list[tuple[Removal, Trail]]:
        """Where the copy went that a duplicate removal kept. One that was itself removed for a
        better copy later leads on to that one: the last of them is the copy that is left."""

        found: list[tuple[Removal, Trail]] = []
        while removal.kept_path and len(found) < MAX_HOPS:
            kept = self.trail_at(path_key(removal.kept_path), present, removal.occurred_at)
            found.append((removal, kept))
            if kept.here or kept.removal is None or kept.removal.sequence <= removal.sequence:
                break
            removal = kept.removal
        return found

    def untouched(
        self,
        trail: Trail,
        moment: str,
        size: int,
        modified: int | None,
        digest: Callable[[], str | None] | None,
    ) -> bool:
        """Whether the records prove that the file at the end of ``trail`` is the one that was
        there at ``moment``: nobody wrote it since, or only BeatNeat did, and every write began
        with the bytes that the one before it had left. ``modified``: its date (None: it is gone,
        and BeatNeat removed it), ``digest``: tells its SHA-256, when bytes are to be compared."""

        since, steps = time_text(moment), self.steps(trail)
        if trail.unsure or not since:
            return False
        last = steps[0] if steps else None
        if last is not None and last.after_size == size:
            dated = modified is not None and last.after_modified_time_ns == modified
            if digest is not None and last.after_sha256:
                same = digest() == last.after_sha256
                if dated and not same:
                    return False  # other bytes under the old date
                dated = same
            if dated:
                left = last.after_sha256
                for step in steps:
                    if step is not last and (left is None or step.after_sha256 != left):
                        return False
                    if step.occurred_at <= since:
                        return True
                    left = step.before_sha256
                return False
        if (last is not None and last.occurred_at > since) or trail.record is None:
            return False
        known = self.known_file(trail.record)
        return (
            known is not None
            and not known.outside
            and (modified is None or self.current.get(trail.last) == trail.record)
            and known.size == size
            and modified in (None, known.modified_time_ns)
            and "" < known.read <= since
        )

    def _trail(self, key: str, life: Life, present: Callable[[str], bool], hops: int = 0) -> Trail:
        record = life.record
        path = self.record_path.get(record)
        if path is None:
            return self._unrecorded(key, present, hops)
        last = path_key(path) if life.gone is None else life.stays[-1].key
        keys = (key,) if last == key else (key, last)
        there = present(last)
        song = Trail(
            keys,
            here=False,
            record=record,
            taken=there,
            records=(record,),
            spans=((record, life.start, life.end),) if life.start or life.gone else (),
        )
        if isinstance(life.gone, Removal):
            return replace(song, removal=life.gone)
        if life.gone is None and there and self.holder(last) == record:
            return replace(song, here=True, taken=False)
        following = self._onward(last, life) if life.gone is None else (life.gone, life.end)
        if hops >= MAX_HOPS or following is None:
            return replace(song, removal=self._removed(song, life))
        target, moment = following
        songs = [found for item in self.songs(target) for found in self.lives(item)]
        # The song that came to ``target`` at that time is the first that left it later.
        came = next(
            (
                item
                for item in songs
                if any(stay.key == target and stay.end >= moment for stay in item.stays)
            ),
            songs[-1] if songs else None,
        )
        rest = (
            self._unrecorded(target, present, hops + 1)
            if came is None
            else self._trail(target, came, present, hops + 1)
        )
        removal = rest.removal
        if not rest.here and removal is None:
            removal = self._removed(song, life)
        return replace(
            rest,
            keys=(*keys, *rest.keys),
            removal=removal,
            records=(record, *rest.records),
            spans=(*song.spans, *rest.spans),
        )

    def _onward(self, key: str, life: Life) -> tuple[str, str] | None:
        """Where a conversion, or a write whose record stayed behind, took this song from its
        last path, and when."""

        found = [
            (moment, target)
            for moment, target, _replaced in self.results.get(key, ())
            if moment > life.start
        ]
        if len(self.songs(key)) > 1:
            found = [item for item in found if self._there(life.record, key, item[0])]
            if not found:
                return None
            moment, target = max(found)
            return target, moment
        target = self.moves.get(key, key)
        if target == key or self.arrived.get(target, key) != key:
            return None
        moment = max((moment for moment, result in found if result == target), default="")
        return None if life.start and not moment else (target, moment)

    def _unrecorded(self, key: str, present: Callable[[str], bool], hops: int = 0) -> Trail:
        """The trail of a file without a record: the journal's moves, as long as no other file
        came to the same path later."""

        keys = [key]
        taken = False
        for hop in range(hops, MAX_HOPS):
            if present(keys[-1]):
                return Trail(tuple(keys), here=True)
            target = self.moves.get(keys[-1])
            if target is None or target in keys:
                break
            if self.arrived.get(target, keys[-1]) != keys[-1]:
                taken = present(target)
                break
            if songs := self.songs(target):
                rest = self._trail(target, self.lives(songs[-1])[-1], present, hop + 1)
                return replace(
                    rest,
                    keys=(*keys, *rest.keys),
                    removal=rest.removal or (None if rest.here else self.removal_of(keys)),
                )
            keys.append(target)
        return Trail(tuple(keys), here=False, removal=self.removal_of(keys), taken=taken)

    def _removed(self, trail: Trail, life: Life) -> Removal | None:
        """The latest removal of this song. Another song that had the same path has its own. And a
        removal says nothing any more when a scan, a move or a write had the song after it: it was
        put back, and what became of it then is not known."""

        record, known = life.record, self.known_file(life.record)
        last = max(
            "" if known is None else known.read,
            *(stay.start or "" for stay in self.places(trail)),
            *(step.occurred_at for step in self.steps(trail)),
        )
        found = [
            removal
            for key in trail.keys
            for removal in self.removals.get(key, ())
            if not removal.restored
            and time_text(removal.occurred_at) >= last
            and (
                len(self.songs(key)) < 2
                or (
                    self._there(record, key, time_text(removal.occurred_at))
                    and removal.size_bytes in (None, None if known is None else known.size)
                )
            )
        ]
        return max(found, key=lambda item: item.sequence) if found else None

    def known_file(self, record: int) -> KnownFile | None:
        """What the Library last recorded of the file of ``record``."""

        from beatneat.db.repositories import retired_path_key

        path = self.record_path.get(record)
        if path is None:
            return None
        key = path_key(path)
        return self.known.get(key if self.holder(key) == record else retired_path_key(key, record))

    def removal_of(self, keys: Iterable[str]) -> Removal | None:
        """The latest removal of any of ``keys`` that no restore brought back."""

        found = [
            removal
            for key in keys
            for removal in self.removals.get(key, ())
            if not removal.restored
        ]
        return max(found, key=lambda item: item.sequence) if found else None

    def written_any(self, keys: Iterable[str]) -> bool:
        return any(key in self.written for key in keys)

    def was_seen(self, keys: Iterable[str]) -> bool:
        return any(key in self.seen for key in keys)

    def places(self, trail: Trail) -> list[Stay]:
        """The paths of a song, each with the time it was there."""

        records = trail.records or (() if trail.record is None else (trail.record,))
        whole = {record for record in records if record not in {item[0] for item in trail.spans}}
        spans = [*trail.spans, *((record, "", _NOW) for record in records if record in whole)]
        found = [
            stay
            for record, start, end in dict.fromkeys(spans)
            for stay in _between(self.stays(record), start, end)
        ]
        # Paths without a record (a conversion's result, a file no scan has read).
        known = {stay.key for stay in found}
        return found + [Stay(key) for key in dict.fromkeys(trail.keys) if key not in known]

    def steps(self, trail: Trail) -> list[Write]:
        """Everything the app did to a song's file, newest first."""

        remade = {
            (step.kind, step.sequence): step
            for stay in self.places(trail)
            for step in self.remade.get(stay.key, ())
            if (stay.start or "") <= step.occurred_at <= stay.end
        }
        found = [*self.writes(trail), *remade.values()]
        return sorted(found, key=lambda step: (step.occurred_at, step.sequence), reverse=True)


def _between(stays: Iterable[Stay], start: str, end: str) -> tuple[Stay, ...]:
    """The parts of ``stays`` after ``start`` (empty: all of them) and up to ``end``."""

    if not start and end == _NOW:
        return tuple(stays)
    # What happened at ``start`` itself belongs to the song before.
    after = f"{start}+" if start else ""
    return tuple(
        stay._replace(
            start=max(stay.start or "", after) if after else stay.start, end=min(stay.end, end)
        )
        for stay in stays
        if stay.end >= after and (stay.start or "") <= end
    )


def _iso(value: object) -> str:
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=UTC)
        return moment.isoformat()
    return "" if value is None else str(value)


def time_text(value: object) -> str:
    """A time as the database writes it ("2026-12-01 09:30:00.000000"): two of them compare as
    their times do."""

    if not isinstance(value, datetime):
        found = _moment(value)
        if found is None:
            return ""
        value = found
    if value.tzinfo is not None:
        value = value.astimezone(UTC)
    return value.strftime("%Y-%m-%d %H:%M:%S.%f")


def _moment(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return None


def _details(payload: object) -> dict[str, Any]:
    try:
        document = json.loads(str(payload))
    except (TypeError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    details = document.get("details")
    found = dict(details) if isinstance(details, dict) else {}
    found.setdefault("_message", document.get("message"))
    found.setdefault("_source_path", document.get("source_path"))
    return found


def _removal_reason(kind: str, details: Mapping[str, Any]) -> tuple[str, str | None]:
    if kind == "duplicate_remove" or any(details.get(key) for key in _DUPLICATE_KEYS):
        proof = details.get("duplicate_proof_kind") or details.get("duplicate_quality_reason")
        return "duplicate", None if proof is None else str(proof)
    if details.get("unreadable_kind"):
        return "unreadable", str(details["unreadable_kind"])
    message = details.get("_message")
    return "deleted", None if message is None else str(message)[:300]


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _load_inventory(session: Session, history: LibraryHistory) -> None:
    doubles: set[int] = set()
    for (
        record_id,
        normalized,
        path,
        status,
        discovered,
        size,
        modified,
        outside,
        read,
        double,
    ) in session.execute(
        text(
            "SELECT id, normalized_path, path, status, discovered_at, size_bytes, "
            "modified_time_ns, outside_change_observed_at_ns, inspected_at, "
            f"status = 'unavailable' AND ({_SAME_FILE}) "  # nosec B608 # fixed words
            "FROM inventory_records ORDER BY id"
        )
    ):
        pause_for_gui()
        key = str(normalized)
        history.seen.add(key)
        history.known[key] = KnownFile(
            int(size or 0), outside is not None, modified, "" if read is None else str(read)
        )
        history.record_path[int(record_id)] = str(path)
        moment = _moment(discovered)
        if moment is not None:
            history.discovered[int(record_id)] = moment
        if status == "ok":
            history.current[key] = int(record_id)
        elif double:
            doubles.add(int(record_id))
        else:
            history.resting[key] = int(record_id)
    for record_id, normalized, moment_left in session.execute(
        text(
            "SELECT inventory_record_id, normalized_path, recorded_at FROM inventory_path_history "
            "ORDER BY sequence"
        )
    ):
        pause_for_gui()
        key, record = str(normalized), int(record_id)
        history.seen.add(key)
        if record in doubles:
            continue
        history.left.setdefault(record, []).append((key, str(moment_left)))
        first = history.former.setdefault(key, record)
        if first != record:
            several = history.shared.setdefault(key, [first])
            if record not in several:
                several.append(record)


def _load_journal(session_factory: sessionmaker[Session], history: LibraryHistory) -> None:
    from beatneat.application.credits_audit import journal_index

    index = journal_index(session_factory)
    sources: dict[str, list[str]] = {}
    for operation, pairs in index.events.items():
        pause_for_gui()
        if operation in index.undone or operation in index.undone_covers:
            history.undone.update(path_key(path) for pair in pairs for path in pair if path)
            continue
        for target, source in pairs:
            if not source or source == "None":
                continue
            source_key = path_key(source)
            history.written.add(source_key)
            history.seen.add(source_key)
            sources.setdefault(source_key, []).append(operation)
            if target and target != "None":
                target_key = path_key(target)
                history.written.add(target_key)
                history.seen.add(target_key)
                if target_key != source_key:
                    history.moves[source_key] = target_key
                    history.arrived[target_key] = source_key
    history.stats["journal_operations"] = len(index.events)
    history.writes = _Writes(session_factory, index, history, sources)


class _Writes:
    """The journaled writes of a song (sizes and hashes, no tags).

    The writes of a few songs are read one by one. When many are asked for (a Library that
    BeatNeat has tidied up, compared with an older backup copy), the whole journal is read once."""

    ONE_BY_ONE: Final = 200

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        index: JournalIndex,
        history: LibraryHistory,
        sources: dict[str, list[str]],
    ) -> None:
        self._session_factory = session_factory
        self._index = index
        self._history = history
        self.sources = sources
        self.read: dict[str, WriteSizes | None] = {}
        self._asked = 0

    def holders(self) -> tuple[dict[Any, Any], ...]:
        return self.sources, self.read

    def __call__(self, trail: Trail) -> list[Write]:
        found: dict[str, Write] = {}
        for stay in self._history.places(trail):
            operations = self.sources.get(stay.key, ())
            self._load(operations)
            for operation in operations:
                values = self.read.get(operation)
                if values is not None and (stay.start or "") <= values[0] <= stay.end:
                    found[operation] = Write(*values)
        return sorted(found.values(), reverse=True)

    def _load(self, operations: Iterable[str]) -> None:
        from beatneat.application.credits_audit import read_write_sizes

        missing = [operation for operation in operations if operation not in self.read]
        if not missing:
            return
        self._asked += 1
        everything = self._asked > self.ONE_BY_ONE
        self.read.update(dict.fromkeys(missing))
        self.read.update(
            read_write_sizes(self._session_factory, self._index, None if everything else missing)
        )


def _load_conversions(session: Session, history: LibraryHistory) -> None:
    undone: set[str] = set()
    completed: list[tuple[str, int, str, dict[str, Any], str]] = []
    facts: dict[str, dict[str, Any]] = {}
    for operation_id, sequence, event_type, source, payload, moment in session.execute(
        text(
            "SELECT operation_id, sequence, event_type, source_path, payload_document, "
            "occurred_at FROM lossless_conversion_events WHERE event_type IN "
            "('PROMOTED', 'ORIGINAL_RECOVERED', 'COMPLETED', 'UNDONE') ORDER BY sequence"
        )
    ):
        pause_for_gui()
        entry = str(operation_id)
        if event_type == "UNDONE":
            undone.add(entry)
        elif event_type == "COMPLETED":
            completed.append((entry, int(sequence), str(source), _details(payload), str(moment)))
        else:
            facts.setdefault(entry, {}).update(_details(payload))
    for entry, sequence, source, details, moment in completed:
        target = details.get("target_path")
        if not isinstance(target, str) or not target:
            continue
        source_key, target_key = path_key(source), path_key(target)
        if entry in undone:
            history.undone.update((source_key, target_key))
            continue
        history.written.update((source_key, target_key))
        history.seen.add(source_key)
        known = facts.get(entry, {})
        replaced = details.get("original_replaced") is not False
        _remade(
            history,
            (source, target) if replaced else (target,),
            moment,
            "lossless_conversion",
            sequence,
            before=(details.get("source_size_bytes"), known.get("recovery_sha256")),
            after=(details.get("flac_size_bytes"), details.get("flac_sha256")),
            modified=known.get("flac_modified_time_ns"),
            original=details.get("original_recovery_path"),
        )
        _converted(history, source_key, target_key, moment, replaced=replaced)
    history.stats["lossless_conversions"] = len(completed)
    _load_format_conversions(session, history)
    for table, column, done in (
        ("mp2_container_events", "conversion_id", "CONVERTED"),
        ("riff_mp3_repair_events", "repair_id", "REPAIRED"),
        ("audio_repair_events", "repair_id", "REPAIRED"),
    ):
        _load_repairs(session, history, table, column, done)
    # 0.8.64: a rolled-back trim changed nothing; a pending one may have (until it is settled).
    for sequence, values in enumerate(
        session.execute(
            text(
                "SELECT path, created_at, repair_kind, removed_bytes, before_size, before_sha256, "
                "after_size, after_sha256, backup_path, undone_at FROM audio_repair_receipts "
                "WHERE state != 'rolled_back' ORDER BY created_at, operation_id"
            )
        )
    ):
        path, moment, kind, removed, size, sha, after, after_sha, backup, undone_at = values
        history.written.add(path_key(str(path)))
        history.stats["truncated_frame_repairs"] += 1
        if undone_at is not None:
            history.undone.add(path_key(str(path)))
            continue
        _remade(
            history,
            (str(path),),
            moment,
            str(kind),
            sequence,
            before=(size, sha),
            after=(after, after_sha),
            trimmed=int(removed),
            original=backup,
        )


def _load_repairs(
    session: Session, history: LibraryHistory, table: str, column: str, done: str
) -> None:
    """The repairs that a journal of its own keeps, as long as they are not undone."""

    started: dict[str, dict[str, Any]] = {}
    finished: dict[str, tuple[int, str, dict[str, Any], str]] = {}
    for entry, sequence, event_type, source, payload, moment in session.execute(
        text(
            f"SELECT {column}, sequence, event_type, source_path, payload_document, occurred_at "  # nosec B608 # fixed names
            f"FROM {table} WHERE event_type IN ('STARTED', 'CONVERTED', 'RENAMED', 'REPAIRED', "
            "'UNDONE') ORDER BY sequence"
        )
    ):
        pause_for_gui()
        if event_type == "STARTED":
            started[str(entry)] = _details(payload)
            continue
        if event_type == "UNDONE":
            finished.pop(str(entry), None)
            history.undone.add(path_key(str(source)))
            continue
        history.written.add(path_key(str(source)))
        history.stats[f"{table}_entries"] += 1
        if event_type == done:  # a file that only got another name has the same bytes
            finished[str(entry)] = (int(sequence), str(source), _details(payload), str(moment))
    for entry, (sequence, source, details, moment) in finished.items():
        plan = started.get(entry, {})
        _remade(
            history,
            (source, str(details.get("place") or source)),
            moment,
            table,
            sequence,
            before=(plan.get("size_bytes"), plan.get("sha256") or details.get("original_sha256")),
            after=(details.get("size_bytes"), details.get("sha256")),
            modified=details.get("modified_time_ns"),
            original=details.get("recovery_path"),
        )


def _load_format_conversions(session: Session, history: LibraryHistory) -> None:
    """Songs that Format conversion replaced or put beside the original (0.9.10). Only a
    published result counts, and only for as long as it is not undone."""

    started: dict[str, tuple[str, dict[str, Any]]] = {}
    published: dict[str, tuple[int, dict[str, Any], str]] = {}
    for conversion_id, sequence, event_type, source, payload, moment in session.execute(
        text(
            "SELECT conversion_id, sequence, event_type, source_path, payload_document, "
            "occurred_at FROM format_conversion_events WHERE event_type IN "
            "('STARTED', 'COMMITTED', 'UNDONE') ORDER BY sequence"
        )
    ):
        pause_for_gui()
        entry = str(conversion_id)
        if event_type == "STARTED":
            started[entry] = (str(source), _details(payload))
        elif event_type == "COMMITTED":
            published[entry] = (int(sequence), _details(payload), str(moment))
        elif published.pop(entry, None) is not None:
            paths = (str(source), started.get(entry, ("", {}))[1].get("target"))
            history.undone.update(path_key(path) for path in paths if isinstance(path, str))
    for entry, (sequence, proof, moment) in published.items():
        source, plan = started.get(entry, ("", {}))
        target = plan.get("target")
        if not isinstance(target, str) or not target or type(proof.get("size")) is not int:
            continue
        source_key, target_key = path_key(source), path_key(target)
        history.written.add(target_key)
        replaced = plan.get("retire_source") is True
        if replaced:
            history.seen.add(source_key)
            if source_key != target_key:
                history.written.add(source_key)
            _converted(history, source_key, target_key, moment, replaced=True)
        was = plan.get("source_bytes")
        was = was if isinstance(was, dict) else {}
        _remade(
            history,
            (source, target) if replaced else (target,),
            moment,
            "format_conversion",
            sequence,
            before=(was.get("size"), was.get("sha256")),
            after=(proof["size"], proof.get("sha256")),
            modified=proof.get("modified_time_ns"),
            original=plan.get("backup"),
        )
        history.stats["format_conversions"] += 1


def _converted(
    history: LibraryHistory, source: str, target: str, moment: str, *, replaced: bool
) -> None:
    """A conversion's result took the place of its original (``replaced``), or is beside it."""

    if source != target:
        history.moves[source] = target
        history.arrived[target] = source
        history.results.setdefault(source, []).append((time_text(moment), target, replaced))


def _remade(
    history: LibraryHistory,
    paths: Iterable[str],
    moment: object,
    kind: str,
    sequence: int,
    *,
    before: tuple[object, object],
    after: tuple[object, object],
    modified: object = None,
    trimmed: int = 0,
    original: object = None,
) -> None:
    """A repair or a conversion of the file at ``paths`` (where it was, and where its result is)."""

    size = _optional_int(before[0])
    step = Write(
        time_text(moment),
        kind,
        sequence,
        -1 if size is None else size,
        str(before[1]) if before[1] else None,
        _optional_int(after[0]),
        str(after[1]) if after[1] else None,
        _optional_int(modified),
        remade=True,
        trimmed=trimmed,
        original=str(original) if original else None,
    )
    for key in dict.fromkeys(path_key(path) for path in paths):
        history.remade.setdefault(key, []).append(step)


def _load_removals(session: Session, history: LibraryHistory) -> None:
    restored: set[str] = set()
    found: list[Removal] = []
    for operation_id, sequence, kind, payload, occurred_at in session.execute(
        text(
            "SELECT operation_id, sequence, transaction_kind, payload_document, occurred_at "
            "FROM duplicate_recovery_events WHERE event_type = 'COMPLETED' ORDER BY sequence"
        )
    ):
        details = _details(payload)
        if kind == "duplicate_restore":
            parent = details.get("parent_operation_id")
            if parent:
                restored.add(str(parent))
            continue
        if details.get("artifact") == "folder_art":
            continue
        path = details.get("path") or details.get("_source_path")
        if not isinstance(path, str) or not path:
            continue
        reason, detail = _removal_reason(str(kind), details)
        kept = details.get("duplicate_kept_path")
        found.append(
            Removal(
                operation_id=str(operation_id),
                sequence=int(sequence),
                kind=str(kind),
                path=path,
                reason=reason,
                detail=detail,
                destination=None
                if details.get("destination") is None
                else str(details["destination"]),
                recovery_path=None
                if details.get("recovery_path") is None
                else str(details["recovery_path"]),
                size_bytes=_optional_int(details.get("size_bytes")),
                kept_path=kept if isinstance(kept, str) and kept else None,
                run_id=str(
                    details.get("duplicate_run_id")
                    or details.get("library_delete_run_id")
                    or details.get("duplicate_batch_run_id")
                    or ""
                )
                or None,
                occurred_at=_iso(occurred_at),
                sha256=str(details.get("recovery_sha256") or "") or None,
            )
        )
    for removal in found:
        key = path_key(removal.path)
        history.seen.add(key)
        history.removals.setdefault(key, []).append(
            replace(removal, restored=removal.operation_id in restored)
        )
    history.stats["removals"] = len(found)
    history.stats["restored_removals"] = sum(1 for item in found if item.operation_id in restored)


def load_history(
    session_factory: sessionmaker[Session],
    *,
    progress: Callable[[int, int, str], None] | None = None,
) -> LibraryHistory:
    """Read the records once (see the module)."""

    history = LibraryHistory()
    steps: tuple[tuple[str, Callable[[], None]], ...] = (
        ("inventory", lambda: _with_session(session_factory, _load_inventory, history)),
        ("journal", lambda: _load_journal(session_factory, history)),
        ("conversions", lambda: _with_session(session_factory, _load_conversions, history)),
        ("removals", lambda: _with_session(session_factory, _load_removals, history)),
    )
    for position, (name, step) in enumerate(steps):
        if progress is not None:
            progress(position, len(steps), f"Reading the app's records: {name}")
        try:
            step()
        except Exception as error:  # a table an older database lacks: say so, go on
            history.stats[f"unreadable_{name}"] += 1
            history.stats[f"error_{name}_{type(error).__name__}"] += 1
    if progress is not None:
        progress(len(steps), len(steps), "Reading the app's records")
    return history


def _with_session(
    session_factory: sessionmaker[Session],
    step: Callable[[Session, LibraryHistory], None],
    history: LibraryHistory,
) -> None:
    with session_factory() as session:
        step(session, history)


def recovery_state(removal: Removal) -> str:
    """Where a removed file's copy is now: ``present``, ``changed`` (another size),
    ``missing``, ``recycle_bin`` (not managed recovery) or ``none`` (nothing recorded)."""

    if removal.destination is not None and removal.destination != "managed_recovery":
        return "recycle_bin"
    if not removal.recovery_path:
        return "none"
    try:
        size = platform_paths.managed_path(Path(removal.recovery_path)).stat().st_size
    except OSError:
        return "missing"
    if removal.size_bytes is not None and size != removal.size_bytes:
        return "changed"
    return "present"


__all__ = [
    "MAX_HOPS",
    "KnownFile",
    "LibraryHistory",
    "Removal",
    "Stay",
    "Trail",
    "Write",
    "load_history",
    "path_key",
    "recovery_state",
    "time_text",
]
