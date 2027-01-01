"""Current Library membership for an explicitly approved list or a saved playlist rule."""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import Select, and_, case, exists, false, func, or_, select, true
from sqlalchemy.orm import aliased

from beatneat.application.genre_taxonomy import bundled_genre_taxonomy, playlist_genre_matches
from beatneat.application.playlist_audio_facts import tag_key
from beatneat.application.playlist_recipe_query import (
    playlist_metadata_conditions,
    playlist_metadata_expression,
    playlist_ordered_ids,
)
from beatneat.application.playlist_review_scope import playlist_review_track_ids
from beatneat.audio.mood_profile import MOOD_PROFILE
from beatneat.db.genre_history_expressions import measured_facts, musical_key, tempo_bpm
from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.models import (
    InventoryRecordModel,
    TrackMoodObservationModel,
)
from beatneat.db.recent_file_changes import recent_verified_paths
from beatneat.db.repositories import InventoryRepository, pin_plex_read
from beatneat.db.review_repository import review_candidate_keys
from beatneat.domain.genre_values import genres_from_document
from beatneat.domain.playlist_order import PlaylistOrderFacts, order_playlist
from beatneat.domain.playlist_source_filters import PlaylistLibraryScope, PlaylistReviewScope
from beatneat.domain.plex_playlist_recipe import RECIPE_LIMIT

if TYPE_CHECKING:
    from sqlalchemy.orm import InstrumentedAttribute, Session
    from sqlalchemy.sql.elements import ColumnElement
    from sqlalchemy.sql.selectable import Subquery

    from beatneat.domain.library import LibraryPlexSource
    from beatneat.domain.playlist_order import PlaylistOrderSummary
    from beatneat.domain.plex_playlist_recipe import (
        PlaylistAxisRange,
        PlaylistRecipeInput,
        PlaylistRule,
    )


@dataclass(frozen=True, slots=True)
class PlaylistTrack:
    id: int
    path: str
    title: str
    artist: str | None
    album: str | None


@dataclass(frozen=True, slots=True)
class PlaylistSelection:
    tracks: tuple[PlaylistTrack, ...]
    unindexed: int = 0
    too_many: bool = False
    unknown_energy: int = 0
    unknown_valence: int = 0
    order_facts: tuple[PlaylistOrderFacts, ...] = ()
    order_summary: PlaylistOrderSummary | None = None
    omitted_tracks: int = 0
    match_count: int = 0
    missing_order_tags: int = 0
    # 0.8.64: ordered tracks whose BPM or key is measured from the audio (no such tag).
    measured_order_facts: int = 0
    tempos: tuple[float | None, ...] = ()
    # 0.9.12: a rule by tempo found nothing, and with ``bpm_variants`` it would find this many.
    half_double_tempo_matches: int = 0

    def tempo_offer(self) -> dict[str, int]:
        found = self.half_double_tempo_matches
        return {"half_double_tempo_matches": found} if found else {}

    def show_tempos(self, rows: list[dict[str, Any]], ordering: dict[str, Any]) -> None:
        if self.tempos:
            for item, tempo in zip(rows, self.tempos, strict=True):
                item["bpm"] = tempo
            ordering["missing_bpm"] = self.tempos.count(None)


def rule_counts(session: Session, root: Path | None) -> dict[str, dict[str, int]]:
    """Count songs once per choice, including each parent of all their genres."""
    track, observed = InventoryRecordModel, TrackMoodObservationModel
    scope = [
        track.status.in_(("ok", "no_id3")),
        ~track.filename.startswith(".", autoescape=True),
        *library_files(session),
    ]
    if root is not None:
        prefix = normalize_path(root).rstrip("\\/") + os.sep
        scope.extend(
            (
                track.normalized_path >= prefix,
                track.normalized_path < prefix[:-1] + chr(ord(os.sep) + 1),
            )
        )
    counts: dict[str, Counter[str]] = {
        name: Counter()
        for name in ("genre_branch", "decade", "musical_key", "mood", "energy", "valence")
    }
    genres = bundled_genre_taxonomy().hierarchy
    for document, first, count in session.execute(
        select(track.genres, track.genre, func.count())
        .where(*scope)
        .group_by(track.genres, track.genre)
    ):
        for branch in {
            parent
            for name in genres_from_document(document, first)
            for parent in genres.branches(name)
        }:
            counts["genre_branch"][branch] += count
    for year, count in session.execute(
        select(track.year, func.count())
        .where(*scope, track.year.between(1000, 9999))
        .group_by(track.year)
    ):
        if year is not None:
            counts["decade"][str(year // 10 * 10)] += count
    columns = (
        track.playlist_audio_ready,
        musical_key(track),
        track.playlist_moods,
        case(
            (
                and_(
                    observed.profile == MOOD_PROFILE,
                    observed.size_bytes == track.size_bytes,
                    observed.modified_time_ns == track.modified_time_ns,
                ),
                observed.mood,
            )
        ),
        observed.confirmed_energy,
        observed.confirmed_valence,
    )
    statement = (
        select(*columns, func.count())
        .select_from(track)
        .outerjoin(observed, track.id == observed.track_id)
        .where(*scope)
        .group_by(*columns)
    )
    for ready, key, tags, mood, energy, valence, count in session.execute(statement):
        counts["energy"][energy or "Unknown"] += count
        counts["valence"][valence or "Unknown"] += count
        if ready:
            if key:
                counts["musical_key"][key] += count
            values = {name for name in json.loads(tags or "[]") if name.strip()}
            if not values and mood:
                values.add(tag_key(mood))
            for name in values:
                counts["mood"][name] += count
    return {key: dict(sorted(values.items())) for key, values in counts.items()}


def select_playlist_tracks(
    session: Session,
    recipe: PlaylistRecipeInput,
    root: Path,
    *,
    include_low_confidence: bool = True,
    ordered_limit: int | None = None,
    plex_source: LibraryPlexSource | None = None,
) -> PlaylistSelection:
    selected = _select_playlist_tracks(
        session,
        recipe,
        root,
        include_low_confidence=include_low_confidence,
        ordered_limit=ordered_limit or RECIPE_LIMIT,
        plex_source=plex_source,
    )
    if wider := _with_half_and_double_tempo(recipe, selected):
        found = _select_playlist_tracks(
            session,
            wider,
            root,
            include_low_confidence=include_low_confidence,
            ordered_limit=1,
            plex_source=plex_source,
        )
        return replace(selected, half_double_tempo_matches=found.match_count)
    if recipe.sort is None or selected.unindexed or selected.too_many or not selected.tracks:
        return selected
    tracks = {track.id: track for track in selected.tracks}
    sorted_ids = playlist_ordered_ids(
        session,
        tuple((track.id, track.path) for track in selected.tracks),
        recipe.sort,
        include_low_confidence=include_low_confidence,
        fixed_days=recipe.rule.fixed_days if recipe.rule is not None else 30,
    )
    if recipe.sort.field == "bpm":
        bpm = playlist_metadata_expression("bpm", include_low_confidence=include_low_confidence)
        values = {
            number: value
            for number, value in session.execute(
                select(InventoryRecordModel.id, bpm).where(InventoryRecordModel.id.in_(sorted_ids))
            )
        }
        selected = replace(selected, tempos=tuple(values.get(i) for i in sorted_ids))
    return replace(selected, tracks=tuple(tracks[track_id] for track_id in sorted_ids))


def _with_half_and_double_tempo(
    recipe: PlaylistRecipeInput, selected: PlaylistSelection
) -> PlaylistRecipeInput | None:
    """The recipe to count again when its tempo limits found nothing.

    A tempo is kept in its usual range (180 as 90, 71 as 142), so a rule written for the other
    count matches no song. A rule that matches, or waits for tags, is read only once."""

    rule = recipe.rule
    if rule is None or rule.bpm_variants or (rule.bpm_min is None and rule.bpm_max is None):
        return None
    if selected.match_count or selected.unindexed:
        return None
    wider = rule.model_copy(update={"bpm_variants": True, "order": "as_listed"})
    return recipe.model_copy(update={"rule": wider, "sort": None})


def selected_review_playlist_basis(
    session: Session,
    recipe: PlaylistRecipeInput,
    selection: PlaylistSelection,
    *,
    include_low_confidence: bool,
) -> tuple[tuple[object, ...], ...]:
    """One keyed read of the chosen tracks and the facts that determine their order."""
    rule = recipe.rule
    if rule is None or not isinstance(rule.source_filter, PlaylistReviewScope):
        raise ValueError("Choose a Review filter to check the selected tracks.")
    if len(selection.tracks) > 900:
        return tuple(
            row
            for start in range(0, len(selection.tracks), 900)
            for row in selected_review_playlist_basis(
                session,
                recipe,
                replace(selection, tracks=selection.tracks[start : start + 900]),
                include_low_confidence=include_low_confidence,
            )
        )
    ids = tuple(track.id for track in selection.tracks)
    if not ids:
        return ()
    track = InventoryRecordModel
    statement: Select[*tuple[Any, ...]] = (
        select(
            track.id,
            track.path,
            track.normalized_path,
            track.filename,
            track.status,
            track.current_identification_run_id,
            track.review_state,
            track.title,
            track.artist,
            track.album,
            track.size_bytes,
            track.modified_time_ns,
            *playlist_metadata_conditions(rule.metadata),
        )
        .where(track.id.in_(ids))
        .order_by(track.id)
    )
    if rule.source_filter.state != "kept":
        candidates = review_candidate_keys(ids).subquery()
        statement = (
            statement.outerjoin(candidates, candidates.c.record_id == track.id)
            .add_columns(candidates.c.candidate_id, candidates.c.candidate_status)
            .order_by(candidates.c.candidate_id)
        )
    if rule.genre_branch:
        statement = statement.add_columns(track.genre, track.genres)
    if rule.decade is not None:
        statement = statement.add_columns(track.year)
    if rule.uses_audio_facts:
        statement = statement.add_columns(_known_audio_match(rule))
    axes: tuple[tuple[Literal["energy", "valence"], object, object], ...] = (
        ("energy", rule.energy, rule.energy_range),
        ("valence", rule.valence, rule.valence_range),
    )
    for axis, band, numeric_range in axes:
        if band is not None or numeric_range is not None:
            statement = statement.add_columns(
                playlist_metadata_expression(
                    axis,
                    include_low_confidence=numeric_range is not None and include_low_confidence,
                )
            )
    if rule.order == "key_and_energy":
        statement = _with_order_facts(statement, include_low_confidence=include_low_confidence)
    sort_field = recipe.sort.field if recipe.sort is not None else None
    if sort_field is not None and sort_field != "random" and sort_field != "recently_fixed":
        statement = statement.add_columns(
            playlist_metadata_expression(sort_field, include_low_confidence=include_low_confidence)
        )
    return tuple(tuple(row) for row in session.execute(statement))


def _select_playlist_tracks(
    session: Session,
    recipe: PlaylistRecipeInput,
    root: Path,
    *,
    include_low_confidence: bool,
    ordered_limit: int,
    plex_source: LibraryPlexSource | None,
) -> PlaylistSelection:
    model = InventoryRecordModel
    prefix = normalize_path(root).rstrip("\\/") + os.sep
    upper = prefix[:-1] + chr(ord(os.sep) + 1)
    base = select(
        model.id,
        model.path,
        model.title,
        model.artist,
        model.album,
        model.genre,
        model.genres,
        model.playlist_audio_ready,
        model.normalized_path,
    ).where(
        model.status.in_(("ok", "no_id3")),
        ~model.filename.startswith(".", autoescape=True),
        model.normalized_path >= prefix,
        model.normalized_path < upper,
    )
    if recipe.rule is None:
        selected = {
            row.id: PlaylistTrack(
                row.id, row.path, row.title or Path(row.path).stem, row.artist, row.album
            )
            for start in range(0, len(recipe.track_ids), 900)
            for row in session.execute(
                base.where(model.id.in_(recipe.track_ids[start : start + 900]))
            )
        }
        if len(selected) != len(recipe.track_ids):
            raise ValueError(
                "An approved Library track is unavailable or outside the Plex mapping."
            )
        return PlaylistSelection(
            tuple(selected[key] for key in recipe.track_ids), match_count=len(selected)
        )

    rule = recipe.rule
    # 0.9.10: the songs that were picked may be anywhere in the mapping; a rule takes yours.
    base = base.where(*library_files(session))
    source = rule.source_filter
    review_ids: set[int] | None = None
    if isinstance(source, PlaylistLibraryScope):
        captured = source.filter
        if captured.browse.plex != "any":
            if plex_source is None:
                raise ValueError("Refresh the Library Plex cache to use this playlist filter.")
            captured = pin_plex_read(
                replace(captured, browse=replace(captured.browse, plex_source=plex_source))
            )
        criteria = InventoryRepository(session).filter_expression(captured)
        if criteria is not None:
            base = base.where(criteria)
    elif isinstance(source, PlaylistReviewScope):
        review_ids = playlist_review_track_ids(session, source)
    by_key_and_energy = rule.order == "key_and_energy"
    library = bundled_genre_taxonomy().hierarchy if rule.genre_branch else None
    branch = (
        library.canonical_name(rule.genre_branch)
        if library is not None and rule.genre_branch
        else None
    )
    if rule.genre_branch and branch is None:
        raise ValueError("Choose an unambiguous genre from the MusicBrainz genre tree.")
    recent = (
        recent_verified_paths(session, datetime.now(UTC) - timedelta(days=rule.fixed_days))
        if rule.recently_fixed
        else None
    )
    if recent is not None and len(recent) <= 500:
        if not recent:
            if by_key_and_energy:
                return PlaylistSelection((), order_summary=order_playlist(()).summary)
            return PlaylistSelection(())
        base = base.where(model.normalized_path.in_(recent))
        recent = None
    if rule.decade is not None:
        base = base.where(model.year.between(rule.decade, rule.decade + 9))
    if rule.metadata:
        base = base.where(*playlist_metadata_conditions(rule.metadata))
    # Separate readable and unread branches so SQLite can use their partial indexes.
    branches: tuple[_PlaylistQuery, ...] = (
        (base.where(model.playlist_audio_ready == false()), base.where(_known_audio_match(rule)))
        if rule.uses_audio_facts
        else (base,)
    )
    if rule.uses_axes:
        branches = tuple(
            fragment
            for branch in branches
            for fragment in _axis_branches(branch, rule, include_low_confidence)
        )
    if by_key_and_energy:
        branches = tuple(
            _with_order_facts(branch, include_low_confidence=include_low_confidence)
            for branch in branches
        )
    matching = branches[0] if len(branches) == 1 else branches[0].union_all(*branches[1:])
    if not by_key_and_energy and recent is None and review_ids is None:
        return _count_unordered_matches(session, matching.subquery(), rule, branch, ordered_limit)
    tracks: list[PlaylistTrack] = []
    facts: list[PlaylistOrderFacts] = []
    unindexed = unknown_energy = unknown_valence = 0
    match_count = missing_order_tags = 0
    for row in session.execute(matching.order_by("id").execution_options(yield_per=1024)):
        if review_ids is not None and row.id not in review_ids:
            continue
        if recent is not None and row.normalized_path not in recent:
            continue
        if branch is not None and not playlist_genre_matches(row.genres, row.genre, branch):
            continue
        if rule.uses_axes and (row.energy_unknown or row.valence_unknown):
            unknown_energy += int(row.energy_unknown)
            unknown_valence += int(row.valence_unknown)
            continue
        if rule.uses_audio_facts and not row.playlist_audio_ready:
            unindexed += 1
            continue
        match_count += 1
        if not by_key_and_energy and len(tracks) == ordered_limit:
            continue
        tracks.append(
            PlaylistTrack(row.id, row.path, row.title or Path(row.path).stem, row.artist, row.album)
        )
        if by_key_and_energy:
            measured = PlaylistOrderFacts.from_measurements(
                row.order_key, row.order_bpm, row.order_energy, measured=row.order_measured
            )
            facts.append(measured)
            missing_order_tags += int(measured.camelot_key is None or measured.bpm is None)
    if by_key_and_energy:
        ordered = order_playlist(facts, limit=ordered_limit)
        return PlaylistSelection(
            tuple(tracks[index] for index in ordered.indices),
            unindexed=unindexed,
            unknown_energy=unknown_energy,
            unknown_valence=unknown_valence,
            order_facts=tuple(facts[index] for index in ordered.indices),
            order_summary=ordered.summary,
            omitted_tracks=len(tracks) - len(ordered.indices),
            match_count=match_count,
            missing_order_tags=missing_order_tags,
            measured_order_facts=sum(bool(facts[index].measured) for index in ordered.indices),
        )
    return PlaylistSelection(
        tuple(tracks),
        unindexed=unindexed,
        too_many=match_count > len(tracks),
        unknown_energy=unknown_energy,
        unknown_valence=unknown_valence,
        match_count=match_count,
    )


def _count_unordered_matches(
    session: Session, candidates: Subquery, rule: PlaylistRule, branch: str | None, limit: int
) -> PlaylistSelection:
    """Count the complete scope and load only its kept tracks in the same SQL statement."""
    rows = candidates.c
    energy_unknown = rows.energy_unknown.is_(True) if rule.uses_axes else false()
    valence_unknown = rows.valence_unknown.is_(True) if rule.uses_axes else false()
    unknown_axis = or_(energy_unknown, valence_unknown)
    unindexed = (
        and_(~unknown_axis, rows.playlist_audio_ready.is_not(True))
        if rule.uses_audio_facts
        else false()
    )
    eligible = ~or_(unknown_axis, unindexed)
    genre_filter = (
        (func.mp3_cleaner_playlist_genre_match(rows.genres, rows.genre, branch),)
        if branch is not None
        else ()
    )
    counts = (
        select(
            func.count().filter(eligible).label("matches"),
            func.count().filter(unindexed).label("unindexed"),
            func.count().filter(energy_unknown).label("unknown_energy"),
            func.count().filter(valence_unknown).label("unknown_valence"),
        )
        .select_from(candidates)
        .where(*genre_filter)
        .subquery()
    )
    kept = (
        select(rows.id, rows.path, rows.title, rows.artist, rows.album)
        .where(*genre_filter, eligible)
        .order_by(rows.id)
        .limit(limit)
        .subquery()
    )
    picked = session.execute(
        select(counts, kept).select_from(counts.outerjoin(kept, true())).order_by(kept.c.id)
    ).all()
    totals = picked[0]
    tracks = tuple(
        PlaylistTrack(row.id, row.path, row.title or Path(row.path).stem, row.artist, row.album)
        for row in picked
        if row.id is not None
    )
    return PlaylistSelection(
        tracks,
        unindexed=totals.unindexed,
        too_many=totals.matches > len(tracks),
        unknown_energy=totals.unknown_energy,
        unknown_valence=totals.unknown_valence,
        match_count=totals.matches,
    )


def _with_order_facts[*Columns](
    base: Select[*Columns], *, include_low_confidence: bool
) -> Select[*tuple[Any, ...]]:
    """Read matching tracks and their current measurements in the same SQL statement."""
    track = InventoryRecordModel
    measured = aliased(TrackMoodObservationModel)
    return base.outerjoin(
        measured,
        and_(
            measured.track_id == track.id,
            measured.size_bytes == track.size_bytes,
            measured.modified_time_ns == track.modified_time_ns,
            measured.profile == MOOD_PROFILE,
            true() if include_low_confidence else measured.confirmed_energy.is_not(None),
        ),
    ).add_columns(
        # 0.8.64: a track without a key or BPM tag uses its current measurement.
        case((track.playlist_audio_ready, musical_key(track))).label("order_key"),
        case((track.playlist_audio_ready, tempo_bpm(track))).label("order_bpm"),
        measured.energy_raw.label("order_energy"),
        case((track.playlist_audio_ready, measured_facts(track)), else_="").label("order_measured"),
    )


# Every branch has the track columns, with optional axis and ordering facts appended.
type _PlaylistQuery = Select[
    int,
    str,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    bool,
    str,
    *tuple[Any, ...],
]


def _axis_branches(
    base: _PlaylistQuery, rule: PlaylistRule, include_low_confidence: bool
) -> tuple[_PlaylistQuery, _PlaylistQuery]:
    """Match current indexed axes and count potentially relevant missing facts separately."""
    facts = TrackMoodObservationModel
    energy_match, energy_unknown = _axis_predicates(
        rule.energy,
        rule.energy_range,
        facts.confirmed_energy,
        facts.energy_raw,
        include_low_confidence,
    )
    valence_match, valence_unknown = _axis_predicates(
        rule.valence,
        rule.valence_range,
        facts.confirmed_valence,
        facts.valence_raw,
        include_low_confidence,
    )
    track = InventoryRecordModel
    with_observations = base.outerjoin(facts, track.id == facts.track_id)
    known = (
        with_observations.where(energy_match, valence_match)
        if "Unknown" in (rule.energy, rule.valence)
        else base.where(track.id.in_(select(facts.track_id).where(energy_match, valence_match)))
    )
    marked = known.add_columns(false().label("energy_unknown"), false().label("valence_unknown"))
    unknown = with_observations.where(
        or_(energy_match, energy_unknown),
        or_(valence_match, valence_unknown),
        or_(energy_unknown, valence_unknown),
    ).add_columns(energy_unknown.label("energy_unknown"), valence_unknown.label("valence_unknown"))
    return marked, unknown


def _axis_predicates[Band: str](
    band: str | None,
    score_range: PlaylistAxisRange | None,
    confirmed: InstrumentedAttribute[Band | None],
    score: InstrumentedAttribute[float | None],
    include_low_confidence: bool,
) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    if score_range is not None:
        profile = TrackMoodObservationModel.profile
        return (
            and_(
                profile == MOOD_PROFILE,
                score.between(score_range.min, score_range.max),
                true() if include_low_confidence else confirmed.is_not(None),
            ),
            or_(score.is_(None), profile != MOOD_PROFILE),
        )
    if band == "Unknown":
        return confirmed.is_(None), false()
    if band is not None:
        return confirmed == band, confirmed.is_(None)
    return true(), false()


def _known_audio_match(rule: PlaylistRule) -> ColumnElement[bool]:
    """The rule's BPM, key and mood tests on a track whose tags were read. 0.8.64: a track
    without a BPM or key tag uses its current measured tempo or key, and a track without a
    mood tag its current confident mood measurement (a mood tag always wins, so a track never
    lands in a playlist of another mood than its tag)."""

    model = InventoryRecordModel
    tests = [model.playlist_audio_ready == true()]
    bpm = tempo_bpm(model)
    if rule.bpm_min is not None or rule.bpm_max is not None:
        # Both bounds must hold for the same tempo. Leave the tag and sort order alone.
        alternatives = []
        for factor in (1, 2, 0.5) if rule.bpm_variants else (1,):
            bounds = []
            if rule.bpm_min is not None:
                bounds.append(bpm >= rule.bpm_min / factor)
            if rule.bpm_max is not None:
                bounds.append(bpm <= rule.bpm_max / factor)
            alternatives.append(and_(*bounds))
        tests.append(or_(*alternatives))
    if rule.musical_key is not None:
        tests.append(musical_key(model) == tag_key(rule.musical_key))
    if rule.mood is not None:
        wanted = tag_key(rule.mood)
        moods = func.json_each(model.playlist_moods).table_valued("value").alias("moods")
        tagged = func.json_each(model.playlist_moods).table_valued("value").alias("tagged")
        observed = TrackMoodObservationModel
        tests.append(
            or_(
                exists(select(1).select_from(moods).where(moods.c.value == wanted)),
                and_(
                    ~exists(
                        select(1)
                        .select_from(tagged)
                        .where(func.trim(func.coalesce(tagged.c.value, "")) != "")
                    ),
                    exists(
                        select(1).where(
                            observed.track_id == model.id,
                            observed.size_bytes == model.size_bytes,
                            observed.modified_time_ns == model.modified_time_ns,
                            observed.profile == MOOD_PROFILE,
                            func.lower(observed.mood) == wanted,
                        )
                    ),
                ),
            )
        )
    return and_(*tests)
