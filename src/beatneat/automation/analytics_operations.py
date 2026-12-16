"""The Analytics operations (0.8.6): ``analytics.*``, every figure the Analytics workspace shows.

* ``analytics.metrics`` (read-only): the figures of one tab or of named metrics, scoped by the
  filter row (folders, genres, years), each with its rows, series, units and drill-downs.
* ``analytics.catalog`` (read-only): the tabs, every metric, the figures left out with the
  reason and, on request, the filter row's choices (the roots and the folders below them, the
  genres and the year range).
* ``analytics.tracks`` (read-only): the tracks one bar stands for (its facet and the filters),
  paged: the interface twin of a chart's drill-down into Library. 0.8.61: ``facets`` (several
  bars, a chart's multi-selection) lists the tracks of any of them, and ``level`` (a figure that
  counts albums or artists) adds how many albums or artists the listed tracks are. 0.8.64: a
  By year played mark (a ``genre_mark`` of kind ``played``) lists the tracks its bar counted,
  counted again from the plays copies (``reads.played_tracks``).

Transports validate and delegate; the figures come from ``application/library_analytics`` and
the tracks from the Library's own listing with the same drill-down filter the desktop uses.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, Final

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.library_analytics import (
    METRICS,
    TAB_IDS,
    catalog_document,
    compute_metrics,
    filter_options,
    junk_genres_in,
    tab,
)
from beatneat.application.library_statistics import library_filter
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.analytics import (
    SLICE_LEVELS,
    AnalyticsSlice,
    facet_from_document,
    facets_from_document,
    filters_from_document,
)
from beatneat.domain.library import InventoryFilter

ALL_METRICS: Final = "all"
DEFAULT_TAB: Final = "overview"
MAX_TRACKS_LIMIT: Final = 500
DEFAULT_TRACKS_LIMIT: Final = 100


def _metric_ids(metrics: object, tab_id: object) -> tuple[list[str], str | None]:
    chosen_tab: str | None = None
    if tab_id is not None:
        if not isinstance(tab_id, str) or tab_id not in TAB_IDS:
            raise ValueError("tab must be one of: " + ", ".join(TAB_IDS) + ".")
        chosen_tab = tab_id
    names: list[str] = []
    if metrics is not None:
        if not isinstance(metrics, list) or not metrics or len(metrics) > 64:
            raise ValueError("metrics must be a list of 1 to 64 metric names, or ['all'].")
        if metrics == [ALL_METRICS]:
            names = list(METRICS)
        else:
            for item in metrics:
                if not isinstance(item, str) or item not in METRICS:
                    raise ValueError(
                        f"Unknown Analytics metric: {item!r}. Open the Analytics catalog "
                        f"to see the available metrics."
                    )
            names = list(metrics)
    if chosen_tab is None and not names:
        chosen_tab = DEFAULT_TAB
    tab_metrics = list(tab(chosen_tab).metrics) if chosen_tab is not None else []
    return list(dict.fromkeys([*tab_metrics, *names])), chosen_tab


def _int(value: object, name: str, *, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer from {minimum} to {maximum}.")
    return value


def _canonical(facet: Any) -> Any:
    """A genre mark facet with the mark's own compact JSON (any equal spelling of it, other
    spacing or key order, is the same mark); other facets as they are."""

    from beatneat.domain.genre_marks import GENRE_MARK_DIMENSION, GenreMark

    if facet is None or facet.dimension != GENRE_MARK_DIMENSION:
        return facet
    return replace(facet, value=GenreMark.from_facet(facet).encoded())


class AnalyticsOperations:
    """Transport-neutral argument checks and documents of ``analytics.*``."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        document: Callable[[object], Any],
        plays_sources: Callable[[], Sequence[Any]] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._document = document
        # 0.8.64: the plays copies a By year played mark's tracks are counted from.
        self._plays_sources = plays_sources

    def _played(
        self, facets: Sequence[Any], filters: Any
    ) -> tuple[tuple[str, tuple[int, ...]], ...]:
        """The tracks of the played marks among ``facets`` (by facet value; 0.8.64: and of
        the marks by the year played)."""

        from beatneat.application.genre_history import reads
        from beatneat.domain.genre_marks import GENRE_MARK_DIMENSION, GenreMark

        marks = [
            mark
            for mark in (
                GenreMark.from_facet(item)
                for item in facets
                if item is not None and item.dimension == GENRE_MARK_DIMENSION
            )
            if mark.needs_plays
        ]
        if not marks:
            return ()
        sources = self._plays_sources() if self._plays_sources is not None else None
        found = reads.played_tracks(
            self._session_factory, marks, filters=filters, plays_sources=sources
        )
        return tuple(found.items())

    def metrics(
        self, *, metrics: object = None, tab: object = None, filters: object = None
    ) -> dict[str, Any]:
        names, chosen_tab = _metric_ids(metrics, tab)
        chosen = filters_from_document(filters)
        result = compute_metrics(self._session_factory, names, chosen)
        document = result.document()
        document["tab"] = chosen_tab
        document["filters_apply_to"] = "the figures whose filtered is true (the Library's tracks)"
        return document

    def catalog(self, *, filter_options_wanted: object = None) -> dict[str, Any]:
        if filter_options_wanted is not None and not isinstance(filter_options_wanted, bool):
            raise ValueError("filter_options must be true or false.")
        document = catalog_document()
        document["filter_options"] = (
            filter_options(self._session_factory).document() if filter_options_wanted else None
        )
        return document

    def tracks(
        self,
        *,
        facet: object = None,
        facets: object = None,
        level: object = None,
        filters: object = None,
        limit: object = None,
        offset: object = None,
    ) -> dict[str, Any]:
        # 0.8.64: a genre mark in any equal spelling is the same mark (its counted tracks are
        # kept by its own compact JSON).
        chosen_facet = _canonical(facet_from_document(facet))
        chosen_facets = tuple(_canonical(item) for item in facets_from_document(facets))
        chosen_filters = filters_from_document(filters)
        if level is not None and (not isinstance(level, str) or level not in SLICE_LEVELS):
            raise ValueError("level must be tracks, albums or artists.")
        page_limit = _int(
            limit, "limit", default=DEFAULT_TRACKS_LIMIT, minimum=1, maximum=MAX_TRACKS_LIMIT
        )
        page_offset = _int(offset, "offset", default=0, minimum=0, maximum=10_000_000)
        with self._session_factory() as session:
            # The genres the figures count as no genre (the junk_genres setting).
            analytics = AnalyticsSlice(
                chosen_filters,
                chosen_facet,
                junk_genres=junk_genres_in(session),
                facets=chosen_facets,
                level=str(level or "tracks"),
                played=self._played((chosen_facet, *chosen_facets), chosen_filters),
            )
            base = library_filter(session)
            inventory_filter = InventoryFilter(
                scope_roots=base.scope_roots,
                scope_required=base.scope_required,
                include_unavailable=False,
                analytics=analytics,
            )
            repository = InventoryRepository(session)
            total = repository.count(inventory_filter=inventory_filter)
            records = repository.list_page(
                limit=page_limit, offset=page_offset, inventory_filter=inventory_filter
            )
            # 0.8.61: an album or artist figure's own count among every listed track.
            counted = (
                {
                    analytics.level: repository.count_level(
                        inventory_filter=inventory_filter, level=analytics.level
                    )
                }
                if analytics.level != "tracks"
                else {}
            )
        return {
            "items": [self._document(item) for item in records],
            "count": len(records),
            "total": total,
            "limit": page_limit,
            "offset": page_offset,
            "slice": analytics.document(),
            **counted,
        }


__all__ = ["ALL_METRICS", "DEFAULT_TAB", "AnalyticsOperations"]
