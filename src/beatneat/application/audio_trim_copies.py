"""Find another copy of each song in the library, from stored facts only (0.9.1).

The first stage of **Trim song starts and ends** for radio recordings. Files of one song (the same
MusicBrainz recording, or the same artist and title without its labels) are compared by the
fingerprints the library already holds: where the longest agreement of two fingerprints lies says
how many seconds one file plays before the other's song begins. With both lengths that gives what a
file has at its end too. No file is read.

:func:`line_up_songs` compares each song's files in worker processes, every worker on its own
read-only connection, and :func:`choose_copy` picks the other copy a file is measured against.
Another copy with the same start or end is kept as a guard: what two copies share belongs to the
song. NumPy is the optional audio-analysis add-on; without it nothing here runs.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import bindparam, func, select, text, type_coerce
from sqlalchemy.orm import Session
from sqlalchemy.types import NullType

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import ordered_map, worker_processes
from beatneat.application.release_policy import (
    looks_like_live_album_title,
    looks_like_remix_album_title,
)
from beatneat.application.worker_reads import worker_database, worker_session_factory
from beatneat.audio.media import is_hidden_or_staging_name
from beatneat.db.compressed_text import CompressedTextError, decode
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.domain import duplicate_copies as copies
from beatneat.domain.chromaprint import (
    MATCH_BIT_ERROR_RATE,
    MIN_OVERLAP_ITEMS,
    SECONDS_PER_ITEM,
    PackedFingerprint,
    decompress_packed,
)
from beatneat.domain.trim_evidence import LENGTH_MATCH_SECONDS, MINIMUM_EXTRA_SECONDS

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

# The longest lead-in that is looked for, and the most two files of one song may differ.
_SEARCH_SECONDS: Final = 60.0
_LENGTHS_WITHIN_SECONDS: Final = 90.0
# A song with more files than this is a common title, not copies.
_LARGEST_GROUP: Final = 60
_COMPARED_FROM: Final = 40
_COARSE_STEP: Final = 11
_REFINED: Final = 4
_PROCESSES: Final = 4
_CHUNK_FILES: Final = 400
_BATCH: Final = 400
# So many files or fewer bring only their folders and what can be a copy of them.
FEW_FILES: Final = 500
_GONE: Final = ("unavailable", "missing", "error")
# Two files that agree within these are one rip, saved twice: they prove nothing to each other.
_TWIN_START_SECONDS: Final = 0.15
_TWIN_END_SECONDS: Final = 0.3
_TWIN_BIT_ERROR: Final = 0.02
_SAME_START_SECONDS: Final = 1.0
_SAME_END_SECONDS: Final = 1.5
_AGREEING_END_SECONDS: Final = 3.0
_LOSSLESS: Final = (".flac", ".wav", ".aif", ".aiff", ".ape", ".wv")


@dataclass(frozen=True, slots=True)
class Song:
    """One Library file with the stored facts the finder uses."""

    track_id: int
    path: str
    key: str
    size_bytes: int
    modified_time_ns: int
    title: str | None
    artist: str | None
    album: str | None
    track_number: int | None
    disc_number: int | None
    genre: str | None
    seconds: float | None
    bit_rate: int | None
    fingerprinted: bool

    @property
    def folder(self) -> str:
        return self.key.rpartition("\\")[0] or self.key.rpartition("/")[0]

    @property
    def name(self) -> str:
        return self.path.replace("/", "\\").rpartition("\\")[2]

    @property
    def versions(self) -> frozenset[str]:
        return copies.version_words(
            self.title,
            album_live=looks_like_live_album_title(self.album),
            album_remix=looks_like_remix_album_title(self.album),
        )


def same_version(first: Song, second: Song) -> bool:
    """Whether nothing says that these are two versions of a song: the same title with the same
    labels, whatever they say ("(Intro)", "- 12\" Version", none), and the same labels in brackets
    in the file names."""

    return (
        first.versions == second.versions
        and copies.title_key(first.title) == copies.title_key(second.title)
        and copies.bracket_labels(first.name) == copies.bracket_labels(second.name)
    )


@dataclass(frozen=True, slots=True)
class LinedUp:
    """``file`` plays ``extra_start`` seconds before the song of ``copy`` begins (negative: it
    begins inside it), and ``extra_end`` seconds after it ends."""

    file: int
    copy: int
    bit_error: float
    extra_start: float
    extra_end: float


@dataclass(frozen=True, slots=True)
class ChosenCopy:
    """What the other copies of a song say about one file. ``track_id`` is the other copy to
    measure it against, or None when they all begin and end where it does."""

    track_id: int | None
    extra_start: float
    extra_end: float
    agreeing: int
    other_copy_start: bool
    other_copy_end: bool


def load_songs(session: Session, wanted: frozenset[int] | None = None) -> list[Song]:
    """The files the Library can read now, by path: every one, or for a few ``wanted`` ones those
    with the files in their folders and the ones that can be copies of them."""

    table = InventoryRecordModel
    statement = select(
        table.id,
        table.path,
        table.normalized_path,
        table.size_bytes,
        table.modified_time_ns,
        table.title,
        table.artist,
        table.album,
        table.track_number,
        table.disc_number,
        table.genre,
        table.duration_seconds,
        table.bitrate,
        table.fingerprint_state,
    ).where(table.status.not_in(_GONE))
    if wanted is None or len(wanted) > FEW_FILES:
        rows = session.execute(
            statement.order_by(table.normalized_path).execution_options(yield_per=5_000)
        )
        return _songs(rows)
    ids = sorted(_related(session, wanted))
    few: list[Song] = []
    for batch in batched(ids, _BATCH):
        few.extend(_songs(session.execute(statement.where(table.id.in_(batch)))))
    return sorted(few, key=lambda song: song.key)


def unread_files(session: Session, wanted: frozenset[int]) -> list[str]:
    """The wanted files that the last scan could not read: nothing in the Library says what they
    hold."""

    table = InventoryRecordModel
    return [
        path
        for track, path, name in session.execute(
            select(table.id, table.path, table.filename)
            .where(table.status == "error")
            .order_by(table.normalized_path)
        )
        if track in wanted and not is_hidden_or_staging_name(name)
    ]


def _related(session: Session, wanted: frozenset[int]) -> set[int]:
    """The wanted files, the ones in their folders, and every file with the same act and loose
    title or with exactly the same title (it can be the same recording under another name)."""

    table = InventoryRecordModel
    ids = set(wanted)
    folders: set[str] = set()
    titles: set[str] = set()
    names: dict[str, set[str]] = defaultdict(set)
    for batch in batched(sorted(wanted), _BATCH):
        for key, title, artist in session.execute(
            select(table.normalized_path, table.title, table.artist).where(table.id.in_(batch))
        ):
            separator = "\\" if "\\" in key else "/"
            folders.add(key.rpartition(separator)[0] + separator)
            act, loose = copies.artist_key(artist), copies.loose_title_key(title)
            if act and loose:
                names[act].add(loose)
            if title:
                titles.add(title)
    for folder in sorted(folders):
        # The index gives everything below the folder; only its own files are kept.
        beyond = folder[:-1] + chr(ord(folder[-1]) + 1)
        ids.update(
            session.scalars(
                select(table.id).where(
                    table.normalized_path > folder,
                    table.normalized_path < beyond,
                    func.instr(func.substr(table.normalized_path, len(folder) + 1), folder[-1])
                    == 0,
                )
            )
        )
    same_title = func.coalesce(table.title, "")
    for some in batched(sorted(titles), _BATCH):
        ids.update(session.scalars(select(table.id).where(same_title.in_(some))))
    credit = func.coalesce(table.artist, "")
    spelled = [
        artist
        for artist in session.scalars(select(credit).distinct())
        if copies.artist_key(artist) in names
    ]
    for some in batched(spelled, _BATCH):
        for track, artist, title in session.execute(
            select(table.id, table.artist, table.title).where(credit.in_(some))
        ):
            pause_for_gui()
            if copies.loose_title_key(title) in names[copies.artist_key(artist)]:
                ids.add(track)
    return ids


def _songs(rows: Iterable[Any]) -> list[Song]:
    """The rows as songs. A hidden file is none, such as the original or the new file that a repair
    keeps beside a song for a moment; scans leave them out too."""

    found: list[Song] = []
    for row in rows:
        pause_for_gui()
        song = Song(
            row.id,
            row.path,
            row.normalized_path,
            row.size_bytes,
            row.modified_time_ns,
            row.title,
            row.artist,
            row.album,
            row.track_number,
            row.disc_number,
            row.genre,
            row.duration_seconds,
            row.bitrate,
            row.fingerprint_state == "ready",
        )
        if not is_hidden_or_staging_name(song.name):
            found.append(song)
    return found


def recording_ids(session: Session, tracks: Sequence[int] | None = None) -> dict[int, str]:
    """Each file's MusicBrainz recording: the applied proposal's, else its current first one.
    ``tracks``: only for these few files."""

    candidate = IdentificationCandidateModel
    table = InventoryRecordModel
    found: dict[int, str] = {}
    current = (
        select(candidate.inventory_record_id, candidate.provider_recording_id)
        .join(table, table.id == candidate.inventory_record_id)
        .where(
            candidate.identification_run_id == table.current_identification_run_id,
            candidate.rank == 1,
            candidate.provider_recording_id.is_not(None),
        )
    )
    applied = select(candidate.inventory_record_id, candidate.provider_recording_id).where(
        candidate.status == "applied", candidate.provider_recording_id.is_not(None)
    )
    asked = [current, applied]
    if tracks is not None:
        asked = [
            statement.where(candidate.inventory_record_id.in_(batch))
            for statement in asked
            for batch in batched(tracks, _BATCH)
        ]
    for statement in asked:
        for track_id, recording in session.execute(statement):
            pause_for_gui()
            value = str(recording).strip().casefold()
            if value:
                found[int(track_id)] = value
    return found


def recording_seconds(session: Session, recordings: Iterable[str]) -> dict[str, float]:
    """The length MusicBrainz gives for each recording, from the answers already kept."""

    keys = sorted({f"recording:normalized-v7:{value}" for value in recordings})
    found: dict[str, float] = {}
    statement = text(
        "SELECT cache_key, payload FROM provider_cache_entries "
        "WHERE provider = 'musicbrainz' AND cache_key IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    for batch in batched(keys, _BATCH):
        for key, payload in session.execute(statement, {"ids": list(batch)}):
            pause_for_gui()
            try:
                document = json.loads(_stored_text(payload))
            except ValueError:
                continue
            length = document.get("length") if isinstance(document, dict) else None
            if isinstance(length, int) and length > 0:
                found[str(key).rpartition(":")[2]] = length / 1000
    return found


def _stored_text(value: str | bytes | None) -> str:
    """The text of a value as the database holds it. It is read here and not by the column, so
    a damaged one costs its own file only: it counts as empty."""

    if value is None:
        return ""
    try:
        return decode(value)
    except (CompressedTextError, TypeError):
        return ""


def song_groups(songs: Sequence[Song], recordings: Mapping[int, str]) -> list[tuple[int, ...]]:
    """The files that may be one song, by their place in ``songs``."""

    by_name: dict[tuple[str, str], list[int]] = defaultdict(list)
    by_recording: dict[str, list[int]] = defaultdict(list)
    for index, song in enumerate(songs):
        pause_for_gui()
        if not song.fingerprinted or not song.seconds:
            continue
        artist, title = copies.artist_key(song.artist), copies.loose_title_key(song.title)
        if artist and title:
            by_name[(artist, title)].append(index)
        recording = recordings.get(song.track_id)
        if recording is not None:
            by_recording[recording].append(index)
    found = {
        tuple(group)
        for group in (*by_name.values(), *by_recording.values())
        if 2 <= len(group) <= _LARGEST_GROUP
    }
    return sorted(found)


def line_up_songs(
    session_factory: Any,
    songs: Sequence[Song],
    groups: Sequence[tuple[int, ...]],
    *,
    wanted: frozenset[int] | None = None,
    processes: int = 0,
    is_cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int], None] | None = None,
) -> dict[int, list[LinedUp]]:
    """Each file's agreements with the other files of its song, by track id. ``wanted`` limits
    the answer to those files (None: every one)."""

    pairs: list[tuple[tuple[int, float], tuple[int, float]]] = []
    seen: set[tuple[int, int]] = set()
    for group in groups:
        pause_for_gui()
        members = sorted((songs[index] for index in group), key=lambda song: song.seconds or 0.0)
        for place, shorter in enumerate(members):
            for longer in members[place + 1 :]:
                first, second = longer.seconds or 0.0, shorter.seconds or 0.0
                if first - second > _LENGTHS_WITHIN_SECONDS:
                    break
                if wanted is not None and not wanted & {longer.track_id, shorter.track_id}:
                    continue
                if (longer.track_id, shorter.track_id) in seen:
                    continue
                seen.add((longer.track_id, shorter.track_id))
                pairs.append(((longer.track_id, first), (shorter.track_id, second)))
    del seen
    chunks = list(_chunks(pairs))
    database = worker_database(session_factory)
    found: dict[int, list[LinedUp]] = defaultdict(list)
    work: Iterator[list[LinedUp]]
    if database is None:
        work = (_compare_chunk(chunk, session_factory=session_factory) for chunk in chunks)
    else:
        work = ordered_map(
            _CompareIn(database),
            chunks,
            processes=min(_PROCESSES, worker_processes(processes)),
            chunk_size=1,
            minimum_items=2,
            pause=pause_for_gui,
            should_stop=is_cancelled,
        )
    for done, lined_up in enumerate(work, 1):
        if is_cancelled():
            break
        for one in lined_up:
            if wanted is None or one.file in wanted:
                found[one.file].append(one)
            if wanted is None or one.copy in wanted:
                found[one.copy].append(
                    LinedUp(one.copy, one.file, one.bit_error, -one.extra_start, -one.extra_end)
                )
        if progress is not None:
            progress(done, len(chunks))
    return dict(found)


type _Pair = tuple[tuple[int, float], tuple[int, float]]


def _chunks(pairs: Sequence[_Pair]) -> Iterator[tuple[_Pair, ...]]:
    """Pairs of neighbouring songs together, so a worker reads each fingerprint about once."""

    chunk: list[_Pair] = []
    files: set[int] = set()
    for pair in pairs:
        chunk.append(pair)
        files.update((pair[0][0], pair[1][0]))
        if len(files) >= _CHUNK_FILES:
            yield tuple(chunk)
            chunk, files = [], set()
    if chunk:
        yield tuple(chunk)


@dataclass(frozen=True, slots=True)
class _CompareIn:
    """The work of one worker process, on its own read-only connection."""

    database: str

    def __call__(self, chunk: tuple[_Pair, ...]) -> list[LinedUp]:
        return _compare_chunk(chunk, session_factory=worker_session_factory(self.database))


def _compare_chunk(chunk: Sequence[_Pair], *, session_factory: Any) -> list[LinedUp]:
    wanted = sorted({track for pair in chunk for track, _seconds in pair})
    algorithms: dict[int, int] = {}
    arrays: dict[int, NDArray[np.uint32]] = {}
    with session_factory() as session:
        for batch in batched(wanted, _BATCH):
            for track_id, own, shared in session.execute(
                select(
                    InventoryRecordModel.id,
                    type_coerce(InventoryRecordModel.fingerprint_stored, NullType()),
                    type_coerce(FingerprintModel.fingerprint_payload, NullType()),
                )
                .outerjoin(
                    FingerprintModel,
                    FingerprintModel.id == InventoryRecordModel.current_fingerprint_id,
                )
                .where(InventoryRecordModel.id.in_(batch))
            ):
                found = decompress_packed(_stored_text(own or shared))
                if found is not None and found.count >= MIN_OVERLAP_ITEMS:
                    algorithms[track_id] = found.algorithm
                    arrays[track_id] = _array(found)
    lined_up: list[LinedUp] = []
    for (longer, first), (shorter, second) in chunk:
        if longer not in arrays or shorter not in arrays:
            continue
        if algorithms[longer] != algorithms[shorter]:
            continue
        best = line_up(arrays[longer], arrays[shorter])
        if best is None or best[0] > MATCH_BIT_ERROR_RATE:
            continue
        start = best[1] * SECONDS_PER_ITEM
        lined_up.append(
            LinedUp(
                longer,
                shorter,
                round(best[0], 4),
                round(start, 2),
                round(first - second - start, 2),
            )
        )
    return lined_up


def _array(found: PackedFingerprint) -> NDArray[np.uint32]:
    import numpy as np

    return np.frombuffer(found.packed.to_bytes(4 * found.count, "little"), dtype="<u4")


def line_up(first: NDArray[np.uint32], second: NDArray[np.uint32]) -> tuple[float, int] | None:
    """The best alignment of two fingerprints within a minute either way: the share of
    differing bits, and how many items later the second one's audio lies in the first.

    Every offset is scored on one item in eleven, the best few at full resolution."""

    import numpy as np

    reach = round(_SEARCH_SECONDS / SECONDS_PER_ITEM)
    low = -min(reach, len(second) - MIN_OVERLAP_ITEMS)
    high = min(reach, len(first) - MIN_OVERLAP_ITEMS)
    if low > 0 or high < 0:
        return None
    offsets = np.arange(low, high + 1)
    picked = np.arange(min(_COMPARED_FROM, len(second) // 4), len(second), _COARSE_STEP)
    places = offsets[:, None] + picked[None, :]
    inside = (places >= 0) & (places < len(first))
    there = first[np.clip(places, 0, len(first) - 1)] ^ second[picked][None, :]
    # An item outside the other print counts as unrelated audio: half of its bits differ.
    errors = np.where(inside, np.bitwise_count(there).astype(np.int32), 16).sum(axis=1)
    best: tuple[float, int] | None = None
    for index in np.argsort(errors, kind="stable")[:_REFINED]:
        for offset in range(int(offsets[index]) - 1, int(offsets[index]) + 2):
            skip, lead = max(0, offset), max(0, -offset)
            overlap = min(len(first) - skip, len(second) - lead)
            if overlap < MIN_OVERLAP_ITEMS:
                continue
            differing = np.bitwise_count(
                first[skip : skip + overlap] ^ second[lead : lead + overlap]
            )
            rate = float(differing.sum()) / (32 * overlap)
            if best is None or rate < best[0]:
                best = rate, offset
    return best


def choose_copy(
    song: Song,
    lined_up: Sequence[LinedUp],
    songs: Mapping[int, Song],
    seconds: float | None,
) -> ChosenCopy | None:
    """The other copy to measure ``song`` against, or None when there is no other copy.
    ``seconds``: the recording's own length."""

    others: list[tuple[LinedUp, Song]] = []
    for one in lined_up:
        other = songs.get(one.copy)
        if other is None:
            continue
        twin = (
            abs(one.extra_start) <= _TWIN_START_SECONDS
            and abs(one.extra_end) <= _TWIN_END_SECONDS
            and one.bit_error <= _TWIN_BIT_ERROR
            and other.bit_rate == song.bit_rate
        )
        if not twin:
            others.append((one, other))
    if not others:
        return None
    same_start = any(abs(one.extra_start) <= _SAME_START_SECONDS for one, _ in others)
    same_end = any(abs(one.extra_end) <= _SAME_END_SECONDS for one, _ in others)
    usable = [
        (one, other)
        for one, other in others
        if (one.extra_start >= MINIMUM_EXTRA_SECONDS and not same_start)
        or (one.extra_end >= MINIMUM_EXTRA_SECONDS and not same_end)
    ]
    if not usable:
        return ChosenCopy(None, 0.0, 0.0, 0, same_start, same_end)

    def agreeing(one: LinedUp) -> int:
        return sum(
            abs(one.extra_start - other.extra_start) <= _SAME_START_SECONDS
            and abs(one.extra_end - other.extra_end) <= _AGREEING_END_SECONDS
            for other, _ in usable
        )

    def worth(item: tuple[LinedUp, Song]) -> tuple[object, ...]:
        one, other = item
        return (
            same_version(song, other),
            seconds is not None and abs((other.seconds or 0.0) - seconds) <= LENGTH_MATCH_SECONDS,
            agreeing(one),
            other.key.endswith(_LOSSLESS),
            other.bit_rate or 0,
            -one.bit_error,
            -one.copy,
        )

    best, _ = max(usable, key=worth)
    return ChosenCopy(
        best.copy, best.extra_start, best.extra_end, agreeing(best), same_start, same_end
    )


__all__ = [
    "FEW_FILES",
    "ChosenCopy",
    "LinedUp",
    "Song",
    "choose_copy",
    "line_up",
    "line_up_songs",
    "load_songs",
    "recording_ids",
    "recording_seconds",
    "same_version",
    "song_groups",
    "unread_files",
]
