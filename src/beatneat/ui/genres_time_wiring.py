"""How the window adds "Genres over time" to Analytics (0.8.62): the section, its data and covers.

``genres_time_section(window)`` is the ``AnalyticsSection`` the window passes to
``AnalyticsWorkspace``: built the first time the tab is opened, reading the data layer
(``ui/genres_time_data.GenreHistorySource``) on workers and the albums' stored main covers
through the Albums view's thumbnail cache (:class:`AlbumCovers`: read off the GUI thread, kept in
memory and on disk, shared with the Albums view).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QWidget
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.library_analytics import compute_metrics
from beatneat.ui import review_messages as words
from beatneat.ui.albums_controller import THUMBNAIL_SIDE, AlbumThumbnails
from beatneat.ui.analytics_workspace import AnalyticsSection
from beatneat.ui.genres_band_evolution import CoverProvider
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_models import BandAlbum
from beatneat.ui.genres_time_section import (
    SECTION_TAB,
    GenresTimeSection,
)
from beatneat.ui.plex_plays_freshness import plays_control


class AlbumCovers(CoverProvider):
    """The band view's covers: each album's stored main cover (the track the Albums view reads
    it from, ``cover_record_id``), read on a worker into the Albums view's thumbnail cache."""

    def __init__(
        self,
        parent: QObject,
        factory: Callable[[], sessionmaker[Session]],
        cache_dir: Path | None,
    ) -> None:
        super().__init__(parent)
        self._thumbnails = AlbumThumbnails(self, factory, cache_dir, lanes=1, side=THUMBNAIL_SIDE)
        self._thumbnails.ready.connect(self.ready)

    def pixmap(self, album: BandAlbum) -> QPixmap | None:
        if album.cover_record_id is None:
            return None
        return self._thumbnails.pixmap_for_record(album.key, album.cover_record_id)

    def shutdown(self) -> None:
        self._thumbnails.shutdown()


def genres_time_section(window: object) -> AnalyticsSection:
    """The section for ``window`` (the main window: its session factory, cache folder and
    whether reads run on workers)."""

    def factory() -> sessionmaker[Session]:
        found: sessionmaker[Session] = getattr(window, "_session_factory")  # noqa: B009
        return found

    def build(parent: QWidget) -> QWidget:
        from beatneat.application.genre_history import reads

        reads.reopen_worker()  # this window reads genre figures (a closed one stopped them)
        covers = AlbumCovers(parent, factory, getattr(window, "_cache_dir", None))
        # It opens at the saved Year choice (the window's settings, already in memory).
        settings = getattr(window, "_user_settings", None)
        # 0.8.64: Owned and played reads Plex's plays through the window's automation service.
        control = (
            plays_control(window) if hasattr(window, "_automation_service_for_window") else None
        )
        section = GenresTimeSection(
            GenreHistorySource(
                factory,
                getattr(window, "_cache_dir", None),
                control,
                data_dir=getattr(window, "_data_dir", None),
            ),
            background=lambda: bool(getattr(window, "_defer_startup_work", False)),
            covers=covers,
            basis=getattr(settings, "genres_over_time_year", None),
            parent=parent,
        )
        covers.setParent(section)
        # The relationship views (flow, wheel, tree, network) join the same shell.
        from beatneat.ui.genre_relations.explorer import register_relation_views, shared_loader
        from beatneat.ui.genres_time_section import GenreViewSpec

        register_relation_views(section, GenreViewSpec, factory())
        section.stale_hooks.append(shared_loader().forget)
        return section

    def warm() -> None:
        # Reads run on workers in the desktop only; the tests read in the window's process.
        if not getattr(window, "_defer_startup_work", False):
            return
        cache_dir = getattr(window, "_cache_dir", None)
        warm_genre_worker(
            factory(), None if cache_dir is None else Path(cache_dir) / "genre-history"
        )

    return AnalyticsSection(
        SECTION_TAB,
        words.ANALYTICS_EXPLORER_TAB(),
        words.ANALYTICS_EXPLORER_DESCRIPTION(),
        build,
        warm=warm,
        read_scope=lambda filters: compute_metrics(factory(), (), filters, count_tracks=True),
    )


def warm_genre_worker(factory: object, store: Path | None) -> threading.Thread | None:
    """Start the genre worker process, and its shared read, on a thread of its own: starting a
    process and making the read never run on the GUI thread (``reads.start_warm_worker``; the
    window's close joins it and starts nothing after it). A window that warms is open: the
    genre reads are reopened for it."""

    from beatneat.application.genre_history import reads

    reads.reopen_worker()
    return reads.start_warm_worker(factory, store=store)  # type: ignore[arg-type]


__all__ = ["AlbumCovers", "genres_time_section", "warm_genre_worker"]
