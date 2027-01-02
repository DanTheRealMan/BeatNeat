"""What BeatNeat's own journals say about files made from other files (0.9.9; read-only).

A format conversion writes a lossless file from an MP3 or AAC file without gaining any quality.
The journals keep each write's exact bytes before and after it, so the file is still known after
a rename, a move or new tags, and when its source is gone. Nothing here opens a media file.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from pathlib import PureWindowsPath
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.orm import Session

from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.written_twin_repository import WrittenTwinRepository
from beatneat.domain.duplicate_copies import lossless_suffix
from beatneat.domain.sound_chain import SoundChainError, SoundMark
from beatneat.domain.sound_note import codec_name
from beatneat.domain.sound_plan import SoundRecord

type ByteKey = tuple[int, str]

_BATCH: Final = 400
# How a conversion before 0.9.11 was proven when its source was lossy. The Sound workshop proves
# such a file sample by sample too, so its journal says what the source was (``SoundRecord``).
_LOSSY_SOURCE_PROOF: Final = "duration_and_fingerprint"
# One file is followed through at most this many of its own writes.
_MAXIMUM_WRITES: Final = 256
_AUDIO_WRITES: Final = (("audio_repair_events", "repair_id", "REPAIRED"),)


@dataclass(frozen=True, slots=True)
class ByteState:
    """A file's exact bytes and the modification time it had with them (None: not journaled)."""

    key: ByteKey
    modified_time_ns: int | None = None


@dataclass(frozen=True, slots=True, eq=False)
class MadeFile:
    """One write that made a file from another one and was not undone."""

    source_path: str
    source_size: int
    source_sha256: str | None
    started_at: datetime
    target_path: str
    size_bytes: int
    sha256: str
    modified_time_ns: int | None
    completed_at: datetime
    # The source was lossy, so the file holds no more than it.
    from_lossy: bool
    # The mark a conversion leaves since 0.9.9: the source's codec, bitrate and sample rate.
    mark: Mapping[str, Any]
    # The checksum of the decoded audio a FLAC file carries itself.
    stream_md5: str | None
    stream_seconds: float | None = None
    source_modified_ns: int | None = None
    # 0.9.11: what the Sound workshop did for it (None: every other write).
    sound: SoundRecord | None = None
    # The file was made beside its source, which stayed.
    kept_source: bool = False
    # The conversion journal's entry (empty: another journal's).
    entry_id: str = ""
    # Both names as they were written. The paths above are keys, without their capitals.
    source_name: str = ""
    target_name: str = ""

    @property
    def source_suffix(self) -> str:
        return PureWindowsPath(self.source_path).suffix.casefold()

    @property
    def suffix(self) -> str:
        return PureWindowsPath(self.target_path).suffix.casefold()


@dataclass(frozen=True, slots=True)
class CopyTagWrite:
    """One later correction of a copy: what its original was then, and the copy after it.

    ``undone``: a person took it back, so the copy is as before."""

    made_by: str
    original_size: int
    original_modified_ns: int
    after: ByteState | None
    undone: bool = False


@dataclass(frozen=True, slots=True)
class KnownFile:
    """What the inventory holds, or last held, for one file."""

    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    present: bool
    bitrate: int | None
    sample_rate: int | None


def moment_of(value: object) -> datetime:
    found = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _details(document: object) -> dict[str, Any]:
    details = json.loads(str(document))["details"]
    if not isinstance(details, dict):
        raise TypeError("The journal entry has no details.")
    return details


def _sha(value: object) -> str | None:
    text = str(value or "").lower()
    return text if len(text) == 64 else None


class AudioOriginRepository:
    """Journal and inventory reads behind :class:`application.audio_origins.AudioOrigins`."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._writes = WrittenTwinRepository(session)
        self._in_place: list[tuple[ByteKey, ByteState]] = []
        self._followed: list[CopyTagWrite] = []

    def _finished(self, table: str, key: str, event: str) -> Iterable[Any]:
        """Each finished write's source, its first and last details, their times and its id."""

        return self._session.execute(
            sa.text(
                f"SELECT a.source_path, a.payload_document, a.occurred_at, "  # nosec B608 # fixed module literals
                f"c.payload_document, c.occurred_at, c.{key} FROM {table} c "
                f"JOIN {table} a ON a.{key} = c.{key} AND a.event_type = 'STARTED' "
                f"WHERE c.event_type = :event AND NOT EXISTS (SELECT 1 FROM {table} u "
                f"WHERE u.{key} = c.{key} AND u.event_type = 'UNDONE') ORDER BY c.sequence"
            ),
            {"event": event},
        )

    def made_files(self) -> list[MadeFile]:
        """The lossless-format files BeatNeat's conversions wrote, and every file of the Sound
        workshop, oldest first."""

        found: list[MadeFile] = []
        self._in_place.clear()
        self._followed.clear()
        for source, first, started, last, completed, entry in self._finished(
            "format_conversion_events", "conversion_id", "COMMITTED"
        ):
            try:
                begun, done = _details(first), _details(last)
                if begun.get("split") is not None:
                    # 0.9.13: one song of an album in one file. It is no copy of that file, and
                    # none of the two makes the other superfluous.
                    continue
                source_bytes = begun["source_bytes"]
                target = str(begun["target"])
                sound = _sound(begun)
                size, sha256 = int(done["size"]), str(done["sha256"]).lower()
                modified = _whole(done.get("modified_time_ns"))
                if sound is None:
                    if source == target:
                        before = (int(source_bytes["size"]), str(source_bytes["sha256"]).lower())
                        after = ByteState((size, sha256), modified)
                        self._in_place.append((before, after))
                        if (follows := _copy_tags(begun, after)) is not None:
                            self._followed.append(follows)
                    if not _may_be_lossless(target):
                        continue
                mark = done.get("made_from")
                mark = mark if isinstance(mark, Mapping) else {}
                suffix = PureWindowsPath(source).suffix
                if sound is None:
                    from_lossy = bool(mark) or (
                        done.get("verification") == _LOSSY_SOURCE_PROOF
                        and not lossless_suffix(suffix)
                    )
                else:
                    from_lossy = not sound.source_lossless
                    mark = {**_noted(sound), **mark} if from_lossy else {}
                found.append(
                    MadeFile(
                        source_path=normalize_path(source),
                        source_size=int(source_bytes["size"]),
                        source_sha256=_sha(source_bytes["sha256"]),
                        started_at=moment_of(started),
                        target_path=normalize_path(target),
                        size_bytes=size,
                        sha256=sha256,
                        modified_time_ns=modified,
                        completed_at=moment_of(completed),
                        from_lossy=from_lossy,
                        mark=mark,
                        stream_md5=_text(done.get("stream_md5")),
                        stream_seconds=float(done.get("stream_seconds") or 0) or None,
                        sound=sound,
                        kept_source=begun.get("retire_source") is False,
                        entry_id=str(entry),
                        source_name=source,
                        target_name=target,
                        source_modified_ns=_whole(source_bytes.get("modified_time_ns")),
                    )
                )
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        if not any(made.from_lossy or made.sound is not None for made in found):
            return []
        written = self._promoted_times()
        for source, first, started, last, completed, operation in self._finished(
            "lossless_conversion_events", "operation_id", "COMPLETED"
        ):
            try:
                begun, done = _details(first), _details(last)
                found.append(
                    MadeFile(
                        source_path=normalize_path(source),
                        source_size=int(begun["size_bytes"]),
                        source_sha256=None,
                        started_at=moment_of(started),
                        target_path=normalize_path(str(begun["target_path"])),
                        size_bytes=int(done["flac_size_bytes"]),
                        sha256=str(done["flac_sha256"]).lower(),
                        modified_time_ns=written.get(str(operation)),
                        completed_at=moment_of(completed),
                        from_lossy=False,
                        mark={},
                        stream_md5=_text(done.get("pcm_md5")),
                        source_modified_ns=_whole(begun.get("modified_time_ns")),
                    )
                )
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        return sorted(found, key=lambda made: made.completed_at)

    def copy_tag_writes(self) -> list[CopyTagWrite]:
        """The later corrections of copies, oldest first (after :meth:`made_files`), and those
        that a person took back."""

        found = list(self._followed)
        for (document,) in self._session.execute(
            sa.text(
                "SELECT a.payload_document FROM format_conversion_events u "
                "JOIN format_conversion_events a ON a.conversion_id = u.conversion_id "
                "AND a.event_type = 'STARTED' WHERE u.event_type = 'UNDONE' "
                "AND a.payload_document LIKE '%\"copy_tags\"%' ORDER BY u.sequence"
            )
        ):
            try:
                follows = _copy_tags(_details(document), None)
            except (KeyError, TypeError, ValueError):
                continue
            if follows is not None:
                found.append(follows)
        return found

    def _promoted_times(self) -> dict[str, int]:
        """The modification time each lossless conversion's new file had in its place."""

        found: dict[str, int] = {}
        for operation, document in self._session.execute(
            sa.text(
                "SELECT operation_id, payload_document FROM lossless_conversion_events "
                "WHERE event_type = 'PROMOTED' ORDER BY sequence"
            )
        ):
            try:
                found[str(operation)] = int(_details(document)["flac_modified_time_ns"])
            except (KeyError, TypeError, ValueError):
                continue
        return found

    def audio_writes(self) -> dict[ByteKey, list[ByteState]]:
        """The writes in a file's own place that the journals of tags and covers don't have:
        repairs, trims, and what :meth:`made_files` saw of leveling and of the later corrections
        of a copy. Bytes before to after."""

        found: dict[ByteKey, list[ByteState]] = defaultdict(list)
        for before_write, state in self._in_place:
            found[before_write].append(state)
        for table, key, event in _AUDIO_WRITES:
            for _source, first, _started, last, _completed, _entry in self._finished(
                table, key, event
            ):
                try:
                    begun, done = _details(first), _details(last)
                    before = (int(begun["size_bytes"]), str(begun["sha256"]).lower())
                    after = (int(done["size_bytes"]), str(done["sha256"]).lower())
                    found[before].append(ByteState(after, _whole(done.get("modified_time_ns"))))
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
        return found

    def later_states(
        self, start: ByteState, others: Mapping[ByteKey, Sequence[ByteState]]
    ) -> dict[ByteKey, frozenset[int]]:
        """Every state BeatNeat's own writes gave a file that started as ``start``: its bytes and
        the modification times it had with them."""

        seen: dict[ByteKey, set[int]] = {start.key: set()}
        if start.modified_time_ns is not None:
            seen[start.key].add(start.modified_time_ns)
        waiting = [start.key]
        while waiting and len(seen) < _MAXIMUM_WRITES:
            size, sha = key = waiting.pop()
            after = [
                ByteState(event.after.key, event.after.modified_time_ns)
                for event in self._writes.events_from(size, sha)
            ]
            for state in (*after, *others.get(key, ())):
                if state.key not in seen:
                    seen[state.key] = set()
                    waiting.append(state.key)
                if state.modified_time_ns is not None:
                    seen[state.key].add(state.modified_time_ns)
        return {state: frozenset(times) for state, times in seen.items()}

    def records_at(self, places: Sequence[tuple[str, datetime]]) -> list[int | None]:
        """The inventory record that held each path right after the given moment: the first one
        to leave it since, else the one that is there."""

        paths = sorted({path for path, _at in places})
        left: dict[str, list[tuple[datetime, int]]] = defaultdict(list)
        held: dict[str, int] = {}
        history = inventory_path_history.c
        for batch in batched(paths, _BATCH):
            for path, record_id, moment in self._session.execute(
                sa.select(history.normalized_path, history.inventory_record_id, history.recorded_at)
                .where(history.normalized_path.in_(batch))
                .order_by(history.sequence)
            ):
                left[path].append((moment_of(moment), int(record_id)))
            for path, record_id in self._session.execute(
                sa.select(InventoryRecordModel.normalized_path, InventoryRecordModel.id).where(
                    InventoryRecordModel.normalized_path.in_(batch)
                )
            ):
                held[path] = int(record_id)
        return [
            next(
                (record_id for at, record_id in left.get(path, ()) if at >= moment),
                held.get(path),
            )
            for path, moment in places
        ]

    def records(self, record_ids: Iterable[int]) -> dict[int, KnownFile]:
        model = InventoryRecordModel
        found: dict[int, KnownFile] = {}
        for batch in batched(sorted(set(record_ids)), _BATCH):
            for row in self._session.execute(
                sa.select(
                    model.id,
                    model.path,
                    model.size_bytes,
                    model.modified_time_ns,
                    model.status,
                    model.bitrate,
                    model.sample_rate,
                ).where(model.id.in_(batch))
            ):
                found[int(row.id)] = KnownFile(
                    record_id=int(row.id),
                    path=str(row.path),
                    size_bytes=int(row.size_bytes),
                    modified_time_ns=int(row.modified_time_ns),
                    present=row.status not in {"unavailable", "missing", "error"},
                    bitrate=row.bitrate,
                    sample_rate=row.sample_rate,
                )
        return found

    def scanned(self, normalized_path: str) -> tuple[int, str, int, int, float | None] | None:
        """The id, path, size, modification time and length of the record at one path."""

        model = InventoryRecordModel
        row = self._session.execute(
            sa.select(
                model.id,
                model.path,
                model.size_bytes,
                model.modified_time_ns,
                model.duration_seconds,
            ).where(model.normalized_path == normalized_path)
        ).first()
        return None if row is None else (int(row[0]), str(row[1]), int(row[2]), int(row[3]), row[4])


def _sound(begun: Mapping[str, Any]) -> SoundRecord | None:
    """The workshop's record in a start entry. One that can't be read counts as the least."""

    try:
        return SoundRecord.from_started(begun)
    except SoundChainError:
        return SoundRecord((), SoundMark.ADDS, "unknown", source_lossless=False)


def _copy_tags(begun: Mapping[str, Any], after: ByteState | None) -> CopyTagWrite | None:
    """The correction of a copy in a start entry (``application.sound_copies`` writes it)."""

    said = begun.get("copy_tags")
    if not isinstance(said, Mapping):
        return None
    original = said["original"]
    return CopyTagWrite(
        str(said["made_by"]),
        int(original["size"]),
        int(original["modified_time_ns"]),
        after,
        undone=after is None,
    )


def _noted(sound: SoundRecord) -> dict[str, Any]:
    """The source as ``made_from`` names it."""

    mark: dict[str, Any] = {"codec": codec_name(sound.source_codec)}
    if sound.source_bitrate_kbps:
        mark["bitrate_kbps"] = sound.source_bitrate_kbps
    return mark


def _may_be_lossless(path: str) -> bool:
    suffix = PureWindowsPath(path).suffix.casefold()
    return lossless_suffix(suffix) or suffix in {".m4a", ".mp4", ".wv", ".wma", ".mka"}


def _whole(value: object) -> int | None:
    return value if type(value) is int else None


def _text(value: object) -> str | None:
    return value.lower() if isinstance(value, str) and value else None


__all__ = [
    "AudioOriginRepository",
    "ByteKey",
    "ByteState",
    "CopyTagWrite",
    "KnownFile",
    "MadeFile",
]
