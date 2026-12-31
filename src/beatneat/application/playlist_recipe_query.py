"""Indexed playlist predicates and deterministic ordering over a verified selection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import blake2b
from re import fullmatch
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import and_, case, func, select

from beatneat.audio.mood_profile import MOOD_PROFILE
from beatneat.db.analytics_expressions import extension, lossless_key
from beatneat.db.genre_history_expressions import mood_value, musical_key, tempo_bpm
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel, TrackMoodObservationModel
from beatneat.db.recent_file_changes import recent_verified_changes
from beatneat.domain.playlist_recipe_fields import (
    PlaylistField,
    playlist_date_rule_field,
    playlist_text_key,
)

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable, Sequence

    from sqlalchemy.orm import InstrumentedAttribute, Session
    from sqlalchemy.sql.elements import ColumnElement

    from beatneat.domain.playlist_recipe_fields import PlaylistMetadataRule, PlaylistRecipeSort


def playlist_metadata_expression(
    field: PlaylistField,
    *,
    include_low_confidence: bool = False,
) -> ColumnElement[Any] | InstrumentedAttribute[Any]:
    inventory = InventoryRecordModel
    mood = TrackMoodObservationModel
    if field in {"energy", "valence"}:
        value: InstrumentedAttribute[Any]
        if field == "energy":
            value = mood.energy_raw if include_low_confidence else mood.confirmed_energy
        else:
            value = mood.valence_raw if include_low_confidence else mood.confirmed_valence
        return (
            select(value)
            .where(
                mood.track_id == inventory.id,
                mood.size_bytes == inventory.size_bytes,
                mood.modified_time_ns == inventory.modified_time_ns,
                mood.profile == MOOD_PROFILE,
            )
            .scalar_subquery()
        )
    columns = {
        "title": inventory.title,
        "artist": inventory.artist,
        "album": inventory.album,
        "album_artist": inventory.album_artist,
        "genre": inventory.genre,
        "date": inventory.date,
        "year": inventory.year,
        "decade": inventory.year - inventory.year % 10,
        "track": inventory.track_number,
        "track_total": inventory.track_total,
        "disc": inventory.disc_number,
        "disc_total": inventory.disc_total,
        "composer": inventory.composer,
        "producer": inventory.producer,
        "publisher": inventory.publisher,
        "filename": inventory.filename,
        "format": extension(inventory),
        "quality": lossless_key(inventory),
        "duration": inventory.duration_seconds,
        "size": inventory.size_bytes,
        "bitrate": inventory.bitrate,
        "sample_rate": inventory.sample_rate,
        "channels": inventory.channels,
        "artwork_count": inventory.artwork_count,
        "date_added": func.date(inventory.discovered_at),
        "date_modified": func.date(inventory.modified_time_ns / 1_000_000_000, "unixepoch"),
        "date_inspected": func.date(inventory.inspected_at),
        "integrity": inventory.audio_integrity_state,
        "bpm": case((inventory.playlist_audio_ready, tempo_bpm(inventory))),
        "musical_key": case((inventory.playlist_audio_ready, musical_key(inventory))),
        "mood": case((inventory.playlist_audio_ready, mood_value(inventory))),
    }
    return cast("ColumnElement[Any] | InstrumentedAttribute[Any]", columns[field])


def playlist_metadata_conditions(
    rules: Sequence[PlaylistMetadataRule],
) -> tuple[ColumnElement[bool], ...]:
    conditions: list[ColumnElement[bool]] = []
    for rule in rules:
        value = rule.value
        column = playlist_metadata_expression(rule.field)
        if rule.field == "genre":
            inventory = InventoryRecordModel
            conditions.append(
                func.mp3_cleaner_playlist_genre_is(inventory.genres, inventory.genre, value) == 1
            )
        elif rule.operator == "contains":
            conditions.append(
                func.mp3_cleaner_playlist_text_key(column).contains(
                    playlist_text_key(str(value)), autoescape=True
                )
            )
        elif (
            isinstance(value, str)
            and playlist_date_rule_field(rule.field)
            and fullmatch(r"\d{4}(?:-\d{2}){0,2}", value)
        ):
            # A year, month or day represents its precision. Compare only the precision
            # the tag and the requested date have in common.
            precision = func.min(func.length(column), len(value))
            left = func.substr(column, 1, precision)
            right = func.substr(value, 1, precision)
            if rule.operator == "at_most":
                bound = left <= right
            elif rule.operator == "at_least":
                bound = left >= right
            else:
                bound = left == right
            conditions.append(and_(column.op("GLOB")("[0-9][0-9][0-9][0-9]*"), bound))
        elif rule.operator == "at_least":
            conditions.append(column >= value)
        elif rule.operator == "at_most":
            conditions.append(column <= value)
        elif isinstance(value, str):
            conditions.append(
                func.mp3_cleaner_playlist_text_key(column) == playlist_text_key(value)
            )
        else:
            conditions.append(column == value)
    return tuple(conditions)


def random_playlist_order(track_ids: Iterable[int], seed: int) -> tuple[int, ...]:
    """The order a saved seed draws, on every computer and in every release.

    0.9.9: each song has a place of its own, from the seed and its Library number, which stays
    with the file through a rename, a move, new tags and another scan. So a new song slips in, a
    song that leaves is taken out, and all others keep their order."""

    drawn = blake2b(seed.to_bytes(8, "big"), digest_size=8)
    places: list[tuple[bytes, int]] = []
    for track_id in track_ids:
        place = drawn.copy()
        place.update(track_id.to_bytes(8, "big"))
        places.append((place.digest(), track_id))
    places.sort()
    return tuple([track_id for _place, track_id in places])


def order_stays(before: Iterable[Hashable], after: Iterable[Hashable]) -> bool:
    """Whether the songs in both lists follow each other as they did."""

    before, after = tuple(before), tuple(after)
    staying = set(before) & set(after)
    return [song for song in before if song in staying] == [
        song for song in after if song in staying
    ]


def playlist_ordered_ids(
    session: Session,
    tracks: tuple[tuple[int, str], ...],
    sort: PlaylistRecipeSort,
    *,
    include_low_confidence: bool,
    fixed_days: int,
) -> tuple[int, ...]:
    """Sort the already bounded, eligible tracks. Unavailable facts come last."""
    ids = tuple(track_id for track_id, _path in tracks)
    if sort.field == "random":
        return random_playlist_order(ids, cast("int", sort.seed))
    if sort.field == "recently_fixed":
        from pathlib import Path

        changed = recent_verified_changes(session, datetime.now(UTC) - timedelta(days=fixed_days))
        values = {track_id: changed.get(normalize_path(Path(path))) for track_id, path in tracks}
    else:
        inventory = InventoryRecordModel
        expression = playlist_metadata_expression(
            sort.field, include_low_confidence=include_low_confidence
        )
        values = {
            track_id: value
            for start in range(0, len(ids), 900)
            for track_id, value in session.execute(
                select(inventory.id, expression).where(inventory.id.in_(ids[start : start + 900]))
            )
        }
    present = [track_id for track_id in ids if values.get(track_id) not in (None, "")]

    def value_of(track_id: int) -> Any:
        raw = values[track_id]
        return raw.casefold() if isinstance(raw, str) else raw

    present.sort(key=value_of, reverse=sort.descending)
    return (*present, *(track_id for track_id in ids if values.get(track_id) in (None, "")))
