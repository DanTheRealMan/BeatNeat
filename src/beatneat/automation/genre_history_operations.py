"""The Genres over time operations (``analytics.genres.*``): argument checks and documents.

Every transport (HTTP, MCP, the generic call and the terminal) validates through here and gets
the same document: the frozen figures of ``application/genre_history`` as JSON, each mark as its
fields plus the ``facet`` the Library's drill-down takes (``analytics.tracks`` accepts it too).
Read-only throughout.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final, cast

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.models import (
    GraphLimits,
    Measure,
    OwnedPlayed,
    SeriesLevel,
)
from beatneat.automation.genre_history_catalog import GENRE_HISTORY_OPERATIONS
from beatneat.domain.analytics import FIRST_YEAR, LAST_YEAR, MAX_FACETS, filters_from_document
from beatneat.domain.genre_fingerprints import FINGERPRINT_SORTS, PIN_KINDS, FingerprintPin
from beatneat.domain.genre_marks import (
    ARTIST_MATCHINGS,
    DATE_BASES,
    FLOW_UNITS,
    GRAINS,
    LANE_GROUPINGS,
    MAX_MARK_ARTISTS,
    PAIR_SCOPES,
    PLAYED_BASIS,
    DateBasis,
    GenreMark,
    YearSpan,
)
from beatneat.domain.mood_map import MoodAcross, MoodBox

MAX_SELECT_LIMIT: Final = 500
MAX_RELEASE_YEARS: Final = 1000
_COMMON: Final = frozenset({"filters"})
# 0.8.64: the Genre explorer's year range (by ``basis``), on every figure that counts tracks.
_YEARS: Final = frozenset({"basis", "year_by", "year_from", "year_to"})
_ARGUMENTS: Final[Mapping[str, frozenset[str]]] = {
    "analytics.genres.series": frozenset(
        {"level", "grain", "measure", "family", "top", "plays_source", "account", *_YEARS}
    ),
    "analytics.genres.overview": _YEARS,
    "analytics.genres.flows": frozenset({"unit", "sample", *_YEARS}),
    "analytics.genres.flow_members": frozenset({"mark"}),
    "analytics.genres.graph": frozenset(
        {
            "scope",
            "max_nodes",
            "max_edges",
            "min_tracks",
            "min_together",
            "min_lift",
            "family",
            "relations",
            *_YEARS,
        }
    ),
    "analytics.genres.taxonomy": frozenset({"genres_per_family", "artists_per_genre", *_YEARS}),
    "analytics.genres.artists": frozenset(
        {"text", "limit", "matching", "albums_and_songs", *_YEARS}
    ),
    "analytics.genres.evolution": frozenset(
        {"artists", "grouping", "matching", "compare", *_YEARS}
    ),
    "analytics.genres.owned_played": frozenset({"level", "family", "account", "period", *_YEARS}),
    "analytics.genres.grid": frozenset(
        {
            "rows_by",
            "columns_by",
            "family",
            "mood_axis",
            "mood_across",
            "mood_box",
            "style",
            *_YEARS,
        }
    ),
    "analytics.genres.fingerprints": frozenset(
        {"artists", "genres", "matching", "similar_to", "sort", "pins", *_YEARS}
    ),
    "analytics.genres.lifecycles": frozenset({"level", "family", "top", *_YEARS}),
    "analytics.genres.select": frozenset({"marks", "level", "label", "limit", "offset"}),
}
if set(_ARGUMENTS) != set(GENRE_HISTORY_OPERATIONS):  # pragma: no cover - a coding slip
    raise RuntimeError("Every analytics.genres operation needs its arguments here.")
# 0.8.64: the figures that can place plays at the year they were played (``basis`` played); the
# others count each track by its own year.
_PLAYED_OPERATIONS: Final = frozenset(
    {
        "analytics.genres.series",
        "analytics.genres.owned_played",
    }
)


# ---- documents ------------------------------------------------------------------------------
def mark_document(mark: GenreMark) -> dict[str, Any]:
    return {**mark.document(), "facet": mark.facet().document()}


def to_document(value: object) -> Any:
    """A figure as JSON: dataclasses as objects, marks with their facet, times as ISO text."""

    if isinstance(value, GenreMark):
        return mark_document(value)
    if isinstance(value, MoodBox):
        # Bounds are inclusive predicates. Rounding a limit can change the selected songs.
        bounds = dataclasses.asdict(value)
        return {name: limit for name, limit in bounds.items() if limit is not None}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            item.name: to_document(getattr(value, item.name))
            for item in dataclasses.fields(value)
            if not item.name.startswith("_")
        }
    if isinstance(value, Mapping):
        return {str(key): to_document(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [to_document(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, float):
        return round(value, 6)
    return value


def _owned_document(owned: OwnedPlayed) -> dict[str, Any]:
    fields = owned.release_years
    bounded = dataclasses.replace(owned, release_years=fields[:MAX_RELEASE_YEARS])
    document = cast(dict[str, Any], to_document(bounded))
    document["release_years_total"] = len(fields)
    document["release_years_limit"] = MAX_RELEASE_YEARS
    return document


# ---- arguments ------------------------------------------------------------------------------
def _choice(values: Mapping[str, Any], name: str, choices: Sequence[str]) -> Any:
    value = values.get(name)
    if value is None:
        return None
    if value not in choices:
        raise ValueError(f"{name} must be one of: {', '.join(choices)}.")
    return value


def _int(values: Mapping[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = values.get(name, default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be a whole number from {low} to {high}.")
    return int(value)


def _float(values: Mapping[str, Any], name: str, default: float, low: float, high: float) -> float:
    value = values.get(name, default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{name} must be a number from {low} to {high}.")
    return float(value)


def _text(values: Mapping[str, Any], name: str) -> str | None:
    value = values.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 1_024 or "\x00" in value:
        raise ValueError(f"{name} must be text of at most 1,024 characters.")
    return value


def _pins(values: Mapping[str, Any]) -> tuple[FingerprintPin, ...]:
    """The fingerprints asked for by name: an artist, an album's key or a song's track id."""

    value = values.get("pins")
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > reads.MAX_PINS:
        raise ValueError(f"pins must be a list of at most {reads.MAX_PINS} pins.")
    found: list[FingerprintPin] = []
    for item in value:
        given = (
            {key for key, chosen in item.items() if chosen is not None}
            if isinstance(item, Mapping)
            else set()
        )
        named = [key for key in PIN_KINDS if key in given]
        if len(named) != 1 or len(given) != 1:
            raise ValueError("Each of the pins names one artist, album or song.")
        kind, chosen = named[0], item[named[0]]
        if kind == "song":
            if isinstance(chosen, bool) or not isinstance(chosen, int) or chosen < 1:
                raise ValueError("A song of the pins is its track id.")
        elif not isinstance(chosen, str) or not chosen.strip() or len(chosen) > 1_024:
            raise ValueError(f"An {kind} of the pins is text of at most 1,024 characters.")
        found.append(FingerprintPin(kind, str(chosen), "" if kind != "artist" else str(chosen)))
    return tuple(found)


def _account(values: Mapping[str, Any]) -> str | None:
    """Whose Plex plays (0.8.64): "" for everyone, a name for one account, None for the
    ``genres_over_time_plays_account`` setting."""

    value = values.get("account")
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 200 or "\x00" in value:
        raise ValueError("account must be an account's name of at most 200 characters.")
    return value.strip()


def _names(values: Mapping[str, Any], name: str, *, required: bool) -> list[str]:
    value = values.get(name)
    if value is None:
        if required:
            raise ValueError(f"{name} must name 1 to {MAX_MARK_ARTISTS} artists.")
        return []
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= MAX_MARK_ARTISTS
        or not all(isinstance(item, str) and item.strip() for item in value)
    ):
        raise ValueError(f"{name} must name 1 to {MAX_MARK_ARTISTS} artists.")
    return list(value)


def _year(values: Mapping[str, Any], name: str) -> int | None:
    value = values.get(name)
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not FIRST_YEAR <= value <= LAST_YEAR
    ):
        raise ValueError(f"{name} must be a whole year from {FIRST_YEAR} to {LAST_YEAR}.")
    return int(value)


def mark_from_document(document: object) -> GenreMark:
    """A mark from an operation's argument: a figure's ``mark`` (its ``facet`` ignored)."""

    if not isinstance(document, dict):
        raise ValueError("A mark is an object (a figure's mark).")
    fields = {key: value for key, value in document.items() if key != "facet"}
    if not fields and isinstance(document.get("facet"), dict):
        return GenreMark.decoded(str(document["facet"].get("value", "")))
    return GenreMark.from_document(fields)


class GenreHistoryOperations:
    """Transport-neutral checks and documents of ``analytics.genres.*``."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        data_dir: Path | None = None,
        document: Callable[[object], Any] | None = None,
    ) -> None:
        self._factory = session_factory
        self._data_dir = data_dir
        self._document = document

    def invoke(self, operation: str, arguments: Mapping[str, Any] | None) -> dict[str, Any]:
        values = dict(arguments or {})
        allowed = _ARGUMENTS.get(operation)
        if allowed is None:
            raise ValueError(f"Unknown Genres over time operation: {operation}")
        unknown = sorted(set(values) - allowed - _COMMON)
        if unknown:
            raise ValueError(f"Unknown argument for {operation}: {', '.join(unknown)}")
        filters = filters_from_document(values.get("filters"))
        # Older clients can send both a track filter and a separate chart range. Preserve
        # both. The top-level alias names only the chart's basis, including Played in.
        alias = _choice(values, "year_by", DATE_BASES)
        if alias is not None:
            if values.get("basis") is not None and values["basis"] != alias:
                raise ValueError("year_by and basis must name the same year choice.")
            values["basis"] = alias
        if values.get("basis") == PLAYED_BASIS and operation not in _PLAYED_OPERATIONS:
            raise ValueError(
                f"{operation} counts each track by its own year, so Played in (basis played: "
                "the year each play was played) doesn't apply to it. It works with "
                "analytics.genres.series and analytics.genres.owned_played."
            )
        handler = getattr(self, "_" + operation.rsplit(".", 1)[1])
        found = handler(values, filters)
        document: dict[str, Any] = to_document(found) if not isinstance(found, dict) else found
        document["operation"] = operation
        return document

    def _sources(self, account: str | None = None) -> Any:
        return reads.default_plays_sources(self._factory, self._data_dir, account)

    def _years(self, values: Mapping[str, Any]) -> tuple[DateBasis | None, YearSpan | None]:
        """0.8.64: the year range asked for (``year_from`` and ``year_to``, both or neither) by
        ``basis`` (default the ``genres_over_time_year`` setting), and the basis itself."""

        basis: DateBasis | None = _choice(values, "basis", DATE_BASES)
        first, last = _year(values, "year_from"), _year(values, "year_to")
        if first is None and last is None:
            return basis, None
        if first is None or last is None:
            raise ValueError("year_from and year_to go together: give both, or neither.")
        if first > last:
            raise ValueError("year_from must not be after year_to.")
        chosen = basis or reads.settings_basis(self._factory)
        return chosen, YearSpan(first, last, chosen)

    def _series(self, values: Mapping[str, Any], filters: Any) -> Any:
        basis, span = self._years(values)
        # 0.8.64: Played in counts plays (another measure is refused by the read).
        measure: Measure = _choice(values, "measure", ("tracks", "albums", "artists", "plays")) or (
            "plays" if basis == PLAYED_BASIS else "tracks"
        )
        return reads.read_series(
            self._factory,
            level=_choice(values, "level", ("family", "genre")) or "family",
            grain=_choice(values, "grain", GRAINS) or "decade",
            measure=measure,
            basis=basis,
            family=_text(values, "family"),
            top=_int(values, "top", 12, 1, 100),
            filters=filters,
            plays_sources=self._sources(_account(values)) if measure == "plays" else None,
            plays_source=_choice(values, "plays_source", ("plex", "jriver", "kodi")),
            span=span,
        )

    def _overview(self, values: Mapping[str, Any], filters: Any) -> Any:
        _basis, span = self._years(values)
        return reads.read_overview(self._factory, filters=filters, span=span)

    def _flows(self, values: Mapping[str, Any], filters: Any) -> Any:
        basis, span = self._years(values)
        return reads.read_flows(
            self._factory,
            unit=_choice(values, "unit", FLOW_UNITS) or "artists",
            basis=basis,
            sample=_int(values, "sample", 10, 0, 100),
            filters=filters,
            span=span,
        )

    def _flow_members(self, values: Mapping[str, Any], filters: Any) -> Any:
        if "mark" not in values:
            raise ValueError("mark must be a flow link's mark.")
        return reads.flow_members(
            self._factory, mark_from_document(values["mark"]), filters=filters
        )

    def _graph(self, values: Mapping[str, Any], filters: Any) -> Any:
        relations = values.get("relations", True)
        if not isinstance(relations, bool):
            raise ValueError("relations must be true or false.")
        limits = GraphLimits(
            max_nodes=_int(values, "max_nodes", 60, 1, 500),
            max_edges=_int(values, "max_edges", 150, 0, 2_000),
            min_tracks=_int(values, "min_tracks", 5, 1, 1_000_000),
            min_together=_int(values, "min_together", 3, 1, 1_000_000),
            min_lift=_float(values, "min_lift", 1.0, 0.0, 1_000_000.0),
            family=_text(values, "family"),
            relations=relations,
        )
        _basis, span = self._years(values)
        return reads.read_graph(
            self._factory,
            scope=_choice(values, "scope", PAIR_SCOPES) or "track",
            limits=limits,
            filters=filters,
            span=span,
        )

    def _taxonomy(self, values: Mapping[str, Any], filters: Any) -> Any:
        _basis, span = self._years(values)
        return reads.read_taxonomy(
            self._factory,
            genres_per_family=_int(values, "genres_per_family", 12, 0, 200),
            artists_per_genre=_int(values, "artists_per_genre", 5, 0, 50),
            filters=filters,
            span=span,
        )

    def _artists(self, values: Mapping[str, Any], filters: Any) -> Any:
        _basis, span = self._years(values)
        everything = values.get("albums_and_songs")
        if everything is not None and not isinstance(everything, bool):
            raise ValueError("albums_and_songs must be true or false.")
        text = _text(values, "text") or ""
        options: dict[str, Any] = {
            "limit": _int(values, "limit", 20, 1, reads.MAX_ARTIST_RESULTS),
            "matching": _choice(values, "matching", ARTIST_MATCHINGS),
            "filters": filters,
            "span": span,
        }
        if everything:
            matches = reads.find_music(self._factory, text, **options)
            return {**to_document(matches), "count": len(matches.artists)}
        found = reads.find_artists(self._factory, text, **options)
        return {"artists": to_document(found), "count": len(found)}

    def _evolution(self, values: Mapping[str, Any], filters: Any) -> Any:
        artists = _names(values, "artists", required=True)
        compare = _names(values, "compare", required=False)
        basis, span = self._years(values)
        options: dict[str, Any] = {
            "grouping": _choice(values, "grouping", LANE_GROUPINGS) or "genre",
            "basis": basis,
            "matching": _choice(values, "matching", ARTIST_MATCHINGS),
            "filters": filters,
            "span": span,
        }
        if compare:
            return reads.read_artist_comparison(self._factory, artists, compare, **options)
        return reads.read_artist_evolution(self._factory, artists, **options)

    def _owned_played(self, values: Mapping[str, Any], filters: Any) -> dict[str, Any]:
        basis, span = self._years(values)
        level = cast(SeriesLevel, _choice(values, "level", ("family", "genre")) or "family")
        from beatneat.application.genre_history.models import PlayPeriod

        family = _text(values, "family")
        period = cast(PlayPeriod | None, _choice(values, "period", ("all_time", "last_12_months")))
        sources = self._sources(_account(values))
        factory = self._factory

        if basis != PLAYED_BASIS:
            owned = reads.read_owned_played(
                factory,
                level=level,
                family=family,
                filters=filters,
                plays_sources=sources,
                span=span,
                period=period,
            )
            return _owned_document(owned)

        # The summary and yearly comparison have to describe the same library and plays.
        for _attempt in range(2):
            identity = reads.plays_identity(factory, sources)
            owned = reads.read_owned_played(
                factory,
                level=level,
                family=family,
                filters=filters,
                plays_sources=sources,
                span=span,
                period=period,
            )
            years = reads.read_played_by_year(
                factory,
                level=level,
                family=family,
                filters=filters,
                plays_sources=sources,
                span=span,
                period=period,
            )
            if owned.version.key == years.version.key and identity == reads.plays_identity(
                factory, sources
            ):
                break
        else:
            raise ValueError("The Library or plays changed during this read. Try again.")

        by_year = to_document(years)
        for cell in by_year["cells"]:
            cell["tracks"] = len(cell.pop("track_ids"))
        for row in by_year["rows"]:
            row["undated_tracks"] = len(row.pop("undated_ids"))
        document = _owned_document(owned)
        document["by_year"] = by_year
        return document

    def _grid(self, values: Mapping[str, Any], filters: Any) -> Any:
        facts = ("mood", "tempo", "key")
        _basis, span = self._years(values)
        axis = _choice(values, "mood_axis", ("brightness", "intensity"))
        across = _choice(values, "mood_across", ("tempo", "energy"))
        bounds = values.get("mood_box")
        family, style = _text(values, "family"), _text(values, "style")
        if axis is not None:
            if values.get("rows_by") is not None or values.get("columns_by") is not None:
                raise ValueError(
                    "Choose either the map's mood axis or the grid's rows and columns."
                )
            if bounds is not None and (not isinstance(bounds, (tuple, list)) or len(bounds) != 4):
                raise ValueError("mood_box needs four ordered bounds: across the map, then up.")
            across = cast(MoodAcross, across or "tempo")
            return reads.read_mood_map(
                self._factory,
                axis=axis,
                across=across,
                box=MoodBox.of(axis, across, *bounds) if bounds is not None else None,
                family=family,
                style=style,
                filters=filters,
                span=span,
            )
        for name in ("mood_box", "mood_across", "style"):
            if values.get(name) is not None:
                raise ValueError(f"{name} needs a mood_axis.")
        return reads.read_fact_grid(
            self._factory,
            rows_by=_choice(values, "rows_by", facts) or "mood",
            columns_by=_choice(values, "columns_by", facts) or "tempo",
            family=family,
            filters=filters,
            span=span,
        )

    def _fingerprints(self, values: Mapping[str, Any], filters: Any) -> Any:
        _basis, span = self._years(values)
        return reads.read_fingerprints(
            self._factory,
            artists=_int(values, "artists", 24, 1, 100),
            genres=_int(values, "genres", 8, 1, 50),
            matching=_choice(values, "matching", ARTIST_MATCHINGS),
            filters=filters,
            span=span,
            similar_to=_text(values, "similar_to"),
            sort=_choice(values, "sort", FINGERPRINT_SORTS) or "tracks",
            pins=_pins(values),
        )

    def _lifecycles(self, values: Mapping[str, Any], filters: Any) -> Any:
        basis, span = self._years(values)
        return reads.read_lifecycles(
            self._factory,
            level=_choice(values, "level", ("family", "genre")) or "genre",
            basis=basis,
            family=_text(values, "family"),
            top=_int(values, "top", 24, 1, 60),
            filters=filters,
            span=span,
        )

    def _select(self, values: Mapping[str, Any], filters: Any) -> dict[str, Any]:
        documents = values.get("marks")
        if not isinstance(documents, list) or not 1 <= len(documents) <= MAX_FACETS:
            raise ValueError(f"marks must be a list of 1 to {MAX_FACETS} marks.")
        marks = [mark_from_document(item) for item in documents]
        level = _choice(values, "level", ("tracks", "albums", "artists")) or "tracks"
        limit = _int(values, "limit", 100, 0, MAX_SELECT_LIMIT)
        offset = _int(values, "offset", 0, 0, 10_000_000)
        played = any(mark.needs_plays for mark in marks)
        chosen = reads.selection(
            self._factory,
            marks,
            filters=filters,
            label=_text(values, "label") or "",
            level=level,
            plays_sources=self._sources() if played else None,
        )
        items = reads.selection_page(self._factory, chosen, limit=limit, offset=offset)
        document = self._document or (lambda item: item)
        # 0.8.64: a played mark's tracks stay here (analytics.tracks counts them again).
        drill = {key: value for key, value in chosen.drill.items() if key != "played"}
        return {
            "drill": to_document(drill),
            "label": chosen.label,
            "level": chosen.level,
            "total": chosen.tracks,
            "items": [document(item) for item in items],
            "count": len(items),
            "limit": limit,
            "offset": offset,
            "marks": [mark_document(mark) for mark in chosen.marks],
        }


__all__ = ["GenreHistoryOperations", "mark_document", "mark_from_document", "to_document"]
