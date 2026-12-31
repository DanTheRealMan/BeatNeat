"""What research found for a set of tracks, and which tracks it can research (0.9.9).

The Research page asks two questions about many tracks at once. Both are answered from the
Library's records in chunks of :data:`CHUNK` tracks, never track by track, and nothing is written.

* :func:`read_scope`: which of these tracks research can start with, by the rule of the run itself:
  identification needs a fingerprint. A track whose audio could not be fingerprinted is counted
  apart, because deep research can work from its tags. Tracks left out for another reason are
  counted too: the ones whose file the last scan could not reach, the ones that are no longer
  there (``db/left_out_files``), and the personal recordings.
* :func:`read_report`: how each track stands now, and what the proposals waiting in Review change.
  A research over a whole library reads only the tracks it finished again (:func:`read_tracks`,
  :meth:`ResearchReport.update`).

A proposal counts as ready only when Review shows it (``review_candidate_keys``): Review leaves
out one whose album is too unsure. "Nothing sure was found" is an answer only when every source
answered (``ResearchState.PARTLY`` otherwise).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.identification_service import research_tag_pairs
from beatneat.application.metadata_comparison import review_values_differ
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.inventory_scope import (
    ABSENT_AT_SCAN_REASONS,
    normalize_path,
    scope_expressions,
)
from beatneat.db.left_out_files import left_out_sql
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import review_candidate_keys
from beatneat.domain.library import InventoryFilter

CHUNK: Final = 400
# The fields of ``research_tag_pairs`` the page sums up, in its order.
_FIELDS: Final = ("title", "artist", "album", "date")
# Research has no answer for these yet: "Not identified yet" lists them.
_UNANSWERED: Final = ("not_started", "queued", "querying", "blocked", "failed")
# Research found nothing sure, and with one of these a source it asked gave no usable answer.
_NOTHING_SURE: Final = ("unresolved", "ambiguous")
_SOURCE_SILENT: Final = ("partial", "blocked", "failed_retryable", "failed_terminal")
# The stored reason of a track whose recording was found, but no album sure enough for Review.
NO_ALBUM: Final = (
    "The recording identity was found, but no verified original album was sure enough for Review."
)
_NONE: Final[Mapping[Path, str]] = MappingProxyType({})
_Song = InventoryRecordModel
_Proposal = IdentificationCandidateModel


class ResearchState(StrEnum):
    """How a track stands after research."""

    WAITING = "waiting"  # research runs or is paused and has not reached it
    READY = "ready"  # its proposal waits in Review
    RIGHT = "right"  # its tags already match, or its proposal is decided
    UNPLACED = "unplaced"  # research found nothing sure
    PARTLY = "partly"  # nothing sure, and a source gave no usable answer
    REJECTED = "rejected"  # its proposal was rejected in Review
    FINGERPRINT = "fingerprint"  # it has no fingerprint yet
    TAGS_ONLY = "tags_only"  # its audio could not be fingerprinted: only deep research can help
    FAILED = "failed"  # research could not finish it
    NEW = "new"  # never researched
    GONE = "gone"  # no longer in the Library


# The states the page's own table is for: Review has the rest.
ATTENTION: Final = (
    ResearchState.UNPLACED,
    ResearchState.REJECTED,
    ResearchState.PARTLY,
    ResearchState.FINGERPRINT,
    ResearchState.TAGS_ONLY,
    ResearchState.FAILED,
    ResearchState.NEW,
    ResearchState.GONE,
)

# Research can't start with these: they need a fingerprint first, only their tags can be used, or
# the Library has no file for them.
LEFT_OUT: Final = (ResearchState.FINGERPRINT, ResearchState.TAGS_ONLY, ResearchState.GONE)


@dataclass(frozen=True, slots=True)
class ResearchTrack:
    """One track: how it stands and why (a proposal's "Artist - Title", or the stored reason).
    ``changes``: each tag field its waiting proposal changes, with the value now and the new one."""

    path: Path
    state: ResearchState
    detail: str = ""
    changes: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class ResearchChange:
    """One tag field the waiting proposals change: on how many tracks, and the first as example."""

    field: str
    tracks: int
    current: str
    proposed: str


class ResearchReport:
    """How each track of a list stands, in the list's order. The counts are kept as tracks change,
    so a list of a whole library is never counted again while research goes through it."""

    __slots__ = ("_changed", "_changes", "_counts", "_rows", "tracks")

    def __init__(self, tracks: Iterable[ResearchTrack] = ()) -> None:
        self.tracks: list[ResearchTrack] = list(tracks)
        self._rows: dict[Path, int] = {}
        self._counts: Counter[ResearchState] = Counter()
        # The rows whose proposal changes each field.
        self._changed: dict[str, set[int]] = {field: set() for field in _FIELDS}
        self._changes: tuple[ResearchChange, ...] | None = None
        for row, track in enumerate(self.tracks):
            self._rows[track.path] = row
            self._add(row, track)
            pause_for_gui()

    def _add(self, row: int, track: ResearchTrack) -> None:
        self._counts[track.state] += 1
        for field, _current, _proposed in track.changes:
            self._changed[field].add(row)

    def update(self, tracks: Iterable[ResearchTrack]) -> bool:
        """Put these tracks, read again, in their places; False when nothing changed."""

        changed = False
        for track in tracks:
            row = self._rows.get(track.path)
            if row is None or (old := self.tracks[row]) == track:
                continue
            self._counts[old.state] -= 1
            for field, _current, _proposed in old.changes:
                self._changed[field].discard(row)
            self.tracks[row] = track
            self._add(row, track)
            changed = True
        if changed:
            self._changes = None
        return changed

    @property
    def changes(self) -> tuple[ResearchChange, ...]:
        """What the waiting proposals change, the field with the most tracks first."""

        if self._changes is None:
            found = []
            for field, rows in self._changed.items():
                if rows:
                    example = next(c for c in self.tracks[min(rows)].changes if c[0] == field)
                    found.append(ResearchChange(field, len(rows), example[1], example[2]))
            self._changes = tuple(sorted(found, key=lambda change: -change.tracks))
        return self._changes

    def paths(self, *states: ResearchState) -> tuple[Path, ...]:
        return tuple(track.path for track in self.tracks if track.state in states)

    def count(self, *states: ResearchState) -> int:
        return sum(self._counts[state] for state in states)


@dataclass(frozen=True, slots=True)
class ResearchScope:
    """Which tracks to research: ``ready`` can start now, ``without`` need a fingerprint first,
    and the audio of ``tags_only`` could not be fingerprinted (deep research can use their tags).
    ``again`` are those of ``ready`` and ``tags_only`` that were researched before
    (``unsettled``: without an answer).

    What is left out besides: ``gone`` are chosen tracks the Library can't find. Of a folder or
    the whole Library, ``missing`` counts the ones the last scan could not reach, and ``personal``
    the personal recordings, which are never researched. ``deleted`` counts the files somebody
    deleted or moved: there is nothing to research, so they stand against no "every track".
    ``moved``: chosen tracks BeatNeat renamed since, each with where it is now (that path is in
    ``ready`` or ``without``)."""

    ready: tuple[Path, ...] = ()
    without: tuple[Path, ...] = ()
    again: frozenset[Path] = frozenset()
    unsettled: frozenset[Path] = frozenset()
    tags_only: tuple[Path, ...] = ()
    gone: tuple[Path, ...] = ()
    missing: int = 0
    deleted: int = 0
    personal: int = 0
    moved: tuple[tuple[Path, Path], ...] = ()

    @property
    def paths(self) -> tuple[Path, ...]:
        return self.ready + self.without + self.tags_only + self.gone

    @property
    def total(self) -> int:
        return len(self.ready) + len(self.without) + len(self.tags_only) + len(self.gone)

    @property
    def not_found(self) -> int:
        return len(self.gone) + self.missing

    def not_listed(self, paths: Collection[Path]) -> int:
        """How many tracks without an answer a run of only these of its tracks leaves for the next
        one. Never goes through the whole scope: a click asks for it."""

        if len(paths) >= self.total:
            return 0
        settled = len(self.again) - len(self.unsettled)
        taken = sum(path not in self.again or path in self.unsettled for path in paths)
        return len(self.ready) + len(self.tags_only) - settled + len(self.without) - taken


def _tags_only(row: Any) -> bool:
    """The record says that the audio can't be fingerprinted
    (``fingerprint_service.has_unavailable_fingerprint_anchor``). Identification refuses such a
    track; deep research works from its tags."""

    return (
        row.fingerprint_state in {"failed", "too_short"} and row.current_fingerprint_id is not None
    )


_SCOPE_COLUMNS: Final = (
    _Song.path,
    _Song.normalized_path,
    _Song.fingerprint_state,
    _Song.current_fingerprint_id,
    _Song.identification_state,
    _Song.provider_lookup_state,
)


def _chunks(paths: Sequence[Path]) -> Iterator[tuple[tuple[Path, str], ...]]:
    for start in range(0, len(paths), CHUNK):
        yield tuple((path, normalize_path(path)) for path in paths[start : start + CHUNK])


def _in_library(session: Session, columns: Sequence[Any], keys: Sequence[str]) -> dict[str, Any]:
    """The record of each of these paths, by path. A track BeatNeat renamed since is found where
    it is now; one that is not in the Library, or that the last scan did not find, is left out."""

    query = select(*columns).where(_Song.status != "unavailable")
    found = {
        row.normalized_path: row
        for row in session.execute(query.where(_Song.normalized_path.in_(keys)))
    }
    if len(found) < len(keys):
        left = inventory_path_history
        away = [key for key in keys if key not in found]
        renamed = session.execute(
            query.add_columns(left.c.normalized_path.label("before"))
            .join(left, left.c.inventory_record_id == _Song.id)
            .where(left.c.normalized_path.in_(away))
            .order_by(left.c.sequence)  # the last one that left the path is the one meant
        )
        found.update((row.before, row) for row in renamed)
    return found


def _silent(row: Any) -> bool:
    """Research found nothing sure, and a source it asked gave no usable answer."""

    return row.identification_state in _NOTHING_SURE and row.provider_lookup_state in _SOURCE_SILENT


def _scope_of(rows: Iterable[Any]) -> ResearchScope:
    ready: list[Path] = []
    without: list[Path] = []
    tags_only: list[Path] = []
    again: set[Path] = set()
    unsettled: set[Path] = set()
    for row in rows:
        pause_for_gui()
        path = Path(row.path)
        # A path keeps its hash. Worked out here, off the GUI thread: the click that starts a
        # whole library puts every path into a set (1.8 s at 190,000 tracks).
        hash(path)
        if row.fingerprint_state == "ready":
            ready.append(path)
        elif _tags_only(row):
            tags_only.append(path)
        else:
            without.append(path)
            continue
        if row.identification_state != "not_started":
            again.add(path)
            if row.identification_state in _UNANSWERED or _silent(row):
                unsettled.add(path)
    return ResearchScope(
        tuple(ready), tuple(without), frozenset(again), frozenset(unsettled), tuple(tags_only)
    )


def read_scope(
    session_factory: SessionFactory,
    paths: Sequence[Path],
    *,
    progress: Callable[[int], None] | None = None,
) -> ResearchScope:
    """What research can do with exactly these tracks (``gone``: the ones the Library no longer
    has, or can't find)."""

    rows: dict[str, Any] = {}
    gone: list[Path] = []
    moved: list[tuple[Path, Path]] = []
    with session_factory() as session:
        for number, chunk in enumerate(_chunks(paths)):
            if progress is not None:
                progress(number * CHUNK)
            found = _in_library(session, _SCOPE_COLUMNS, [key for _path, key in chunk])
            for path, key in chunk:
                if (row := found.get(key)) is None:
                    gone.append(path)
                    continue
                rows[row.normalized_path] = row
                if row.normalized_path != key:
                    moved.append((path, Path(row.path)))
    return replace(_scope_of(rows.values()), gone=tuple(gone), moved=tuple(moved))


def _missing(session: Session, inventory_filter: InventoryFilter) -> tuple[int, int]:
    """How many of the filter's tracks the last scan did not find: the ones nothing is known of
    (their drive or folder did not answer, or the record does not say), and the ones that are gone
    (``db/left_out_files``). A file BeatNeat removed or renamed itself is no track of the Library
    any more (its record says so), so it is in neither.

    The filter can name folders and files that are not saved: what is not proven to be gone is
    counted there too."""

    everything = replace(inventory_filter, include_unavailable=True)
    unmarked = func.coalesce(_Song.error_message, "") == ""
    found, gone = session.execute(
        select(func.count(), func.count().filter(left_out_sql(session).gone)).where(
            _Song.status == "unavailable",
            or_(unmarked, _Song.error_message.in_(ABSENT_AT_SCAN_REASONS)),
            ~_Song.filename.startswith(".", autoescape=True),
            *scope_expressions(everything),
        )
    ).one()
    return int(found) - int(gone), int(gone)


def read_filtered_scope(
    session_factory: SessionFactory,
    inventory_filter: InventoryFilter,
    *,
    only_new: bool = False,
    progress: Callable[[int], None] | None = None,
    leave_out: Callable[[Any], object] | None = None,
) -> ResearchScope:
    """The Library's tracks inside ``inventory_filter``: all of them, or ``only_new`` those
    research has no answer for (never researched, or it could not finish them). ``leave_out``
    names the personal recordings, which stay out of research. The tracks that are left out are
    counted: ``missing``, ``deleted`` and ``personal``."""

    query: Any = select(
        *_SCOPE_COLUMNS, _Song.title, _Song.artist, _Song.album, _Song.album_artist, _Song.genre
    ).where(*scope_expressions(inventory_filter))
    if only_new:
        query = query.where(
            or_(
                _Song.identification_state.in_(_UNANSWERED),
                and_(
                    _Song.identification_state.in_(_NOTHING_SURE),
                    _Song.provider_lookup_state.in_(_SOURCE_SILENT),
                ),
            ),
            _Song.review_state == "not_ready",
        )
    personal = 0

    def researched(rows: Iterable[Any]) -> Iterator[Any]:
        nonlocal personal
        for count, row in enumerate(rows):
            if progress is not None and not count % CHUNK:
                progress(count)
            if leave_out is not None and leave_out(row):
                personal += 1
            else:
                yield row

    with session_factory() as session:
        missing = deleted = 0
        if not inventory_filter.include_unavailable:
            missing, deleted = _missing(session, inventory_filter)
        # In parts: reading every row in one go holds the window up for most of a second.
        rows = session.execute(query.order_by(_Song.normalized_path)).yield_per(CHUNK)
        scope = _scope_of(researched(rows))
        return replace(scope, missing=missing, deleted=deleted, personal=personal)


def _state(row: Any) -> ResearchState:
    if row.review_state == "required":
        return ResearchState.READY
    if row.review_state == "rejected":
        return ResearchState.REJECTED
    if row.review_state == "approved" or row.identification_state == "identified":
        return ResearchState.RIGHT
    if row.identification_state in _NOTHING_SURE:
        return ResearchState.PARTLY if _silent(row) else ResearchState.UNPLACED
    tags_only = _tags_only(row)
    if row.fingerprint_state != "ready" and not tags_only:
        return ResearchState.FINGERPRINT
    if row.identification_state in {"blocked", "failed"}:
        return ResearchState.FAILED
    return ResearchState.TAGS_ONLY if tags_only else ResearchState.NEW


_REPORT_COLUMNS: Final = (
    _Song.id,
    _Song.normalized_path,
    _Song.fingerprint_state,
    _Song.current_fingerprint_id,
    _Song.provider_lookup_state,
    _Song.identification_state,
    _Song.review_state,
    _Song.unresolved_reason,
    _Song.title,
    _Song.artist,
    _Song.album,
    _Song.date,
)


def _shown_proposals(session: Session, record_ids: tuple[int, ...]) -> dict[int, Any]:
    """The proposal Review shows for each of these tracks that wait for a decision. A track
    without one here is not in Review."""

    keys = review_candidate_keys(record_ids).subquery()
    rows = session.execute(
        select(
            keys.c.record_id,
            _Proposal.provider,
            _Proposal.title,
            _Proposal.artist,
            _Proposal.album,
            _Proposal.release_date,
            _Proposal.original_release_date,
        )
        .join(_Proposal, _Proposal.id == keys.c.candidate_id)
        .where(keys.c.candidate_status == "proposed")
    )
    return {row.record_id: row for row in rows}


def _hidden(path: Path, song: Any) -> ResearchTrack:
    """A track whose proposal Review leaves out: no album is sure enough."""

    return ResearchTrack(path, ResearchState.UNPLACED, song.unresolved_reason or NO_ALBUM)


def _ready(path: Path, song: Any, proposal: Any, *, plain_punctuation: bool) -> ResearchTrack:
    pairs = research_tag_pairs(proposal, song, plain_punctuation=plain_punctuation)
    changes = tuple(
        (field, current or "", proposed or "")
        for field, (current, proposed) in zip(_FIELDS, pairs, strict=False)
        if review_values_differ(current, proposed)
    )
    detail = f"{proposal.artist} — {proposal.title}"
    return ResearchTrack(path, ResearchState.READY, detail, changes)


def read_tracks(
    session_factory: SessionFactory,
    paths: Sequence[Path],
    *,
    plain_punctuation: bool = True,
    left_out: Mapping[Path, str] = _NONE,
) -> tuple[ResearchTrack, ...]:
    """How each of ``paths`` stands, in their order. ``left_out``: why a run could not even start
    with a track. It says so of the ones whose record has no word about it."""

    tracks: list[ResearchTrack] = []
    with session_factory() as session:
        for chunk in _chunks(paths):
            songs = _in_library(session, _REPORT_COLUMNS, [key for _path, key in chunk])
            in_review = tuple(row.id for row in songs.values() if row.review_state == "required")
            proposals = _shown_proposals(session, in_review) if in_review else {}
            for path, key in chunk:
                pause_for_gui()
                song = songs.get(key)
                if song is None:
                    tracks.append(ResearchTrack(path, ResearchState.GONE))
                    continue
                state = _state(song)
                if state is ResearchState.NEW and path in left_out:
                    tracks.append(ResearchTrack(path, ResearchState.FAILED, left_out[path]))
                elif state is not ResearchState.READY:
                    tracks.append(ResearchTrack(path, state, song.unresolved_reason or ""))
                elif (proposal := proposals.get(song.id)) is None:
                    tracks.append(_hidden(path, song))
                else:
                    tracks.append(_ready(path, song, proposal, plain_punctuation=plain_punctuation))
    return tuple(tracks)


def read_report(
    session_factory: SessionFactory,
    paths: Sequence[Path],
    waiting: frozenset[Path] = frozenset(),
    *,
    plain_punctuation: bool = True,
    left_out: Mapping[Path, str] = _NONE,
) -> ResearchReport:
    """How each of ``paths`` stands (``left_out``: as in :func:`read_tracks`). ``waiting`` are the
    tracks a running or paused research has not reached: they are waiting, whatever an earlier
    research said, so they are not read."""

    reached = tuple(path for path in paths if path not in waiting) if waiting else paths
    read = read_tracks(
        session_factory, reached, plain_punctuation=plain_punctuation, left_out=left_out
    )
    if not waiting:
        return ResearchReport(read)
    found = {track.path: track for track in read}
    return ResearchReport(
        found.get(path) or ResearchTrack(path, ResearchState.WAITING) for path in paths
    )


__all__ = [
    "ATTENTION",
    "CHUNK",
    "LEFT_OUT",
    "NO_ALBUM",
    "ResearchChange",
    "ResearchReport",
    "ResearchScope",
    "ResearchState",
    "ResearchTrack",
    "read_filtered_scope",
    "read_report",
    "read_scope",
    "read_tracks",
]
