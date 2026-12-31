"""Read saved mood readings with their songs, thousands at a time (0.9.10).

``mood_observations.py`` keeps one current reading for a track and confirms its bands. This module
only reads: the Mood tool lists the readings in groups and draws a whole Library of them on a map.
Every reading is in exactly one group (:data:`GROUPS`):

* ``tagged``: the file has a mood tag, so nothing is filled in.
* ``suggested``: the measurement was sure of a mood word.
* ``to_confirm``: a sure Energy or Feel band that nobody confirmed for playlists yet. With the
  low-confidence queue on, an unsure band waits here too.
* ``confirmed``: the person confirmed a band.
* ``unknown``: the rest, and in a run the tracks that could not be measured.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.db.left_out_files import left_out_scope, left_out_sql
from beatneat.db.models import (
    InventoryRecordModel,
    TrackMeasurementModel,
    TrackMoodObservationModel,
)
from beatneat.db.track_measurements import MOOD, measurable_format
from beatneat.domain.mood_review import MoodGroup

GROUPS: Final[tuple[MoodGroup, ...]] = (
    "suggested",
    "to_confirm",
    "confirmed",
    "unknown",
    "tagged",
)
# A run read the track, but its reading is gone: the file changed afterwards.
CHANGED: Final = "source_changed"
_HAS_TAG: Final = "existing_mood"
_READ: Final = frozenset({"measured", _HAS_TAG, "abstained"})
# Why a track that a run listed has no reading now.
_WHY_OF_RUN: Final = """CASE
    WHEN listed.outcome = 'existing_mood' OR listed.outcome NOT IN ('measured', 'abstained')
      THEN listed.outcome
    WHEN EXISTS (SELECT 1 FROM inventory_records AS gone WHERE gone.id = listed.inventory_id
                 AND gone.status = 'unavailable') THEN 'unavailable'
    ELSE 'source_changed' END"""

# ``playlist_moods`` is the JSON list of the file's mood tags once they were read. Before that the
# last measurement knows whether it saw one.
_GROUP: Final = """CASE
    WHEN CASE WHEN song.playlist_audio_ready THEN coalesce(song.playlist_moods, '[]') <> '[]'
              ELSE {outcome} IS 'existing_mood' END THEN 'tagged'
    WHEN reading.mood IS NOT NULL THEN 'suggested'
    WHEN (reading.energy_band IS NOT NULL AND reading.confirmed_energy IS NULL)
      OR (reading.valence_band IS NOT NULL AND reading.confirmed_valence IS NULL)
      OR (:unsure AND (
            (reading.energy_confidence IS NOT NULL AND reading.energy_band IS NULL
             AND reading.confirmed_energy IS NULL)
         OR (reading.valence_confidence IS NOT NULL AND reading.valence_band IS NULL
             AND reading.confirmed_valence IS NULL)))
      THEN 'to_confirm'
    WHEN reading.confirmed_energy IS NOT NULL OR reading.confirmed_valence IS NOT NULL
      THEN 'confirmed'
    ELSE 'unknown' END"""

# Every saved reading of an available song, by its Library number.
_SAVED: Final = (
    "reading.track_id",
    "last.outcome",
    "FROM track_mood_observations AS reading "
    "CROSS JOIN inventory_records AS song ON song.id = reading.track_id "
    "LEFT JOIN track_measurements AS last ON last.track_id = song.id AND last.kind = 'mood' "
    "WHERE song.status IN ('ok', 'no_id3') AND reading.track_id > :after",
    "song.path",
)
# The tracks of one measurement, in its order, with what the Library knows of them now.
_OF_RUN: Final = (
    "listed.ordinal",
    "listed.outcome",
    "FROM tempo_key_batch_tracks AS listed "
    "LEFT JOIN inventory_records AS song ON song.id = listed.inventory_id "
    "AND song.status IN ('ok', 'no_id3') "
    "LEFT JOIN track_mood_observations AS reading ON reading.track_id = song.id "
    "WHERE listed.run_id = :run AND listed.outcome IS NOT NULL AND listed.ordinal > :after",
    "coalesce(song.path, listed.path)",
)


@dataclass(frozen=True, slots=True)
class MoodReadingRow:
    """One song with its saved reading. ``place`` is where the next page goes on from."""

    place: int
    track_id: int | None
    review_id: str | None
    path: str
    title: str | None
    artist: str | None
    album: str | None
    group: MoodGroup
    energy_raw: float | None
    energy_band: str | None
    energy_confidence: float | None
    confirmed_energy: str | None
    valence_raw: float | None
    valence_band: str | None
    valence_confidence: float | None
    confirmed_valence: str | None
    mood: str | None
    mood_confidence: float | None
    # The first mood tag of the file, as playlists compare it; "" when it was not read yet.
    mood_tag: str | None
    # Why a track of a run has no reading ("too_short_or_unknown", "decode_failed", ...).
    outcome: str | None


def read_moods(
    session: Session,
    *,
    run_id: str | None,
    group: MoodGroup | None,
    after: int,
    limit: int,
    unsure: bool,
) -> list[MoodReadingRow]:
    """The next ``limit`` readings after ``after``."""

    place, outcome, source, path = _SAVED if run_id is None else _OF_RUN
    grouped = _GROUP.format(outcome=outcome)
    chosen = f" AND {grouped} = :chosen" if group is not None else ""
    rows = session.execute(
        text(
            f"SELECT {place}, reading.track_id, reading.review_id, {path}, "  # nosec B608
            f"song.title, song.artist, song.album, {grouped}, "
            "reading.energy_raw, reading.energy_band, reading.energy_confidence, "
            "reading.confirmed_energy, reading.valence_raw, reading.valence_band, "
            "reading.valence_confidence, reading.confirmed_valence, reading.mood, "
            "reading.mood_confidence, "
            "CASE WHEN song.playlist_audio_ready AND json_valid(song.playlist_moods) "
            f"THEN json_extract(song.playlist_moods, '$[0]') END, {_why(run_id)} "
            f"{source}{chosen} ORDER BY {place} LIMIT :limit"
        ),
        {
            "run": run_id,
            "after": after,
            "limit": limit,
            "unsure": unsure,
            "chosen": group,
        },
    )
    return [_row(tuple(row)) for row in rows]


def _row(values: tuple[Any, ...]) -> MoodReadingRow:
    pause_for_gui()  # The window reads its whole Library this way.
    *facts, tag, outcome = values
    _place, _track, review, _path, _title, _artist, _album, group, *_axes = facts
    if review is not None:
        outcome = None
    elif outcome == _HAS_TAG:
        outcome = CHANGED
    shown_tag = (tag or "") if group == "tagged" else None
    fields: tuple[Any, ...] = (*facts, shown_tag, outcome)
    return MoodReadingRow(*fields)


@dataclass(frozen=True, slots=True)
class MoodCounts:
    """How many readings each group has, and what has none."""

    groups: dict[MoodGroup, int]
    # Tracks that a measurement read. With the ``unread`` ones they are all that were asked for.
    read: int
    # Tracks without a reading, by the reason: an outcome of the measurement, "source_changed",
    # "unavailable", "unsupported_format", "not_reached" (the measurement ended before them) or
    # "not_measured".
    unread: dict[str, int]
    # Tracks that were read, have no mood tag and no clear mood.
    without_mood: int


def count_moods(session: Session, *, run_id: str | None, unsure: bool) -> MoodCounts:
    """Count the readings. The saved readings of the whole Library also say how many of its
    tracks have none."""

    _place, outcome, source, _path = _SAVED if run_id is None else _OF_RUN
    found = session.execute(
        text(
            f"SELECT {_GROUP.format(outcome=outcome)} AS chip, "  # nosec B608
            f"CASE WHEN reading.review_id IS NULL THEN {_why(run_id)} END AS why, count(*) "
            f"{source} GROUP BY chip, why"
        ),
        {"run": run_id, "after": 0, "unsure": unsure},
    )
    groups: dict[MoodGroup, int] = dict.fromkeys(GROUPS, 0)
    unread: Counter[str] = Counter()
    read = without_mood = 0
    for name, why, number in found:
        groups[name] += int(number)
        if why == _HAS_TAG and name == "tagged":
            read += int(number)  # too short to read, but its tag says it all
        elif why is not None:
            unread[CHANGED if why == _HAS_TAG else str(why)] += int(number)
        else:
            read += int(number)
            without_mood += 0 if name in {"suggested", "tagged"} else int(number)
    unread.update(_never_read(session) if run_id is None else _not_reached(session, run_id))
    return MoodCounts(groups, read, dict(sorted(unread.items())), without_mood)


def _why(run_id: str | None) -> str:
    return "NULL" if run_id is None else _WHY_OF_RUN


def _not_reached(session: Session, run_id: str) -> dict[str, int]:
    waiting = session.scalar(
        text("SELECT count(*) FROM tempo_key_batch_tracks WHERE run_id = :run AND outcome IS NULL"),
        {"run": run_id},
    )
    return {"not_reached": int(waiting)} if waiting else {}


def _never_read(session: Session) -> dict[str, int]:
    """The Library's tracks that no saved reading lists. A file that is gone is no longer one of
    them. One that the last scan could not reach is (``db/left_out_files``)."""

    song, last = InventoryRecordModel, TrackMeasurementModel
    reading = TrackMoodObservationModel
    gone, listed = song.status == "unavailable", song.status.in_(("ok", "no_id3"))
    # The index of the status finds them: a measured Library reads few of its wide rows. The outer
    # joins, and no condition after them, keep SQLite from starting at the Library again.
    read = select(reading.track_id).where(reading.track_id == song.id).exists()
    open_songs = (
        select(song.id).where(or_(~listed, ~read)).cte("open_songs").prefix_with("MATERIALIZED")
    )
    why = case(
        (~and_(*left_out_scope(session, song)), None),
        (left_out_sql(session, song, in_scope=True).unreachable, "unavailable"),
        (gone, None),
        (~listed, "read_failed"),
        (last.outcome.not_in(_READ), last.outcome),
        (~measurable_format(), "unsupported_format"),
        else_="not_measured",
    )
    found = session.execute(
        select(why, func.count())
        .select_from(open_songs)
        .outerjoin(song, song.id == open_songs.c.id)
        .outerjoin(last, and_(last.track_id == open_songs.c.id, last.kind == MOOD))
        .group_by(why)
    )
    return {str(name): int(number) for name, number in found if name is not None}


@dataclass(frozen=True, slots=True)
class SavedMood:
    """What a mood tag is written from: the suggestion and the exact file it was read from."""

    path: str
    sha256: str
    profile: str
    mood: str | None


def saved_moods(session: Session, normalized_paths: Sequence[str]) -> dict[str, SavedMood]:
    """The saved readings of exactly these songs, by normalized path."""

    rows = session.execute(
        text(
            "SELECT song.normalized_path, song.path, reading.sha256, reading.profile, reading.mood "
            "FROM json_each(:paths) AS wanted "
            "CROSS JOIN inventory_records AS song "
            "INDEXED BY uq_inventory_records_normalized_path "
            "ON song.normalized_path = wanted.value "
            "CROSS JOIN track_mood_observations AS reading ON reading.track_id = song.id "
            "WHERE song.status IN ('ok', 'no_id3')"
        ),
        {"paths": json.dumps(list(normalized_paths))},
    )
    return {str(key): SavedMood(*map(_text, found)) for key, *found in rows}


def _text(value: object) -> Any:
    return None if value is None else str(value)


__all__ = [
    "CHANGED",
    "GROUPS",
    "MoodCounts",
    "MoodReadingRow",
    "SavedMood",
    "count_moods",
    "read_moods",
    "saved_moods",
]
