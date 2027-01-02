"""Library's page: its widgets, filters, pipeline counts, Albums hooks and summary line.

``LibraryPage`` builds the Library workspace (``LibraryWorkspace``, which stays on the window as
``window.library_workspace``) and owns its widgets (``window.library_page.inventory_table``,
the scope view, the action buttons, the activity bars): the folder chooser and scope, the
pipeline counts, the filter row, the track table and its track details. It runs:

* **Filters.** The search, State, Format and pipeline-stage filters over ``InventoryTableModel``,
  the filter count, Analytics' drill-downs (``open_analytics_drill``: a "From Analytics: ..." chip)
  and the Assistant's temporary filters; Show in Review for the selection or given paths.
* **The Albums view's hooks** (``AlbumsHost``): Write a cover, research, identify, Show tracks,
  Review, Sync to Plex, Play, Folder artwork and the Recycle Bin through the window's flows.
* **The summary line** (``refresh_summary``) and **Export** of the Library as a file.

The Cancel button every job shares stays on the window. Nothing here writes a media file.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from contextlib import suppress
from contextvars import copy_context
from dataclasses import dataclass, replace
from functools import partial
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

import shiboken6
from PySide6.QtCore import (
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QObject,
    QPoint,
    QSignalBlocker,
    Qt,
    QTimer,
    QUrl,
    Slot,
)
from PySide6.QtGui import QDesktopServices, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.duplicate_service import DuplicateCandidateMember
from beatneat.application.library_export import (
    LibraryExportError,
    LibraryExportFormat,
    LibraryExportPlexUnreadable,
    LibraryExportService,
    PathPrivacy,
)
from beatneat.application.mka_names import (
    configured_skipping_servers,
    library_note,
    noted_names,
)
from beatneat.application.review_queue_rows import MAX_ROWS, review_shows_any
from beatneat.application.worker_reads import inventory_rows_estimate, read_in_worker
from beatneat.audio.formats import SUPPORTED_MEDIA_LABEL
from beatneat.automation.duplicate_plex_refresh import library_plex_source
from beatneat.db.custom_tag_values import read_custom_tag_snapshots
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_plays import PlexPlaysUnreadable
from beatneat.db.recognition_repository import RecognitionRepository
from beatneat.db.repositories import (
    InventoryPipelineCounts,
    InventoryRecord,
    InventoryRepository,
    RootRepository,
    read_track_view_counts,
)
from beatneat.domain.analytics import (
    AnalyticsFilters,
    AnalyticsSlice,
    junk_genres_of,
    newer_drill,
    slice_from_drill,
)
from beatneat.domain.library import (
    InventoryFilter,
    LibraryBrowse,
    LibraryNeed,
    LibraryPlexFacet,
    LibraryQuality,
    LibraryTrackViewCounts,
    PipelineFilter,
)
from beatneat.domain.saved_views import (
    TRACK_SORT_KEYS,
    AlbumViewLayout,
    TrackViewLayout,
    ViewLayout,
)
from beatneat.domain.scope import ScanRoot
from beatneat.messages import (
    Message,
    display_date,
    display_number,
    display_time,
    inline_field,
    viewing_draft,
)
from beatneat.ui import messages_library as browse_words
from beatneat.ui import messages_pages as msg
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import ask_at_click
from beatneat.ui.albums_controller import AlbumsController, AlbumsHost, AlbumThumbnails
from beatneat.ui.albums_view import AlbumsView
from beatneat.ui.analytics_filter_text import year_range_text
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.home_workspace import plural
from beatneat.ui.inventory_table_model import unreadable_audio_text
from beatneat.ui.library_labels import source_label
from beatneat.ui.library_track_evidence import (
    DetailField,
    TrackEvidence,
    TrackEvidenceRequest,
    read_track_evidence,
)
from beatneat.ui.library_workspace import (
    DETAIL_COLUMN_COUNT,
    INVENTORY_ALBUM_COLUMN,
    INVENTORY_ARTIST_COLUMN,
    INVENTORY_COVER_COLUMN,
    INVENTORY_FORMAT_COLUMN,
    INVENTORY_LENGTH_COLUMN,
    INVENTORY_NEEDS_COLUMN,
    INVENTORY_SELECT_COLUMN,
    INVENTORY_STATE_COLUMN,
    INVENTORY_TITLE_COLUMN,
    INVENTORY_YEAR_COLUMN,
    LIBRARY_NEED_NAMES,
    TRACK_FIT,
    LibraryCallbacks,
    LibraryTrackTable,
    LibraryWorkspace,
    PipelineCounts,
    TrackHeader,
    fitted_column_widths,
)
from beatneat.ui.mixed_covers_flow import window_host as mixed_covers_host  # 0.8.17
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.notices import show_notice
from beatneat.ui.recognition_evidence import AUDD_EVIDENCE_LABEL, recognition_evidence_text
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import (
    CheckableHeaderView,
    PersistentTableBehavior,
    ScopeCheckableHeaderView,
    ScopeSelectionCheckBoxTableView,
    attach_empty_state,
    first_selected_row,
    remember_table_layout,
    selected_row_count,
)
from beatneat.ui.theme import text_size_factor
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_text import format_bytes, safe_status_error
from beatneat.ui.write_access_question import SameClick

if TYPE_CHECKING:
    from beatneat.db.operation_run_repository import RunCard
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.operation_run_job import OperationRunJob
    from beatneat.ui.saved_view_export_job import SavedViewExportJob
    from beatneat.ui.whole_rename_dialog import WholeRenameDialog
    from beatneat.ui.why_split import Suggestion

# 0.8.34 (part SA): the desktop application reads the track table once typing in the filter box
# pauses this long (each key read the table on the GUI thread, about 0.5 s a key on production).
_FILTER_TYPING_PAUSE_MS = 250
_TABLE_FRAME_MS = 16
# 0.8.61: an album or artist chart's drill-down: the count line's noun and the chip's note.
_LEVEL_NOUNS: dict[str, tuple[str, str]] = {
    "albums": ("album", "albums"),
    "artists": ("artist", "artists"),
}
_LEVEL_NOTES: dict[str, Message] = {
    "albums": words.LIBRARY_LEVEL_ALBUMS,
    "artists": words.LIBRARY_LEVEL_ARTISTS,
}


def _named_list(names: Sequence[str]) -> str:
    """``1950s, 1960s, 1970s and 2 more``."""

    more = f" and {len(names) - 3:,} more" if len(names) > 3 else ""
    return ", ".join(names[:3]) + more


def _filter_parts(filters: AnalyticsFilters) -> list[str]:
    parts: list[str] = []
    if filters.folders:
        parts.append(
            f"Folder: {filters.folders[0]}"
            if len(filters.folders) == 1
            else f"{len(filters.folders):,} folders"
        )
    if filters.genres:
        names = [genre or "No genre" for genre in filters.genres]
        parts.append(f"Genre: {names[0]}" if len(names) == 1 else f"Genres: {_named_list(names)}")
    if filters.has_range:
        parts.append(year_range_text(filters))
    return parts


def analytics_slice_label(drill: dict[str, Any], filters: AnalyticsFilters) -> str:
    """How Library names an Analytics drill-down: ``Files by format: FLAC · Genre: Rock``."""

    chart = str(drill.get("chart", "") or "")
    label = str(drill.get("label", "") or "")
    parts = [f"{chart}: {label}" if chart and label else chart or label or "Analytics"]
    return " · ".join([*parts, *_filter_parts(filters)])


def describe_analytics_slice(analytics: AnalyticsSlice) -> str:
    """0.8.61: the name of what is left of a drill-down after a chip is removed: ``Tracks by
    decade: 1950s, 1960s · Genre: Rock`` (the chart alone when no mark is left)."""

    chart = analytics.chart or "Analytics"
    marks = _named_list(analytics.facet_labels)
    head = f"{chart}: {marks}" if marks else chart
    return " · ".join([head, *_filter_parts(analytics.filters)])


def _year_chip(filters: AnalyticsFilters) -> str:
    first, last = filters.year_from, filters.year_to
    if first is None:
        years = words.LIBRARY_THROUGH_YEAR(year=str(last))
    elif last is None:
        years = words.LIBRARY_FROM_YEAR(year=str(first))
    else:
        years = str(first) if first == last else f"{first}\u2013{last}"
    label = {
        "original": words.LIBRARY_ORIGINAL_YEAR,
        "release": words.LIBRARY_RELEASED_YEAR,
        "played": words.LIBRARY_PLAYED_YEAR,
        "added": words.LIBRARY_ADDED_YEAR,
    }[filters.year_by]
    return f"{years}, {label()}"


def analytics_slice_chips(analytics: AnalyticsSlice) -> list[tuple[str, str, str]]:
    """0.8.61: the parts of a drill-down the Library can remove one by one, as
    ``(key, chip text, what removing it does)``: each mark (``facet:<n>``), then each filter of
    the Analytics filter row (``folder:<n>``, ``genre:<n>``, ``years``)."""

    chips = [
        (f"facet:{index}", name, words.LIBRARY_EXCLUDE_FACET(name=name))
        for index, name in enumerate(analytics.facet_labels)
    ]
    filters = analytics.filters
    chips += [
        (
            f"folder:{index}",
            words.LIBRARY_FILTER_FOLDER(name=folder),
            words.LIBRARY_EXCLUDE_FILTER(name=folder),
        )
        for index, folder in enumerate(filters.folders)
    ]
    for index, genre in enumerate(filters.genres):
        name = genre or words.LIBRARY_NO_GENRE()
        chips.append(
            (
                f"genre:{index}",
                words.LIBRARY_FILTER_GENRE(name=name),
                words.LIBRARY_EXCLUDE_FILTER(name=name),
            )
        )
    if filters.has_range:
        chips.append(("years", _year_chip(filters), words.LIBRARY_YEARS_CLEAR()))
    return chips


def analytics_slice_without(analytics: AnalyticsSlice, key: str) -> AnalyticsSlice | None:
    """0.8.61: the drill-down less the chip ``key`` (``analytics_slice_chips``); None when
    nothing would be left of it (every track again)."""

    kind, _sep, number = key.partition(":")
    index = int(number) if number.isdigit() else -1
    filters = analytics.filters
    if kind == "facet" and 0 <= index < len(analytics.facets):
        changed = analytics.without_facet(analytics.facets[index])
    elif kind in {"folder", "genre", "years"}:
        folders, genres = list(filters.folders), list(filters.genres)
        year_from, year_to = filters.year_from, filters.year_to
        if kind == "folder" and 0 <= index < len(folders):
            folders.pop(index)
        elif kind == "genre" and 0 <= index < len(genres):
            genres.pop(index)
        elif kind == "years":
            year_from = year_to = None
        changed = analytics.with_filters(
            replace(
                filters,
                folders=tuple(folders),
                genres=tuple(genres),
                year_from=year_from,
                year_to=year_to,
            )
        )
    else:
        return analytics
    if not changed.active:
        return None
    return replace(changed, label=describe_analytics_slice(changed))


# 0.8.64 (review T1011g): an album or artist count that couldn't be read (its Plex filter's
# plays cache can't be read just now).
LEVEL_UNCOUNTED = "couldn't be counted"


def level_count_text(level: int | str | None, singular: str, many: str) -> str:
    """The album or artist count after a drill-down's track count: " · …" while it is read,
    " · 2 albums" once read, " · albums couldn't be counted" when it couldn't be read
    (review T1011g)."""

    if level is None:
        return " · …"
    if many == "albums":
        text = (
            words.LIBRARY_LEVEL_UNKNOWN_ALBUMS()
            if isinstance(level, str)
            else words.HOME_ALBUM_COUNT(n=level)
        )
        return f" · {text}"
    if many == "artists":
        text = (
            words.LIBRARY_LEVEL_UNKNOWN_ARTISTS()
            if isinstance(level, str)
            else words.LIBRARY_LEVEL_ARTISTS_COUNT(n=level)
        )
        return f" · {text}"
    if isinstance(level, str):
        return f" · {many} {LEVEL_UNCOUNTED}"
    return f" · {plural(level, singular, many)}"


@dataclass(frozen=True, slots=True)
class _ExportPrivacy:
    """An ID selects the privacy policy. Its caption only guards against a stale display."""

    key: PathPrivacy
    caption: str

    def matches(self, key: object, caption: str) -> bool:
        return self.key == key and self.caption == caption


def export_failed_text(error: BaseException) -> str:
    """Export's status when it failed: "Export failed", and why when the Plex filter's plays
    couldn't be read (review T1011g; the details stay in the tooltip)."""

    if isinstance(error, LibraryExportPlexUnreadable):
        return words.LIBRARY_EXPORT_PLEX_FAILED()
    return words.LIBRARY_EXPORT_FAILED()


@dataclass(frozen=True, slots=True)
class SummaryRead:
    """The Library summary's counts for one operation scope (0.8.33: read off the GUI thread in
    the desktop application): the pipeline counts and the number of library folders."""

    scope_roots: tuple[ScanRoot, ...]
    scope_files: tuple[Path, ...]
    counts: InventoryPipelineCounts
    root_count: int
    # 0.8.62: the scope's .webm and .mkv files while a media server set up here skips them and
    # matroska_rename_to_mka is off, else 0 (mka_names.noted_names): the Library's note.
    matroska_names: int = 0


type _CustomDetailsKey = tuple[int, str, int, int, int, int]


@dataclass(frozen=True, slots=True)
class _CustomDetailsRead:
    key: _CustomDetailsKey
    text: str = ""


# How often Review's rows of tracks it does not list are read again before it says so.
_REVIEW_READS: Final = 2


class LibraryPage(WindowController):
    """Builds Library's page and runs its filters, Albums hooks and summary."""

    # 0.8.61: Add to MusicBrainz's page, prepared on a worker (it reads the database and writes
    # one page in the cache folder).
    _add_release_runner: TaskRunner | None = None
    # 0.8.33: the summary's background read, and whether a refresh was asked while it ran.
    _summary_runner: TaskRunner | None = None
    _summary_waiting = False
    # 0.8.34: the scope's track count (the filter count's "of N"), read on a worker in the
    # desktop application: the read, its key (scope, the table's reload) and the count.
    _total_runner: TaskRunner | None = None
    _track_details_record: InventoryRecord | None = None
    _track_evidence_request: TrackEvidenceRequest | None = None
    _track_evidence: TrackEvidence | None = None
    _track_base_fields: tuple[DetailField, ...] = ()
    _track_more_fields: tuple[DetailField, ...] = ()
    _total_wanted: tuple[InventoryFilter, int] | None = None
    _total_key: tuple[InventoryFilter, int] | None = None
    _total: LibraryTrackViewCounts | None = None
    # 0.9.11: the same counts within the filters that are on (a view keeps them).
    _views_runner: TaskRunner | None = None
    _views_wanted: tuple[InventoryFilter, int] | None = None
    _views_key: tuple[InventoryFilter, int] | None = None
    _views: LibraryTrackViewCounts | None = None
    # 0.8.61: the albums or artists among an album or artist chart's drill-down (the count
    # line's "· N albums"), read on a worker in the desktop application like the total.
    _level_runner: TaskRunner | None = None
    _level_wanted: tuple[InventoryFilter, str, int] | None = None
    _level_key: tuple[InventoryFilter, str, int] | None = None
    _level: int | str | None = None
    # 0.8.61: the view counts are read once Library has been shown (``library_shown``).
    _library_seen = False
    _total_deferred = False

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # The Albums view's Show tracks: the albums the track table lists (empty: none).
        self._albums_library_label = ""
        # 0.8.21: where those tracks came from ("Albums", or a right-click menu's list).
        self._albums_library_source = "Albums"
        # 0.8.6: the Analytics drill-down the Library shows (its filters and the bar's facet).
        self._library_analytics_slice: AnalyticsSlice | None = None
        # 0.8.64: the last opening's sequence per chart (an older one never lands after it).
        self._drill_sequences: dict[str, int] = {}
        self._folder_counts = TaskRunner(self)
        self._folder_counts.succeeded.connect(self._show_folder_counts)
        self._folders_wanted: tuple[InventoryFilter, int] | None = None
        self._custom_details_runner = TaskRunner(self)
        self._tag_undo_reader = TaskRunner(self)
        self._tag_undo_reader.succeeded.connect(self._undo_tag_entry)
        self._tag_undo_reader.failed.connect(self._tag_undo_failed)
        self._custom_details_runner.succeeded.connect(self._show_custom_details)
        self._custom_details_runner.failed.connect(self._custom_details_failed)
        self._custom_details: _CustomDetailsRead | None = None
        self._custom_details_pending: _CustomDetailsKey | None = None
        self._custom_details_wanted: _CustomDetailsKey | None = None
        self._custom_details_generation = 0
        self._custom_tag_job: OperationRunJob | None = None
        self._whole_rename: WholeRenameDialog | None = None
        self._saved_view_export_job: SavedViewExportJob | None = None
        self._recognition_evidence_runner: TaskRunner | None = None
        self._recognition_evidence_key: tuple[Path, int, int] | None = None

    def build_page(self) -> QWidget:
        self._window.scope_model.setHorizontalHeaderLabels(
            [words.LIBRARY_FOLDER(), words.LIBRARY_RECURSION()]
        )
        workspace = LibraryWorkspace(
            scope_model=self._window.scope_model,
            inventory_model=self._window.inventory_model,
            default_recursive=self._window._user_settings.default_recursive,
            callbacks=LibraryCallbacks(
                choose_folder=self._window.scan_controller.choose_folder,
                choose_files=self._window.scan_controller.choose_files,
                remove_scope_item=self._window.scan_controller.remove_selected_root,
                start_scan=self._window.scan_controller.start_scan,
                fingerprint_selected=self._window.fingerprint_controller.start_fingerprinting_selected,
                identify_selected=self._window.identification_controller.start_identification_selected,
                research_selected=self._window.identification_controller.open_research_selected,
                deep_research_selected=self._window.identification_controller.open_deep_research_selected,
                audit_selected=self._window.audio_tools_controller.audit_selected_audio,
                repair_truncated_frames=self._window.audio_tools_controller.repair_selected_truncated_frames,
                repair_duration_headers=self._window.audio_tools_controller.repair_selected_duration_headers,
                repair_flacs=self._window.audio_tools_controller.repair_selected_flacs,
                # 0.8.64: the same Tools page Tools > Audio files opens; Back returns here.
                open_mp4_container_repair=lambda: (
                    self._window.tools_wiring.open_scoped_audio_tool_from_library("mp4_container")
                ),
                replace_from_backup=self._window.audio_tools_controller.replace_selected_from_backup,
                convert_lossless=self._window.tools_wiring.open_format_conversion_from_library,
                open_audio_leveling=self._window.tools_wiring.open_audio_leveling_from_library,
                open_tempo_key=self._window.tools_wiring.open_tempo_key_from_library,
                open_lyrics=self.open_lyrics,
                open_release_fill=self.open_release_fill,
                open_local_lyrics=self.open_local_lyrics,
                open_tag_editor=self.open_tag_editor,
                open_track_list=self.open_track_list,
                open_album_details=self.open_album_details,
                why_split=lambda: self.why_split(),
                play_selected=self._window._play_selected_inventory_file,
                stop_playback=self._window._stop_playback,
                process_all=self._window.library_processing_controller.start_automatic_library_processing,
                full_auto=self._window.full_auto_controller.start_full_auto_processing,
                sync_plex=self._window.plex_sync_controller.start_manual_plex_sync,
                sync_plex_folder=self._window.plex_sync_controller.start_manual_plex_folder_sync,
                open_folder_art=self._window.tools_wiring.open_folder_art,
                open_album_duplicates=lambda: self._window.tools_wiring.open_tool(
                    "album_duplicates"
                ),
                open_plex_artists=lambda: self._window.tools_wiring.open_tool("plex_artists"),
                # 0.8.10: the tools Tools runs in five steps open there, as from Tools
                # (each page keeps a link to today's full window).
                open_artist_names=lambda: self._window.tools_wiring.open_tool("artist_names"),
                open_release_ids=lambda: self._window.open_earlier_tool(
                    "release_ids", library=True
                ),
                open_credits=lambda: self._window.open_earlier_tool("credits", library=True),
                open_comment_frames=lambda: self._window.open_earlier_tool(
                    "comment_frames", library=True
                ),
                open_content_mismatch=lambda: self._window.tools_wiring.open_tool(
                    "content_mismatch"
                ),
                open_duplicate_copies=lambda: (
                    self._window.tools_wiring.open_duplicate_copies_tool()
                ),
                open_cover_only=self._window.reviewer_decisions_controller.open_library_cover_only,
                open_plex_setup=lambda: self._window.navigation_controller.setup_open_settings(
                    "plex_enabled"
                ),
                approve_all=self._window.review_approvals_controller.approve_all_proposals,
                export_library=self.export_library,
                import_tags=self.import_tags,
                delete_selected=self._window.library_delete_controller.delete_selected_inventory,
                cancel_active_job=self._window.cancel_scan,
                toggle_identification_pause=self._window.identification_controller.toggle_identification_pause,
                cancel_identification=self._window.identification_controller.cancel_identification,
                resume_identification=self._window.identification_controller.resume_identification,
                show_in_review=self.show_selected_in_review,
                open_saved_views=self.open_saved_views,
                index_custom_tags=self.index_custom_tags,
            ),
            inventory_table_factory=LibraryTrackTable,
            inventory_header_factory=lambda table: TrackHeader(table, auto_toggle_parent=False),
        )
        self._window.library_workspace = workspace
        # 0.8.10: the header's pipeline counts (one line; each opens Library filtered).
        self.library_pipeline_counts = workspace.pipeline_counts
        # 0.8.61 (owner: no repeated banners): the roots that need a rescan and a coverage check
        # that is due are needs on Home only (``ui/home_configuration.coverage_rows``); Library
        # no longer shows its coverage notice above the tables.
        workspace_layout = workspace.layout()
        # 0.8.62: a media server set up here skips the Library's .webm and .mkv files while
        # matroska_rename_to_mka is off (application/mka_names.py); the summary reads the count.
        # Home does not list it, so it is no repeated banner.
        self.matroska_names_note = QLabel(workspace)
        self.matroska_names_note.setObjectName("libraryMatroskaNamesNote")
        self.matroska_names_note.setAccessibleName("Media servers and .webm or .mkv files")
        self.matroska_names_note.setTextFormat(Qt.TextFormat.PlainText)
        self.matroska_names_note.setWordWrap(True)
        self.matroska_names_note.setProperty("typeStyle", "caption")
        self.matroska_names_note.hide()
        if isinstance(workspace_layout, QVBoxLayout):
            # Under the header line, above the tracks.
            workspace_layout.insertWidget(1, self.matroska_names_note)

        # Transitional aliases keep established workflow methods stable while each
        # workspace is extracted from MainWindow behind its behavior tests.
        self.recursive_checkbox: QCheckBox = workspace.recursive_checkbox
        self.add_button = workspace.add_button
        self.add_files_button = workspace.add_files_button
        self.remove_button: QPushButton = workspace.remove_button
        self.scan_button: QPushButton = workspace.scan_button
        self.fingerprint_button: QPushButton = workspace.fingerprint_button
        self.identify_button: QPushButton = workspace.identify_button
        self.research_selected_button: QPushButton = workspace.research_button
        self.deep_research_selected_button: QPushButton = workspace.deep_research_button
        self.audio_integrity_button: QPushButton = workspace.audit_button
        self.repair_frames_button: QPushButton = workspace.repair_frames_button
        self.repair_duration_header_button: QPushButton = workspace.repair_duration_header_button
        self.repair_flac_button: QPushButton = workspace.repair_flac_button
        self.repair_mp4_container_button: QPushButton = workspace.repair_mp4_container_button
        self.replace_from_backup_button: QPushButton = workspace.replace_from_backup_button
        self.convert_lossless_button = workspace.convert_lossless_button
        self.audio_integrity_status: QLabel = workspace.integrity_status
        self.process_library_button: QPushButton = workspace.process_all_button
        self.full_auto_process_button: QPushButton = workspace.full_auto_button
        self.sync_plex_button: QPushButton = workspace.sync_plex_button
        self.sync_plex_folder_button: QPushButton = workspace.sync_plex_folder_button
        self.folder_art_button = workspace.folder_art_button
        self.album_duplicates_button = workspace.album_duplicates_button
        self.plex_artists_button = workspace.plex_artists_button
        self.artist_names_button = workspace.artist_names_button
        self.plex_setup_button: QPushButton = workspace.plex_setup_button
        self.approve_all_proposals_button = workspace.approve_all_button
        self.export_library_button = workspace.export_button
        self.delete_library_files_button: QPushButton = workspace.delete_button
        self.play_track_button: QPushButton = workspace.play_button
        self.cover_only_button: QPushButton = workspace.cover_only_button
        self.stop_playback_button = workspace.stop_playback_button
        self.library_export_status = workspace.export_status
        self._window.cancel_button = workspace.cancel_button
        self.identification_activity_bar = workspace.identification_activity_bar
        self.identification_activity_status: QLabel = workspace.identification_activity_status
        self.pause_identification_button: QPushButton = workspace.pause_identification_button
        self.resume_identification_button = workspace.resume_identification_button
        self.cancel_identification_button: QPushButton = workspace.cancel_identification_button
        self.scope_card = workspace.scope_card
        self.scope_view: ScopeSelectionCheckBoxTableView = workspace.scope_view
        self.scope_header: ScopeCheckableHeaderView = workspace.scope_header
        self.inventory_search_box: QLineEdit = workspace.inventory_search_box
        self.inventory_pipeline_filter: QComboBox = workspace.inventory_pipeline_filter
        # 0.8.10: the Format filter and Show in Review.
        self.inventory_format_filter = workspace.inventory_format_filter
        self.show_in_review_button: QPushButton = workspace.show_in_review_button
        self.inventory_filter_count = workspace.inventory_filter_count
        self.background_queue_status: QLabel = workspace.background_queue_status
        self.full_auto_decision_panel: FullAutoDecisionPanel = workspace.full_auto_panel
        workspace.show_auto.clicked.connect(self._window.full_auto_controller.show_previous)
        remember_table_layout(
            self.full_auto_decision_panel.queue_table,
            self._window._session_factory,
            "full-auto-queue",
        )
        self.clear_inventory_filters_button = workspace.clear_inventory_filters_button
        self.inventory_table: LibraryTrackTable = cast(LibraryTrackTable, workspace.inventory_table)
        self.inventory_header: CheckableHeaderView = cast(
            CheckableHeaderView, workspace.inventory_header
        )

        PersistentTableBehavior(
            self.scope_view,
            self._window._session_factory,
            table_id="library-scan-scope",
            column_ids=(words.LIBRARY_FOLDER.text, words.LIBRARY_RECURSION.text),
            remember_order=True,
            default_widths=(360, 140),
            default_sort_column=0,
        )

        self.scope_header.toggled_all.connect(
            self._window.library_actions_controller.toggle_all_scope_rows
        )
        self.scope_view.selectionModel().selectionChanged.connect(
            self._window.library_actions_controller.sync_scope_header_checkbox
        )
        self.scope_view.selectionModel().selectionChanged.connect(
            self._window.library_actions_controller.update_scope_actions
        )
        self._window.scope_model.modelReset.connect(
            self._window.library_actions_controller.sync_scope_header_checkbox
        )
        self._window.scope_model.rowsInserted.connect(
            self._window.library_actions_controller.sync_scope_header_checkbox
        )
        self._window.scope_model.rowsRemoved.connect(
            self._window.library_actions_controller.sync_scope_header_checkbox
        )
        # 0.8.10: a new table id: the table has the Library's own columns now (Title to
        # Folder first; the detail columns hidden until shown from the column menu).
        # 0.8.14: the track list fills the window; Details keeps its own
        # column beside the table. 0.8.15: its columns fit the width (Title, Artist, Album
        # and Folder share it, the short ones keep their content width; ui/table_fit.py).
        PersistentTableBehavior(
            self.inventory_table,
            self._window._session_factory,
            table_id="library-tracks",
            column_ids=self._window.inventory_model.headers,
            remember_order=True,
            default_widths=fitted_column_widths(self.inventory_table.font()),
            previous_column_count=INVENTORY_SELECT_COLUMN,
            fit=TRACK_FIT,
        )

        self.inventory_header.toggled_all.connect(
            self._window.library_actions_controller.toggle_all_inventory_rows
        )
        # 0.8.34 (part SA): the table's reads run on a worker in the desktop application, and
        # Select all is a selection of the filter. These run before the handlers below.
        actions = self._window.library_actions_controller
        model = self._window.inventory_model
        model.set_row_selection(self.inventory_table.selectionModel())
        model.review_warning = self._window.review_queue_controller.library_warning
        self._track_thumbnails = AlbumThumbnails(
            self,
            lambda: self._window._session_factory,
            self._window._cache_dir,
            lanes=1,
            side=88,
            exact_track=True,
        )
        self._track_thumbnails.ready.connect(self._track_thumbnail_ready)
        multiple = workspace.track_details.multiple
        multiple.change.clicked.connect(
            lambda: self._window.navigation_controller.setup_open_settings("tag_editor_batch_size")
        )
        multiple.status = self._window.status_label
        multiple.delegate.cover = lambda record: (
            self._track_thumbnails.pixmap_for_track(record)
            if self._window._user_settings.library_track_cover_thumbnails
            else None
        )
        self._track_evidence_runner = TaskRunner(self)
        self._track_evidence_runner.succeeded.connect(self._on_track_evidence)
        model.set_cover_provider(self._track_thumbnails.pixmap_for_track)
        self.inventory_table.selectionModel().selectionChanged.connect(
            actions.on_inventory_selection_changed
        )
        model.modelReset.connect(actions.on_inventory_model_reset)
        model.rowsInserted.connect(actions.on_inventory_rows_inserted)
        model.dataChanged.connect(actions.on_inventory_rows_changed)
        model.rows_reloaded.connect(actions.update_scope_actions)
        # 0.8.36 (part RB, U-01): the count follows each shown reload. On the model's reset the
        # reload was still in flight, so a filter that matched nothing kept "Loading tracks…".
        self._table_chrome_timer = QTimer(self)
        self._table_chrome_timer.setObjectName("libraryTableChrome")
        self._table_chrome_timer.setSingleShot(True)
        self._table_chrome_timer.setInterval(_TABLE_FRAME_MS)
        self._table_chrome_timer.timeout.connect(self._refresh_table_chrome)
        model.rows_reloaded.connect(self._table_rows_reloaded)
        model.loading_changed.connect(self.refresh_inventory_filter_count)
        # 0.8.36: an empty list says why, with the next step.
        self.inventory_empty_state = attach_empty_state(
            self.inventory_table,
            self._inventory_empty_message,
            action_text=self._inventory_empty_action,
            action=self.clear_inventory_filters,
        )
        model.loading_changed.connect(self.inventory_empty_state.refresh)
        workspace.selection_cleared.connect(actions.stop_select_all)
        self.inventory_table.installEventFilter(self)
        # Typing in the filter box reads once the typing pauses (each key read the table).
        self._filter_typing = QTimer(self)
        self._filter_typing.setSingleShot(True)
        self._filter_typing.setInterval(_FILTER_TYPING_PAUSE_MS)
        self._filter_typing.timeout.connect(self.apply_inventory_filters)
        self.inventory_table.file_activated.connect(self._window._open_inventory_audio_file)
        self.inventory_table.selectionModel().selectionChanged.connect(
            self._window.library_actions_controller.update_library_actions
        )
        self.inventory_table.selectionModel().selectionChanged.connect(
            self._window.library_actions_controller.update_audio_integrity_selection_status
        )
        self.inventory_table.selectionModel().selectionChanged.connect(
            self._window.library_actions_controller.sync_inventory_header_checkbox
        )
        self._window.inventory_model.modelReset.connect(
            self._window.library_actions_controller.sync_inventory_header_checkbox
        )
        self._window.inventory_model.modelReset.connect(
            self._window.library_actions_controller.update_library_actions
        )
        self._window.inventory_model.modelReset.connect(
            self._window.library_actions_controller.update_audio_integrity_selection_status
        )
        self._window.inventory_model.rowsInserted.connect(
            self._window.library_actions_controller.sync_inventory_header_checkbox
        )
        # 0.8.36 (part RA): after a filter the tracks the user selected stay
        # selected when they are still in the rows; otherwise none is (the first match was
        # selected, arming Move to the Recycle Bin on a track nobody picked). No reload selects
        # the first row by itself any more.
        self.inventory_table.set_auto_initial_selection(False)
        self._kept_inventory_selection: dict[Path, int] = {}
        self._kept_current: Path | None = None
        self._keep_selection_on_reset: Literal["filter", "tool"] | None = None
        model.rowsInserted.connect(self._restore_inventory_rows)
        self.inventory_table.selectionModel().selectionChanged.connect(
            self._forget_inventory_selection
        )
        workspace.selection_cleared.connect(self._forget_inventory_selection)
        self.inventory_header.toggled_all.connect(self._forget_inventory_selection)
        self._window.inventory_model.modelAboutToBeReset.connect(self._remember_inventory_selection)
        self._window.inventory_model.modelReset.connect(self._restore_inventory_selection)
        from beatneat.ui.local_suggestions import inventory_picker

        inventory_picker(workspace.inventory_genre_filter, "genre")
        inventory_picker(self.inventory_search_box, "search")
        self.inventory_search_box.textChanged.connect(self._inventory_search_typed)
        self.inventory_pipeline_filter.currentIndexChanged.connect(self.apply_inventory_filters)
        self.inventory_format_filter.currentIndexChanged.connect(self.apply_inventory_filters)
        workspace.inventory_quality_filter.currentIndexChanged.connect(self.apply_inventory_filters)
        workspace.inventory_needs_filter.currentIndexChanged.connect(self.apply_inventory_filters)
        workspace.inventory_plex_filter.currentIndexChanged.connect(self.apply_inventory_filters)
        workspace.inventory_genre_filter.textChanged.connect(self._inventory_search_typed)
        workspace.inventory_year_filter.textChanged.connect(self._inventory_search_typed)
        workspace.track_view_requested.connect(self.apply_inventory_filters)
        workspace.whole_rename_requested.connect(self.open_whole_rename)
        self.clear_inventory_filters_button.clicked.connect(self.clear_inventory_filters)
        workspace.analytics_filter_cleared.connect(self.clear_library_analytics_slice)
        workspace.analytics_chip_removed.connect(self.remove_analytics_chip)
        workspace.pipeline_action_requested.connect(self.handle_pipeline_action)
        workspace.pipeline_stage_requested.connect(self.handle_pipeline_stage)
        workspace.pipeline_count_requested.connect(self._open_pipeline_count)
        workspace.documentation_requested.connect(
            self._window.navigation_controller.show_documentation
        )
        # 0.8.10: the track details follow the current track; the folder chooser and
        # the Folder column follow the library folders.
        self.inventory_table.selectionModel().selectionChanged.connect(
            self.show_inventory_track_details
        )
        self.inventory_table.selectionModel().currentRowChanged.connect(
            self.show_inventory_track_details
        )
        workspace.track_details_toggled.connect(self.show_inventory_track_details)
        self.inventory_table.needs_requested.connect(self._show_row_needs)
        workspace.track_details.fix_button.clicked.connect(self._show_current_needs)
        model.rows_reloaded.connect(self.show_inventory_track_details)
        model.records_refreshed.connect(self._refresh_selected_details)
        settings = self._window._user_settings
        workspace.track_details_toggle.setChecked(settings.library_track_details_open)
        self.inventory_table.setColumnHidden(
            INVENTORY_COVER_COLUMN, not settings.library_track_cover_thumbnails
        )
        for signal in (
            self._window.scope_model.modelReset,
            self._window.scope_model.rowsInserted,
            self._window.scope_model.rowsRemoved,
            self._window.scope_model.dataChanged,
        ):
            signal.connect(self.refresh_library_roots)
        workspace.folder_chosen.connect(self._browse_folder)
        self.refresh_library_roots()
        self.full_auto_decision_panel.review_requested.connect(
            self._window.full_auto_controller.review_group
        )
        self.full_auto_decision_panel.run_undo_button.clicked.connect(
            self._window.full_auto_controller.undo_run
        )
        self.full_auto_decision_panel.pause_requested.connect(
            self._window.full_auto_controller.pause_full_auto_processing
        )
        self.full_auto_decision_panel.continue_requested.connect(
            self._window.full_auto_controller.continue_full_auto_processing
        )
        self.full_auto_decision_panel.undo_requested.connect(
            self._window.full_auto_controller.undo_full_auto_item
        )
        self.full_auto_decision_panel.album_undo_requested.connect(
            self._window.full_auto_controller.undo_full_auto_album
        )
        self.full_auto_decision_panel.cancel_requested.connect(
            self._window.full_auto_controller.cancel_full_auto_processing
        )
        self.full_auto_decision_panel.setup_requested.connect(
            self._window.full_auto_controller.open_full_auto_setup
        )
        self.full_auto_decision_panel.preview_button.clicked.connect(
            self._window.full_auto_controller.start_full_auto_processing
        )
        self.refresh_inventory_filter_count()
        self._window.library_actions_controller.update_scope_actions()
        # The Albums view: the Albums half of the header's Tracks | Albums switch.
        self._window.albums_view = AlbumsView(workspace)
        workspace.install_albums_view(self._window.albums_view)
        remember_table_layout(
            self._window.albums_view.table, self._window._session_factory, "library-albums"
        )
        self._window.albums_controller = AlbumsController(
            self._window.albums_view, self._albums_host(), self._window
        )
        details = self._window.albums_view.details
        sidecars = details.more_menu.addAction(words.LIBRARY_SIDECARS())
        sidecars.setObjectName("albumMusicSidecars")
        sidecars.setEnabled(False)
        details.more_actions["plex_music_sidecars"] = sidecars

        def prepare_sidecars() -> None:
            entries = self._window.albums_controller.selected_entries()
            item = self._window.track_menu_controller.album_sidecars(entries[:1])
            sidecars.setEnabled(item.enabled)
            sidecars.setToolTip(item.tooltip)
            sidecars.setText(
                item.text
                if item.enabled
                else words.LIBRARY_PLAYLISTS_BLOCKED(action=item.text, reason=item.tooltip)
            )
            sidecars.setData(item)

        details.more_menu.aboutToShow.connect(prepare_sidecars)
        sidecars.triggered.connect(lambda: sidecars.data().trigger())
        workspace.library_view_changed.connect(self._library_view_changed)
        workspace.library_view_chosen.connect(self._window.albums_controller.remember_view)
        self._window.cover_facts_changed.connect(self._window.albums_controller.cover_facts_changed)
        if self._window.albums_controller.state.view == "albums":
            workspace.show_library_view("albums")
        return workspace

    @Slot(str)
    def _track_thumbnail_ready(self, key: str) -> None:
        self._window.library_workspace.track_details.multiple.songs.viewport().update()
        self.inventory_table.viewport().update()
        record = self._track_details_record
        if record is not None and key == str(record.id):
            self._update_details_cover(record)

    def _update_details_cover(self, record: InventoryRecord) -> None:
        settings = self._window._user_settings
        image = (
            self._track_thumbnails.pixmap_for_track(record)
            if settings.library_track_cover_thumbnails
            else None
        )
        self._window.library_workspace.track_details.set_cover(image)

    def shutdown(self) -> None:
        self._table_chrome_timer.stop()
        self._folder_counts.leave_read()
        self._window.inventory_model.set_cover_provider(None)
        self._window.library_workspace.track_details.multiple.clear()
        self._track_thumbnails.shutdown()
        self._track_evidence_runner.discard()
        if self._recognition_evidence_runner is not None:
            self._recognition_evidence_runner.discard()
        self._custom_details_runner.discard()
        self._tag_undo_reader.leave_read()
        if self._custom_tag_job is not None:
            self._custom_tag_job.shutdown()
        if self._whole_rename is not None:
            self._whole_rename.shutdown()
        super().shutdown()

    def _albums_host(self) -> AlbumsHost:
        """What the window lends the Albums view (ui/albums_controller.py): its existing flows."""

        return AlbumsHost(
            session_factory=lambda: self._window._session_factory,
            settings=lambda: self._window._user_settings,
            cache_dir=self._window._cache_dir,
            choose_cover=self._albums_choose_cover,
            research=self._window.identification_controller.open_research_for_paths,
            deep_research=self._window.identification_controller.open_deep_research_for_paths,
            identify=self._albums_identify,
            show_tracks=self._show_album_tracks_in_library,
            show_in_review=self.show_paths_in_review,
            sync_plex=self._albums_sync_plex,
            add_to_musicbrainz=self._albums_add_to_musicbrainz,
            why_split=self.why_split,
            play=self._albums_play,
            recycle=self._albums_recycle,
            folder_posters=self._open_folder_art_for,
            read_cover_facts=self._window.open_cover_facts_dialog,
            show_artwork=lambda pixmap, title: (
                self._window.artwork_lookup_controller.show_artwork_pixmap_dialog(
                    pixmap,
                    title=title or words.LIBRARY_ALBUM_COVER_TITLE(),
                    status_text=words.LIBRARY_ALBUM_EMBEDDED_TIP(),
                )
            ),
            scan=self._window.scan_controller.start_scan,
            media_blocker=lambda: words.LIBRARY_LIBRARY_SAFE() if self._window._safe_mode else None,
            text_factor=lambda: text_size_factor(self._window._user_settings.font_size),
            main_covers=mixed_covers_host(self._window),
            # 0.8.35 (part QA): its choices saved off the GUI thread in the desktop application.
            save_in_background=lambda: bool(getattr(self._window, "_defer_startup_work", False)),
        )

    def _library_view_changed(self, view: str) -> None:
        controller = getattr(self._window, "albums_controller", None)
        if controller is None:
            return
        if view == "albums" and self._window.workspace_stack.currentIndex() == Workspace.LIBRARY:
            controller.on_shown()
        elif view != "albums":
            controller.on_hidden()

    def open_albums(self, album_filter: str | None = "needs_attention") -> None:
        """Library's Albums view, on ``album_filter`` (Home's albums line: Needs attention)."""

        self._window.navigation.setCurrentRow(Workspace.LIBRARY)
        self._window.library_workspace.show_library_view("albums")
        self._window.albums_controller.remember_view("albums")
        if album_filter is not None:
            self._window.albums_controller.set_filter(album_filter, from_result=True)
        self._window.albums_controller.on_shown()
        self._window.albums_view.current_view().setFocus()

    def _albums_choose_cover(
        self,
        record_ids: tuple[int, ...],
        stand_in: bool,
        written: Callable[[frozenset[int]], None],
    ) -> None:
        self._window.reviewer_decisions_controller.open_cover_tool(
            record_ids=record_ids,
            stand_in=stand_in,
            origin=Workspace.LIBRARY,
            origin_name="Albums",
            written=written,
        )

    def _show_album_tracks_in_library(self, paths: tuple[Path, ...], label: str) -> None:
        """Show tracks: exactly the albums' tracks in Tracks, named "From Albums: …" (Clear
        filters shows every track again)."""

        self.show_tracks_in_library(paths, label, source="Albums", select=False)

    def show_tracks_in_library(
        self, paths: tuple[Path, ...], label: str, *, source: str, select: bool = True
    ) -> None:
        """Exactly these tracks in Tracks, named "From <source>: <label>", and (``select``)
        all of them selected: the right-click menus' Show in Library (0.8.21), where every
        Library action is one right-click away. Clear filters shows every track again."""

        chosen = tuple(str(path) for path in paths)
        if not chosen:
            return
        self._window.assistant_hooks.show_assistant_tracks_in_library(chosen, label)
        self._window.library_workspace.show_library_view("tracks")
        self._albums_library_label = label
        self._albums_library_source = source
        self._window.library_workspace.set_analytics_filter(label, source=source)
        self.refresh_inventory_filter_count()
        if select:
            # 0.8.34: once the tracks are shown (read on a worker in the desktop application).
            self._window.inventory_model.when_reloaded(self._select_every_shown_track)

    def _select_every_shown_track(self) -> None:
        self.inventory_table.selectAll()
        self._window.library_actions_controller.update_library_actions()

    def _albums_identify(self, paths: tuple[Path, ...], label: str) -> None:
        """Identify: the albums' tracks shown in Tracks, all selected, then the existing flow."""

        self._show_album_tracks_in_library(paths, label)

        def identify() -> None:
            self.inventory_table.selectAll()
            self._window.identification_controller.start_identification_selected()

        # 0.8.34: once the tracks are shown (read on a worker in the desktop application).
        self._window.inventory_model.when_reloaded(identify)

    def _albums_sync_plex(self, paths: tuple[Path, ...]) -> None:
        setup_blocker = self._window.plex_sync_controller.plex_setup_blocker()
        if setup_blocker is not None:
            self._window.status_label.setText(
                words.LIBRARY_ALBUM_SYNC_UNAVAILABLE(reason=str(setup_blocker))
            )
            self._window.navigation_controller.setup_open_settings("plex_enabled")
            return
        if paths:
            self._window.plex_sync_controller.open_sync_page(
                "tracks", tuple(path.absolute() for path in paths)
            )

    def _albums_play(self, path: Path) -> None:
        self._window._playback_surface = "library"
        self._window._desktop_playback().play(path)

    def _albums_recycle(self, paths: tuple[Path, ...]) -> None:
        """Move N files to the Recycle Bin…: the Tracks button's path and remove confirmation."""

        self._window._library_delete_origin = "library"
        self._window._library_delete_continuation = None
        self._window.library_delete_controller.start_recoverable_library_delete(tuple(paths))

    def _open_folder_art_for(self, folder: Path) -> None:
        """Open Folder artwork for the Albums view's album folder."""

        self._window.tools_wiring.open_folder_art_for(folder, origin="Albums")

    def _albums_add_to_musicbrainz(self, album_key: str) -> None:
        """0.8.61: prepare the album's Add to MusicBrainz page on a worker, then open it in the
        browser. Nothing is sent until the person presses the page's Continue to MusicBrainz."""

        from beatneat.application.musicbrainz_add_release import prepare_add_release
        from beatneat.config import AppPaths

        runner = self._add_release_runner
        if runner is None:
            runner = TaskRunner(self._window)
            runner.succeeded.connect(self._on_add_release_ready)
            runner.failed.connect(self._on_add_release_failed)
            self._add_release_runner = runner
        if runner.busy:
            self._window.status_label.setText(words.LIBRARY_MB_WAIT())
            return
        factory = self._window._session_factory
        cache = self._window._cache_dir or AppPaths.from_platform().cache_dir
        folder = cache / "musicbrainz-add-release"
        self._window.status_label.setText(words.LIBRARY_MB_PREPARING())
        runner.start(
            "add_to_musicbrainz",
            lambda _progress: prepare_add_release(factory, album_key, folder),
        )

    @Slot(str, object)
    def _on_add_release_ready(self, _phase: str, result: object) -> None:
        if not isinstance(result, dict) or not result.get("page_path"):
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(result["page_path"])))
        # The local page opened, not the website's form: that opens on Continue to MusicBrainz.
        self._window.status_label.setText(
            words.LIBRARY_MB_OPENED(album=str(result.get("title") or words.LIBRARY_MB_THE_ALBUM()))
        )

    @Slot(str, str)
    def _on_add_release_failed(self, _phase: str, message: str) -> None:
        self._window.status_label.setText(words.LIBRARY_MB_ERROR(reason=message))

    def _offer_tag_editor(self) -> bool:
        window = self._window
        # 0.9.7 (owner ruling): a read-only refusal at the click also asks to switch.
        if reason := ask_at_click(window.track_menu_controller.change_blocker("files")):
            window.status_label.setText(reason)
            return False
        # The question runs a nested event loop. Compare ranges, not a list of every track.
        selection = self.inventory_table.selectionModel()
        before = selection.selection()
        generation = window.inventory_model.generation
        answer = show_notice(
            "question",
            window,
            "Edit tags",
            "The tag editor is off. Turn it on?\n\n"
            "It lets you change tags by hand. Each change keeps a backup, and Undo takes it back.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        if reason := ask_at_click(window.track_menu_controller.change_blocker("files")):
            window.status_label.setText(reason)
            return False
        if generation != window.inventory_model.generation or selection.selection() != before:
            window.status_label.setText(words.LIBRARY_TRACK_SELECTION_CHANGED())
            return False
        if not window.settings_form.enable_tag_editor():
            window.status_label.setText(words.LIBRARY_EDITOR_OFF())
            return False
        return True

    def _whole_rename_blocker(self) -> str:
        from beatneat.ui.filename_rename_controller import rename_job_conflict
        from beatneat.ui.review_items import KEEP_CURRENT_PATH_MODE

        window = self._window
        if window._safe_mode:
            return words.LIBRARY_RENAME_SAFE()
        if window._user_settings.path_update_mode == KEEP_CURRENT_PATH_MODE:
            return words.LIBRARY_RENAME_FORMAT()
        if not window._user_settings.backup_directory:
            return words.LIBRARY_RENAME_BACKUP()
        if rename_job_conflict(window):
            return words.WHOLE_WAIT()
        return window.track_menu_controller.server_change_blocker("files") or ""

    @Slot()
    def open_whole_rename(self) -> None:
        self.show_whole_rename()

    def _rename_again(self, resume: RunCard | None, selected: tuple[Path, ...] | None) -> None:
        self.show_whole_rename(resume, selected=selected)

    def show_whole_rename(
        self, resume: RunCard | None = None, *, selected: tuple[Path, ...] | None = None
    ) -> bool:
        from beatneat.ui.whole_rename_dialog import WholeRenameDialog

        window = self._window
        dialog = self._whole_rename
        started = False
        if dialog is None or not dialog.following:
            if reason := ask_at_click(self._whole_rename_blocker()):
                window.status_label.setText(reason)
                return False
            if window.writer_lease_controller.server_click(
                "rename files", partial(self._rename_again, resume, selected)
            ):
                return False
            if dialog is None:
                dialog = WholeRenameDialog(window, blocker=self._whole_rename_blocker)
                self._whole_rename = dialog
                dialog.changed.connect(self._after_whole_rename)
            if resume is not None:
                started = dialog.continue_saved(resume)
            elif selected is not None:
                dialog.begin_selection(selected)
            elif not dialog.isVisible() and not dialog.unseen:
                dialog.begin_selection(None)
        dialog.unseen = False
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return started

    @Slot()
    def _after_whole_rename(self) -> None:
        self._after_tag_write(())
        self._window.review_queue_controller.reload_review_queue()
        self.refresh_summary()
        self._window.history_controller.reload_all_history()

    def why_split(self, title: str | None = None) -> None:
        from beatneat.application.why_split import explain
        from beatneat.automation.plex_sync_catalog import saved_albums
        from beatneat.ui.why_split import WhySplitDialog

        window = self._window
        if title is None:
            record = window.library_actions_controller.first_selected_inventory_record()
            title = (record.album or "") if record else ""
        factory, settings, cache = window._session_factory, window._user_settings, window._cache_dir

        def compare(name: str, **kwargs: Any) -> dict[str, Any]:
            return explain(
                factory,
                name,
                settings=settings,
                observed=lambda rows: saved_albums(
                    cache, settings, {r.id: r.path for r in rows}, cancel=kwargs.get("cancel")
                ),
                **kwargs,
            )

        writable = window.track_menu_controller.server_change_blocker("files") is None
        dialog = WhySplitDialog(title, compare, writable, window)
        dialog.exec()
        selection = dialog.selection
        dialog.deleteLater()
        if selection:
            self._edit_tags(*selection)

    @Slot()
    def open_tag_editor(self) -> None:
        self._edit_tags()

    def _edit_tags(
        self,
        chosen: tuple[tuple[int, Path], ...] | None = None,
        suggestion: Suggestion | None = None,
    ) -> None:
        from threading import Event

        from beatneat.automation.tag_editor import MAX_TAG_BATCH
        from beatneat.ui.service_task import Progress
        from beatneat.ui.tag_editor_dialog import NAME_MATCH_SAMPLE, TagEditorDialog
        from beatneat.ui.tag_form import Common, read_selection

        window = self._window
        if window.inventory_model.reloading or self._filter_typing.isActive():
            window.status_label.setText(msg.LIBRARY_READING())
            return
        settings = window._user_settings
        if reason := window.track_menu_controller.server_change_blocker("files"):
            window.status_label.setText(reason)
            if chosen is not None:
                return
            window.writer_lease_controller.ask_to_write(
                "edit tags",
                retry=SameClick(
                    self.open_tag_editor,
                    self._window.library_actions_controller.selected_inventory_paths,
                    "Edit tags",
                ),
            )
            return
        if window.writer_lease_controller.server_click(
            "edit tags",
            SameClick(
                self.open_tag_editor,
                self._window.library_actions_controller.selected_inventory_paths,
                "Edit tags",
            ),
        ):
            return
        actions = window.library_actions_controller
        count = len(chosen) if chosen is not None else actions.inventory_selection_count()
        if count == 0:
            window.status_label.setText(words.LIBRARY_EDITOR_PICK())
            return
        limit = settings.tag_editor_batch_size
        if limit is not None and count > limit:
            window.status_label.setText(words.LIBRARY_EDITOR_LIMIT(n=limit))
            return
        if not settings.tag_editor_enabled:
            if self._offer_tag_editor():
                # Recheck the selection limit and permission against the merged settings.
                self._edit_tags(chosen, suggestion)
            return
        # 0.8.58: a large selection is listed by the dialog's worker, never here.
        source: Callable[[], Sequence[tuple[int, Path]]] = (
            (lambda: chosen or ()) if chosen is not None else actions.tag_editor_track_source()
        )
        tracks: Sequence[tuple[int, Path]] | None = None
        if count <= MAX_TAG_BATCH:
            tracks = source()
            if len(tracks) != count:
                window.status_label.setText(words.LIBRARY_TRACK_SELECTION_CHANGED())
                return
        sessions = window._session_factory

        expected = None
        draft = None
        if suggestion is not None:
            field, before, value = suggestion
            if isinstance(before, dict):
                expected = (field, before)
            draft = (field, None if isinstance(before, dict) else before, value)

        def records(ids: Sequence[int]) -> dict[int, InventoryRecord]:
            with sessions() as session:
                return InventoryRepository(session).get_by_ids(ids)

        def read(progress: Progress, cancel: Event) -> Common:
            listed = tracks if tracks is not None else source()
            if len(listed) != count:
                raise ValueError(msg.LIBRARY_EDIT_SELECTION())
            return read_selection(listed, records, progress, cancel, expected=expected)

        setup = None
        if not settings.backup_directory:
            setup = (
                msg.LIBRARY_EDIT_RECOVERY(),
                msg.LIBRARY_EDIT_SETTINGS(),
                lambda: window._open_documented_setting("safety", "backupDirectoryEdit"),
            )
        dialog = TagEditorDialog(
            tracks if tracks is not None else (),
            window.tools_wiring._tool_workflow_service,
            read_form=read,
            suggestion=draft,
            rescan=window.scan_controller.start_scan,
            setup=setup,
            open_recovery=lambda control: window._open_documented_setting("safety", control),
            completed=self.tag_edit_finished,
            track_source=None if tracks is not None else source,
            track_count=count,
            custom_fields=settings.tag_editor_custom_fields,
            session_factory=window._session_factory,
            sample_source=actions.tag_editor_track_source(limit=NAME_MATCH_SAMPLE)
            if tracks is None
            else None,
            workflows={
                "musicbrainz": window.identification_controller.open_research_selected,
                "loudness": window.tools_wiring.open_audio_leveling_from_library,
                "artwork": window.reviewer_decisions_controller.open_library_cover_only,
                "ratings": lambda: window.navigation.setCurrentRow(Workspace.DUPLICATES),
            },
            write_blocker=window.reviewer_decisions_controller.cover_only_write_blocker,
            parent=window,
        )
        dialog.changed.connect(self._after_tag_write)
        dialog.exec()
        dialog.deleteLater()

    def tag_edit_finished(self, result: dict[str, Any]) -> None:
        count = int(result["written"])
        if not count:
            return
        window = self._window
        title = msg.LIBRARY_EDIT_DONE_ONE() if count == 1 else msg.LIBRARY_EDIT_DONE(n=count)
        operation = str(result.get("operation_id") or "")
        left = int(result.get("left_out_count") or 0)
        window.status_label.setText(title)
        window.shell.announce(
            title,
            detail=msg.LIBRARY_EDIT_LEFT(n=left) if left else "",
            undo=partial(self._lookup_tag_undo, operation) if operation else None,
            view=partial(window.activity_controller.focus_operation, operation)
            if operation
            else None,
        )

    def _lookup_tag_undo(self, operation: str) -> None:
        """Use Activity's actual entry, including its group Undo. Never target the last write."""
        from beatneat.application.activity_feed import ActivityEntry, read_activity

        sessions = self._window._session_factory

        def match(entry: ActivityEntry) -> bool:
            return operation in entry.operation_ids and entry.undo_operation == "library.tags.undo"

        def lookup(_progress: object) -> ActivityEntry | None:
            feed = read_activity(sessions, offset=0, focus=match)
            return next((entry for entry in feed.entries if match(entry)), None)

        self._window.status_label.setText(msg.LIBRARY_EDIT_UNDO_WAIT())

        def start() -> None:
            self._tag_undo_reader.start(operation, lookup)

        self._tag_undo_reader.replace_when_idle(start)

    def _undo_tag_entry(self, operation: str, result: object) -> None:
        from beatneat.application.activity_feed import ActivityEntry

        entry = cast("ActivityEntry | None", result)
        activity = self._window.activity_controller
        if entry is not None and activity.can_undo(entry):
            self._window.status_label.clear()
            activity.undo(entry)
        else:
            self._tag_undo_failed(operation, "")

    def _tag_undo_failed(self, operation: str, _message: str) -> None:
        self._window.status_label.setText(msg.LIBRARY_EDIT_UNDO_MISSING())
        self._window.activity_controller.focus_operation(operation)

    def _album_text_records(self, action: str, retry: Callable[[], None]) -> list[Any] | None:
        """The selected songs' records for Paste a track list or Copy album details (0.9.8),
        after the same checks as Edit tags: the writer, the tag editor setting and the limit."""

        from beatneat.domain.track_list import MAX_TRACK_LIST_ENTRIES

        window = self._window
        if reason := window.track_menu_controller.server_change_blocker("files"):
            window.status_label.setText(reason)
            window.writer_lease_controller.ask_to_write(
                action,
                retry=SameClick(
                    retry, window.library_actions_controller.selected_inventory_paths, action
                ),
            )
            return None
        if window.writer_lease_controller.server_click(
            action,
            SameClick(retry, window.library_actions_controller.selected_inventory_paths, action),
        ):
            return None
        actions = window.library_actions_controller
        count = actions.inventory_selection_count()
        if count == 0:
            window.status_label.setText(words.LIBRARY_EDITOR_PICK())
            return None
        settings = window._user_settings
        limit = min(
            settings.tag_editor_batch_size or MAX_TRACK_LIST_ENTRIES, MAX_TRACK_LIST_ENTRIES
        )
        if count > limit:
            window.status_label.setText(words.LIBRARY_EDITOR_LIMIT(n=limit))
            return None
        if not settings.tag_editor_enabled:
            if self._offer_tag_editor():
                retry()
            return None
        records = list(actions.selected_inventory_records(limit=count))
        if len(records) != count:
            window.status_label.setText(words.LIBRARY_TRACK_SELECTION_CHANGED())
            return None
        return records

    @Slot()
    def open_track_list(self) -> None:
        """0.9.8: Paste a track list for the selected songs of one album."""

        from beatneat.domain.track_list import TrackListSong
        from beatneat.ui.album_text_dialogs import TrackListDialog

        records = self._album_text_records("paste a track list", self.open_track_list)
        if records is None:
            return
        window = self._window
        dialog = TrackListDialog(
            [
                TrackListSong(
                    inventory_id=record.id,
                    path=str(record.path),
                    track_number=record.track_number,
                    duration_seconds=record.duration_seconds,
                    title=record.title,
                )
                for record in records
            ],
            window.tools_wiring._tool_workflow_service,
            write_blocker=window.reviewer_decisions_controller.cover_only_write_blocker,
            parent=window,
        )
        dialog.changed.connect(self._after_tag_write)
        dialog.exec()
        dialog.deleteLater()

    @Slot()
    def open_album_details(self) -> None:
        """0.9.8: Copy album details from one selected song to the others."""

        from beatneat.ui.album_text_dialogs import AlbumDetailsDialog, DetailsSong

        records = self._album_text_records("copy album details", self.open_album_details)
        if records is None:
            return
        window = self._window
        if len(records) < 2:
            window.status_label.setText(words.COPY_DETAILS_PICK())
            return

        def shown(record: Any) -> dict[str, str]:
            values = {
                "album": record.album,
                "album_artist": record.album_artist,
                "date": record.date or (str(record.year) if record.year else None),
                "genre": record.genre,
                "publisher": record.publisher,
                "disc_number": record.disc_number,
                "disc_total": record.disc_total,
                "track_total": record.track_total,
            }
            return {key: str(value) for key, value in values.items() if value}

        dialog = AlbumDetailsDialog(
            [
                DetailsSong(
                    inventory_id=record.id,
                    path=str(record.path),
                    title=record.title,
                    values=shown(record),
                    has_cover=bool(record.artwork_count),
                )
                for record in records
            ],
            window.tools_wiring._tool_workflow_service,
            write_blocker=window.reviewer_decisions_controller.cover_only_write_blocker,
            parent=window,
        )
        dialog.changed.connect(self._after_tag_write)
        dialog.exec()
        dialog.deleteLater()

    @Slot()
    def open_release_fill(self) -> None:
        from beatneat.ui.release_fill_dialog import ReleaseFillDialog

        window = self._window
        if reason := window.track_menu_controller.server_change_blocker("files"):
            window.status_label.setText(reason)
            window.writer_lease_controller.ask_to_write(
                "fill release details",
                retry=SameClick(
                    self.open_release_fill,
                    self._window.library_actions_controller.selected_inventory_paths,
                    "Fill release details",
                ),
            )
            return
        if window.writer_lease_controller.server_click(
            "fill release details",
            SameClick(
                self.open_release_fill,
                self._window.library_actions_controller.selected_inventory_paths,
                "Fill release details",
            ),
        ):
            return
        actions = window.library_actions_controller
        dialog = ReleaseFillDialog(
            window.tools_wiring._tool_workflow_service,
            track_source=actions.tag_editor_track_source(),
            selected_count=actions.inventory_selection_count(),
            disc=window._user_settings.fill_missing_disc_titles,
            sorts=window._user_settings.fill_missing_sort_names,
            artists=window._user_settings.fill_missing_song_artists,
            conductor=window._user_settings.fill_missing_conductor,
            credits=tuple(
                role
                for role in ("orchestra", "soloists")
                if getattr(window._user_settings, f"fill_missing_{role}")
            ),
            write_blocker=window.reviewer_decisions_controller.cover_only_write_blocker,
            parent=window,
        )
        dialog.changed.connect(self._after_tag_write)
        dialog.limit_requested.connect(dialog.accept)
        dialog.limit_requested.connect(window.navigation_controller.setup_open_settings)
        dialog.exec()
        dialog.deleteLater()

    @Slot()
    def open_local_lyrics(self) -> None:
        from beatneat.ui.local_lyrics_dialog import LocalLyricsDialog

        window = self._window
        if reason := window.track_menu_controller.server_change_blocker("files"):
            window.status_label.setText(reason)
            window.writer_lease_controller.ask_to_write(
                "add lyrics",
                retry=SameClick(
                    self.open_local_lyrics,
                    self._window.library_actions_controller.selected_inventory_paths,
                    "Add lyrics",
                ),
            )
            return
        if window.writer_lease_controller.server_click(
            "add lyrics",
            SameClick(
                self.open_local_lyrics,
                self._window.library_actions_controller.selected_inventory_paths,
                "Add lyrics",
            ),
        ):
            return
        actions = window.library_actions_controller
        if actions.inventory_selection_count() != 1:
            window.status_label.setText(words.LOCAL_LYRICS_PICK())
            return
        selected = actions.tag_editor_track_source()()
        if len(selected) != 1:
            window.status_label.setText(words.LIBRARY_TRACK_SELECTION_CHANGED())
            return
        dialog = LocalLyricsDialog(
            selected[0],
            window.tools_wiring._tool_workflow_service,
            enabled=window._user_settings.local_lyrics_enabled,
            write_blocker=window.reviewer_decisions_controller.cover_only_write_blocker,
            parent=window,
        )
        dialog.changed.connect(self._after_tag_write)
        dialog.exec()
        dialog.deleteLater()

    @Slot()
    def open_lyrics(self) -> None:
        from beatneat.ui.lyrics_batch_dialog import LyricsBatchDialog

        window = self._window
        dialog = LyricsBatchDialog(
            window._create_ui_automation_service,
            # 0.9.7 review: it writes here only; a read-only window asks at Save.
            write_blocker=window.reviewer_decisions_controller.local_write_blocker(
                "save the lyrics"
            ),
            parent=window,
        )
        dialog.changed.connect(self._after_tag_write)
        dialog.exec()
        dialog.deleteLater()

    @Slot(object)
    def _after_tag_write(self, paths: object) -> None:
        self._custom_details = None
        window = self._window
        changed = cast("tuple[Path, ...]", paths)
        if not changed:
            # 0.8.58: a large tag edit names no paths (refreshing 300,000 rows one by one
            # would stall the window): the shown page is read again in the background.
            window.inventory_model.reload()
        for path in changed:
            window._queue_live_list_refresh(path, review=True, history=True)
        window.shell.mark_home_stale()
        window.activity_controller.mark_stale()
        if not window._undo_restore_runner.busy:
            window._restore_restart_safe_undo_in_background()

    @Slot(str)
    def handle_pipeline_action(self, action: str) -> None:
        if action == "add_folder":
            self._window.scan_controller.choose_folder()
        elif action == "scan":
            self._window.scan_controller.start_scan()
        elif action == "open_review":
            self._window.navigation.setCurrentRow(Workspace.REVIEW)
        elif action == "open_applied":
            self.handle_pipeline_stage(6)
        elif action in {"filter_not_fingerprinted", "filter_ready_to_identify"}:
            self.show_library_state(action.removeprefix("filter_"))

    @Slot(int)
    def handle_pipeline_stage(self, stage: int) -> None:
        """Open the workspace associated with one explicit pipeline stage."""

        if stage in {2, 3}:
            self.show_library_state("not_fingerprinted" if stage == 2 else "ready_to_identify")
            return
        if stage == 1:
            self._window.navigation.setCurrentRow(Workspace.LIBRARY)
            self.inventory_table.setFocus()
            return
        if stage in {4, 5, 6}:
            if stage != 6 and getattr(self._window, "_review_state_filter", "all") != "all":
                self._window._review_state_filter = "all"
                self._window.review_workspace.filter_chips.set_current("all")
                self._window.review_queue_controller.show_review_filter_change()
            self._window.navigation.setCurrentRow(Workspace.REVIEW)
            # 0.8.58: Review has no pipeline band; the stage highlights its destination.
            self._window.review_workspace.set_active_phase(stage)
            if stage == 4:
                self._window.review_page.review_table.setFocus()
            elif stage == 5:
                self._window.review_workspace.reveal_apply_destination()
                self._window.review_page.review_action_status.setText(words.LIBRARY_APPLY_STAGE())
                self._window.library_actions_controller.update_library_actions()
                self._window.review_page.apply_file_changes_button.setFocus()
            else:
                self._window.review_page.review_action_status.setText(words.LIBRARY_APPLIED_STAGE())
                QTimer.singleShot(0, self.show_applied_review_rows)

    @Slot()
    def show_applied_review_rows(self) -> None:
        """Filter Review to only current applied rows."""

        self._window._review_state_filter = "applied"
        self._window.review_workspace.filter_chips.set_current("applied")
        self._window.review_page.review_search_box.blockSignals(True)
        self._window.review_page.review_search_box.clear()
        self._window.review_page.review_search_box.blockSignals(False)
        self._window.review_queue_controller.show_review_filter_change()
        if self._window.review_page.review_model.rowCount() > 0:
            self._window.review_page.review_table.selectRow(0)
            self._window.review_page.review_table.scrollTo(
                self._window.review_page.review_model.index(0, 0),
                QAbstractItemView.ScrollHint.PositionAtTop,
            )
        self._window.review_page.review_table.setFocus()
        # Selecting the first applied row updates the Review detail pane and can
        # process deferred table-state work. Reassert the requested ordering so
        # the visible indicator and the row order both describe Applied-first.
        self._window.review_page.review_header.setSortIndicator(6, Qt.SortOrder.AscendingOrder)
        self._window.review_page.review_table.sortByColumn(6, Qt.SortOrder.AscendingOrder)
        self._window.review_page.review_table.setFocus()

    @Slot()
    def _inventory_search_typed(self) -> None:
        """A key in the filter box: the desktop application reads once typing pauses (0.8.34;
        each key read the table on the GUI thread, about 0.5 s a key on production)."""

        if self._window._defer_startup_work:
            self._filter_typing.start()
            self.refresh_inventory_filter_count()
            return
        self.apply_inventory_filters()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Escape in the track table stops a Select all still being read (0.8.34)."""

        if (
            watched is self.inventory_table
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
            and self._window.library_actions_controller.stop_select_all_on_escape()
        ):
            event.accept()
            return True
        return super().eventFilter(watched, event)

    @Slot()
    def apply_inventory_filters(self) -> None:
        pipeline_value = self.inventory_pipeline_filter.currentData()
        if not isinstance(pipeline_value, str):
            return
        self._filter_typing.stop()
        # The Library's own filters replace a view of the Assistant's (or an album's) tracks.
        self._window._assistant_library_paths = ()
        if getattr(self, "_albums_library_label", ""):
            self._albums_library_label = ""
            analytics = self._library_analytics_slice
            self._window.library_workspace.set_analytics_filter(
                None if analytics is None else analytics.label
            )
        if self._window._inventory_select_all_pending:
            self._window.library_actions_controller.stop_select_all()
        self._keep_selection_on_reset = "filter"
        self._window.inventory_model.set_filter(self._chosen_filter())
        if not (self._window.inventory_model.reloading or self.inventory_table.isEnabled()):
            self.refresh_inventory_filter_count()  # the rows are here, and it still says Reading
        # 0.8.34: in the desktop application the rows arrive from a worker; the rows on screen
        # stay until then, and these steps run on the newest filter's rows.
        self._window.inventory_model.when_reloaded(self._after_filter_reload)

    def _chosen_filter(self) -> InventoryFilter:
        """What the Library's search, filters, view and Analytics bar list together."""

        scope_roots = tuple(self._window.scan_controller.roots_from_model())
        scope_files = tuple(self._window.scan_controller._selected_scope_files)
        return InventoryFilter(
            text=self.inventory_search_box.text(),
            pipeline=cast(PipelineFilter, self.inventory_pipeline_filter.currentData()),
            scope_roots=scope_roots,
            scope_files=scope_files,
            scope_required=bool(scope_roots or scope_files),
            include_unavailable=False,
            folder=self._window.library_workspace.chosen_folder,
            analytics=self._library_analytics_slice,
            formats=self._inventory_formats(),
            browse=self._track_browse(),
        )

    def _track_browse(self) -> LibraryBrowse:
        workspace = self._window.library_workspace
        settings = self._window._user_settings
        year_text = workspace.inventory_year_filter.text()
        year = (
            int(year_text)
            if year_text.isdecimal() and workspace.inventory_year_filter.hasAcceptableInput()
            else None
        )
        plex = cast(LibraryPlexFacet, workspace.inventory_plex_filter.currentData() or "any")
        return LibraryBrowse(
            view=workspace.current_track_view,
            quality=cast(LibraryQuality, workspace.inventory_quality_filter.currentData() or "any"),
            genre=workspace.inventory_genre_filter.text().replace("\x00", "").strip() or None,
            year=year,
            need=cast(LibraryNeed | None, workspace.inventory_needs_filter.currentData() or None),
            plex=plex,
            plex_source=(
                library_plex_source(settings, self._window._data_dir) if plex != "any" else None
            ),
            junk_genres=junk_genres_of(settings),
            recent_days=settings.library_recent_changes_days,
            recent_include_outside=settings.library_recent_changes_include_outside,
        )

    def apply_track_view_settings(self, changed: Collection[str]) -> None:
        """Apply the saved display choices and refresh the current Recent scope."""

        settings = self._window._user_settings
        workspace = self._window.library_workspace
        if "tag_editor_batch_size" in changed:
            self._window.library_actions_controller.update_library_actions()
            self.show_inventory_track_details()
        if "library_track_details_open" in changed:
            workspace.track_details_toggle.setChecked(settings.library_track_details_open)
        if "library_track_cover_thumbnails" in changed:
            self.inventory_table.setColumnHidden(
                INVENTORY_COVER_COLUMN, not settings.library_track_cover_thumbnails
            )
        if {"library_recent_changes_days", "library_recent_changes_include_outside"}.intersection(
            changed
        ):
            if workspace.current_track_view == "recently_changed":
                self.apply_inventory_filters()
            else:
                self.refresh_inventory_filter_count()
        if workspace.inventory_plex_filter.currentData() != "any" and any(
            field.startswith("plex_") for field in changed
        ):
            self.apply_inventory_filters()

    def reload_after_tool_write(self) -> None:
        """Keep checked source paths that survive a tool's write or its Undo."""
        actions = self._window.library_actions_controller
        actions.prepare_tool_reload()
        self._keep_selection_on_reset = "tool"
        self._window.inventory_model.reload()
        self._window.inventory_model.when_reloaded(actions.check_tool_reload)

    def _after_filter_reload(self) -> None:
        # 0.8.36 (U-15): the selection was kept or cleared when the rows arrived
        # (``_restore_inventory_selection``); the first match is no longer selected.
        self._restore_active_inventory_stages()
        self._window.library_actions_controller.update_library_actions()

    @Slot()
    def _forget_inventory_selection(self) -> None:
        self._kept_inventory_selection = {}
        self._kept_current = None

    @Slot()
    def _remember_inventory_selection(self) -> None:
        """Remember the ticks just before a filter or a tool replaces the rows."""
        if self._keep_selection_on_reset != "tool":
            self._forget_inventory_selection()
        if not self._keep_selection_on_reset:
            return
        model = self._window.inventory_model
        selection = self.inventory_table.selectionModel()
        for index in selection.selectedRows():
            with suppress(IndexError):
                record = model.record_at(index.row())
                self._kept_inventory_selection[record.path] = record.id
        current = selection.currentIndex()
        if current.isValid() and self._kept_inventory_selection:
            with suppress(IndexError):
                self._kept_current = model.record_at(current.row()).path

    @Slot()
    def _restore_inventory_selection(self) -> None:
        self._restore_inventory_rows(None, 0, self._window.inventory_model.rowCount() - 1)
        if self._keep_selection_on_reset != "tool":
            self._forget_inventory_selection()
        self._keep_selection_on_reset = None

    def _restore_inventory_rows(self, _parent: object, first: int, last: int) -> None:
        """Match only songs still present. Later pages follow a tool refresh until a new choice."""
        keys, current = self._kept_inventory_selection, self._kept_current
        if not keys or self._window._inventory_select_all_pending:
            return
        model = self._window.inventory_model
        chosen = QItemSelection()
        focus = None
        for row in range(first, last + 1):
            record = model.record_at(row)
            if keys.pop(record.path, None) == record.id:
                chosen.select(model.index(row, 0), model.index(row, model.columnCount() - 1))
                if focus is None or record.path == current:
                    focus = model.index(row, 0)
        if focus is not None:
            selection = self.inventory_table.selectionModel()
            flags = QItemSelectionModel.SelectionFlag
            selection.select(chosen, flags.Select | flags.Rows)
            if (
                not selection.currentIndex().isValid()
                or current == model.record_at(focus.row()).path
            ):
                selection.setCurrentIndex(focus, flags.NoUpdate)
        # Our own selectionChanged also cleared the saved ticks. Keep only those yet to load.
        if keys and model.canFetchMore():
            self._kept_inventory_selection, self._kept_current = keys, current
        else:
            self._forget_inventory_selection()

    def _restore_active_inventory_stages(self) -> None:
        """Reapply live worker state immediately after a filter-driven model reset."""

        stage = (
            self._window.library_processing_controller._library_processing_current_stage.casefold()
        )
        column, label = (
            (3, "Checking…")
            if stage == "audit"
            else (4, "Fingerprinting…")
            if stage == "fingerprint"
            else (6, "Deep Research…")
            if stage == "deep research"
            else (6, "Researching…")
        )
        for path in self._window._library_processing_active_paths:
            self._window.inventory_model.set_live_stage(path, column=column, label=label)
        if self._window._identification_thread is not None:
            direct_label = (
                "Deep Research…"
                if self._window.identification_controller._identification_mode == "deep_research"
                else "Researching…"
            )
            for path in self._window._identification_active_paths:
                self._window.inventory_model.set_live_stage(path, column=6, label=direct_label)

    def _inventory_formats(self) -> tuple[str, ...]:
        """The Format filter's extensions (0.8.10); () for any format."""

        value = self.inventory_format_filter.currentData()
        return tuple(part for part in value.split(",") if part) if isinstance(value, str) else ()

    def reset_inventory_filter_controls(self) -> None:
        """Clear the search and facets without applying the controls one at a time."""

        workspace = self._window.library_workspace
        choices = (
            self.inventory_pipeline_filter,
            self.inventory_format_filter,
            workspace.inventory_quality_filter,
            workspace.inventory_needs_filter,
            workspace.inventory_plex_filter,
        )
        text = (
            self.inventory_search_box,
            workspace.inventory_genre_filter,
            workspace.inventory_year_filter,
        )
        for control in (*choices, *text):
            control.blockSignals(True)
        for edit in text:
            edit.clear()
        for combo in choices:
            combo.setCurrentIndex(0)
        workspace.set_track_view("all")
        workspace.choose_folder_view(None)
        for control in (*choices, *text):
            control.blockSignals(False)

    def _inventory_filtered(self) -> bool:
        return (
            bool(self.inventory_search_box.text().strip())
            or self.inventory_pipeline_filter.currentData() not in (None, "all")
            or bool(self._inventory_formats())
            or self._library_analytics_slice is not None
            or self._window.library_workspace.chosen_folder is not None
            or self._track_browse().active
        )

    def _inventory_empty_message(self) -> str:
        """Keep a lightweight loading frame until the first page is ready."""

        if self._window.inventory_model.reloading:
            return words.LIBRARY_LOADING()
        # 0.8.64 (review T1011f): the Plex filter's plays can't be read (not "no match").
        problem = str(getattr(self._window.inventory_model, "read_problem", "") or "")
        if problem:
            return problem
        query = self.inventory_search_box.text().strip()
        if query:
            return words.LIBRARY_EMPTY_QUERY(query=query)
        if self._inventory_filtered():
            return words.LIBRARY_EMPTY_FILTER()
        return words.LIBRARY_EMPTY()

    def _inventory_empty_action(self) -> str:
        if self._window.inventory_model.reloading:
            return ""
        return words.LIBRARY_CLEAR_FILTERS() if self._inventory_filtered() else ""

    @Slot()
    def clear_inventory_filters(self) -> None:
        self.set_library_analytics_slice(None, apply=False)
        self.reset_inventory_filter_controls()
        self.apply_inventory_filters()

    @staticmethod
    def _read_complete_total(
        factory: SessionFactory, unfiltered_scope: InventoryFilter
    ) -> LibraryTrackViewCounts:
        # 0.8.61: in a worker process on a large library (``worker_reads.read_in_worker``).
        # Recently changed decodes the verified journals: on the desktop's worker thread that
        # Python took turns with the window on the interpreter lock, and Library's first open
        # (when the counts are read since 0.8.61) answered about twice as slowly as 0.8.60's.
        return read_in_worker(
            read_track_view_counts,
            factory,
            (unfiltered_scope,),
            rows=inventory_rows_estimate(factory),
        )

    @Slot()
    def _browse_folder(self) -> None:
        workspace = self._window.library_workspace
        folder = workspace.chosen_folder
        text = browse_words.READING_FOLDER(
            folder=str(folder.path) if folder else browse_words.ALL_FOLDERS()
        )
        status = self._window.status_label
        status.setText(text)
        revision = status.revision
        self.apply_inventory_filters()

        def finished() -> None:
            if status.revision == revision:
                status.setText(self.inventory_filter_count.text())

        self._window.inventory_model.when_reloaded(finished)

    def _count_folders(self, scope: InventoryFilter, total: LibraryTrackViewCounts | None) -> None:
        view = self._window.library_workspace
        view.all_folders.set_count(total.all if total else None)
        key = (scope, self._window.inventory_model.inventory_revision)
        if key == self._folders_wanted:
            return
        self._folders_wanted = key
        factory = self._window._session_factory
        for button in view.folder_buttons.values():
            button.set_count(None)
        if not scope.scope_roots:
            self._folder_counts.discard()
            return

        def count() -> dict[Path, int]:
            with factory() as session:
                repository = InventoryRepository(session)
                return {
                    root.path.absolute(): repository.count(
                        inventory_filter=InventoryFilter(folder=root, include_unavailable=False)
                    )
                    for root in scope.scope_roots
                }

        runner = self._folder_counts

        def start() -> None:
            runner.start("library_folder_counts", lambda _progress: (key, count()))

        runner.replace_when_idle(start)

    @Slot(str, object)
    def _show_folder_counts(self, _phase: str, result: object) -> None:
        key, counts = cast(tuple[tuple[InventoryFilter, int], dict[Path, int]], result)
        if key != self._folders_wanted:
            return
        for path, button in self._window.library_workspace.folder_buttons.items():
            button.set_count(counts.get(path))

    def _complete_total(self, unfiltered_scope: InventoryFilter) -> LibraryTrackViewCounts | None:
        """Read all track view counts once per shown scope on the desktop worker."""

        if not (self._window._defer_startup_work or self._window.inventory_model.background_reload):
            return self._read_complete_total(self._window._session_factory, unfiltered_scope)
        key = (unfiltered_scope, self._window.inventory_model.inventory_revision)
        if self._total_key == key and self._total is not None:
            return self._total
        if self._inventory_filtered():
            self._library_seen = True  # a filter is someone using Library
        if not self._library_seen and not self._window.library_workspace.isVisible():
            # 0.8.61: the counts (Recently changed reads the verified journals) wait until
            # Library is shown or filtered; at start-up they held the interpreter beside
            # Home's reads.
            self._total_deferred = True
            return self._total if self._total_key is not None else None
        runner = self._total_runner
        if runner is None:
            runner = TaskRunner(self._window)
            runner.succeeded.connect(self._on_complete_total_read)
            runner.busy_changed.connect(self._on_complete_total_runner_busy)
            self._total_runner = runner
        self._total_wanted = key
        if not runner.busy:
            factory = self._window._session_factory
            runner.start(
                "library_total",
                lambda _progress: (key, self._read_complete_total(factory, unfiltered_scope)),
            )
        # The last count of the same scope stands until the new one arrives.
        return self._total if self._total_key is not None and self._total_key[0] == key[0] else None

    def library_shown(self) -> None:
        """Library was shown (0.8.61): read the view counts a start-up left for this."""

        self._library_seen = True
        if self._total_deferred:
            self._total_deferred = False
            QTimer.singleShot(0, self.refresh_inventory_filter_count)

    @Slot(str, object)
    def _on_complete_total_read(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 2:
            return
        key, total = result
        if not isinstance(total, LibraryTrackViewCounts):
            return
        self._total_key, self._total = key, total
        if key == self._total_wanted:
            self.refresh_inventory_filter_count()

    @classmethod
    def _read_view_counts(
        cls, factory: SessionFactory, within: InventoryFilter
    ) -> LibraryTrackViewCounts | None:
        try:
            return cls._read_complete_total(factory, within)
        except PlexPlaysUnreadable:
            return None  # the table says why nothing is listed

    def _view_counts(
        self, unfiltered_scope: InventoryFilter, counted: LibraryTrackViewCounts | None
    ) -> LibraryTrackViewCounts | None:
        """0.9.11: what each view would list now: the search, the filters and the Analytics bar
        stay on when a view is chosen. ``counted``: the whole scope's. None until a desktop
        worker has read them."""

        chosen = self._chosen_filter()
        within = replace(chosen, browse=replace(chosen.browse, view="all"))
        if within == unfiltered_scope:
            return counted
        window = self._window
        if not (window._defer_startup_work or window.inventory_model.background_reload):
            return self._read_view_counts(window._session_factory, within)
        key = (within, window.inventory_model.inventory_revision)
        if self._views_key == key:
            return self._views
        runner = self._views_runner
        if runner is None:
            runner = TaskRunner(window)
            runner.succeeded.connect(self._on_view_counts_read)
            self._views_runner = runner
        self._views_wanted = key
        if not runner.busy:
            factory = window._session_factory
            runner.start(
                "library_view_counts",
                lambda _progress: (key, self._read_view_counts(factory, within)),
            )
        return None

    @Slot(str, object)
    def _on_view_counts_read(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 2:
            return
        self._views_key, self._views = result
        if self._views_wanted is not None:
            # These, or those of a newer filter chosen while they were read.
            QTimer.singleShot(0, self.refresh_inventory_filter_count)

    @staticmethod
    def _read_level_count(
        factory: SessionFactory, inventory_filter: InventoryFilter, level: str
    ) -> int | str:
        try:
            with factory() as session:
                return InventoryRepository(session).count_level(
                    inventory_filter=inventory_filter, level=level
                )
        except PlexPlaysUnreadable:
            # 0.8.64 (review T1011g): says it couldn't count, not " · …" for good.
            return LEVEL_UNCOUNTED

    def _level_count(self, inventory_filter: InventoryFilter, level: str) -> int | str | None:
        """0.8.61: the albums or artists among the listed tracks (an album or artist chart's
        drill-down), read once per filter on the desktop worker (None until it is read; review
        T1011g: :data:`LEVEL_UNCOUNTED` when it couldn't be read)."""

        if not self._window._defer_startup_work:
            return self._read_level_count(self._window._session_factory, inventory_filter, level)
        key = (inventory_filter, level, self._window.inventory_model.inventory_revision)
        if self._level_key == key:
            return self._level
        runner = self._level_runner
        if runner is None:
            runner = TaskRunner(self._window)
            runner.succeeded.connect(self._on_level_count_read)
            self._level_runner = runner
        self._level_wanted = key
        if not runner.busy:
            factory = self._window._session_factory
            runner.start(
                "library_level_count",
                lambda _progress: (key, self._read_level_count(factory, inventory_filter, level)),
            )
        return None

    @Slot(str, object)
    def _on_level_count_read(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 2:
            return
        if not isinstance(result[1], int | str):
            return
        self._level_key, self._level = result
        if self._level_key == self._level_wanted:
            self.refresh_inventory_filter_count()
        elif self._level_wanted is not None:
            # A newer filter came while this one was read: read it now.
            QTimer.singleShot(0, self.refresh_inventory_filter_count)

    @Slot(bool)
    def _on_complete_total_runner_busy(self, busy: bool) -> None:
        if not busy and self._total_wanted is not None and self._total_wanted != self._total_key:
            QTimer.singleShot(0, self.refresh_inventory_filter_count)

    @Slot()
    def refresh_inventory_filter_count(self, *_args: object) -> None:
        # A late model signal or queued refresh can arrive while the window is shut down or
        # its children are being deleted (0.8.34): there is nothing left to count for.
        if getattr(self._window, "_components_shut_down", False) or not shiboken6.isValid(
            self._window.scope_model
        ):
            return
        scope_roots = tuple(self._window.scan_controller.roots_from_model())
        scope_files = tuple(self._window.scan_controller._selected_scope_files)
        settings = self._window._user_settings
        unfiltered_scope = InventoryFilter(
            scope_roots=scope_roots,
            scope_files=scope_files,
            scope_required=bool(scope_roots or scope_files),
            include_unavailable=False,
            browse=LibraryBrowse(
                junk_genres=junk_genres_of(settings),
                recent_days=settings.library_recent_changes_days,
                recent_include_outside=settings.library_recent_changes_include_outside,
            ),
        )
        model = self._window.inventory_model
        typing = getattr(self, "_filter_typing", None)
        reading = model.reloading or (typing is not None and typing.isActive())
        workspace = self._window.library_workspace
        workspace.selection_bar.setEnabled(not reading)
        workspace.track_details.setEnabled(not reading)
        self.inventory_table.setEnabled(not reading)
        self.inventory_filter_count.setEnabled(not reading)
        if reading:
            folder = workspace.chosen_folder
            text = (
                browse_words.READING_FOLDER(folder=folder.path.name or str(folder.path))
                if folder
                else msg.LIBRARY_READING()
                if model.rowCount()
                else words.LIBRARY_LOADING()
            )
            self.inventory_filter_count.setText(text)
            self.inventory_filter_count.setAccessibleDescription(text)
            self._window.library_workspace.set_track_view_counts(None)
            self._window.library_workspace.inventory_paging_hint.clear()
            return
        counted = self._complete_total(unfiltered_scope)
        self._count_folders(unfiltered_scope, counted)
        self._window.library_workspace.set_track_view_counts(
            self._view_counts(unfiltered_scope, counted)
        )
        complete_total = (
            words.LIBRARY_TOTAL_UNKNOWN()
            if counted is None
            else words.LIBRARY_MENU_PATHS(n=counted.all)
        )
        filtered_count = words.LIBRARY_FILTERED(shown=model.total_rows, total=complete_total)
        active = self._inventory_filtered()
        if self._window._assistant_library_paths and self._albums_library_label:
            source = getattr(self, "_albums_library_source", "Albums")
            text = words.LIBRARY_FROM_TRACKS(count=filtered_count, source=source_label(source))
        elif self._window._assistant_library_paths:
            text = words.LIBRARY_FROM_ASSISTANT(count=filtered_count)
        elif active:
            text = filtered_count
            # 0.8.61: an album or artist chart's drill-down also says how many albums or
            # artists the tracks are (the chart's count).
            analytics = self._library_analytics_slice
            if analytics is not None and analytics.level in _LEVEL_NOUNS:
                level = self._level_count(model.inventory_filter, analytics.level)
                singular, many = _LEVEL_NOUNS[analytics.level]
                text += level_count_text(level, singular, many)
        else:
            if counted is None:
                shown_total = model.total_for_shown_filter(unfiltered_scope)
                if shown_total is not None:
                    complete_total = words.LIBRARY_MENU_PATHS(n=shown_total)
            text = complete_total
        paging = ""
        if model.canFetchMore() or model.fetching:
            # 0.8.34: the table lists a page at a time; Ctrl+End and the scroll bar's end reach
            # the last row loaded, and the count says how many that is.
            hint = words.LIBRARY_FIRST_LOADING if model.fetching else words.LIBRARY_FIRST_MORE
            paging = hint(shown=model.rowCount())
        problem = str(getattr(model, "read_problem", "") or "")
        if problem and not model.reloading:
            # 0.8.64 (review T1011f): why nothing is listed, not "0 of N tracks".
            text, paging = problem, ""
        self.inventory_filter_count.setText(text)
        self.inventory_filter_count.setAccessibleDescription(text)
        self._window.library_workspace.inventory_paging_hint.setText(paging)

    # 0.8.6: drill-downs from Home's health charts and Analytics ---------------------
    @Slot(object, object)
    def open_analytics_drill(self, drill: object, filters: object = None) -> None:
        """Open what a chart's mark stands for: its tracks in Library (with the Analytics
        filters), a Library pipeline filter, Activity at a journal's newest row or a workspace."""

        if not isinstance(drill, dict) or not newer_drill(drill, self._drill_sequences):
            return
        kind = drill.get("kind")
        chosen = filters if isinstance(filters, AnalyticsFilters) else AnalyticsFilters()
        if kind == "library":
            # 0.8.61: one mark, or a chart's multi-selection (``facets``). The genres the chart
            # counted as no genre: the junk_genres setting.
            self.show_library_slice(
                slice_from_drill(
                    drill,
                    chosen,
                    label=analytics_slice_label(drill, chosen),
                    junk_genres=junk_genres_of(self._window._user_settings),
                )
            )
        elif kind == "library_pipeline":
            self.show_library_state(str(drill.get("pipeline", "")))
        elif kind == "history":
            self._window.shell.open_history(str(drill.get("tab", "")))
        elif kind == "workspace":
            target = {
                "duplicates": Workspace.DUPLICATES,
                "review": Workspace.REVIEW,
                "library": Workspace.LIBRARY,
            }.get(str(drill.get("workspace")))
            if target is not None:
                self._window.navigation.setCurrentRow(target)

    def show_library_slice(self, analytics: AnalyticsSlice) -> None:
        """Library lists exactly an Analytics bar's tracks (the search and pipeline filters
        are cleared so the count matches the bar)."""

        self.reset_inventory_filter_controls()
        self._window.navigation.setCurrentRow(Workspace.LIBRARY)
        # 0.8.61: on the Tracks page. When the Library last showed the Albums view, a drill-down
        # filtered the hidden track list and left every album on screen.
        self._window.library_workspace.show_library_view("tracks")
        self.set_library_analytics_slice(analytics)

    def set_library_analytics_slice(
        self, analytics: AnalyticsSlice | None, *, apply: bool = True
    ) -> None:
        self._library_analytics_slice = analytics
        workspace = self._window.library_workspace
        workspace.set_analytics_filter(None if analytics is None else analytics.label)
        # 0.8.61: each mark and filter of a drill-down in a chip of its own (two or more).
        chips = [] if analytics is None else analytics_slice_chips(analytics)
        workspace.set_analytics_chips(chips if len(chips) > 1 else [])
        note = None if analytics is None else _LEVEL_NOTES.get(analytics.level)
        workspace.set_analytics_level_note(None if note is None else note())
        if apply:
            self.apply_inventory_filters()

    @Slot(str)
    def remove_analytics_chip(self, key: str) -> None:
        """0.8.61: a drill-down chip's remove: the Library lists the rest (every track again
        when nothing is left)."""

        analytics = self._library_analytics_slice
        if analytics is None:
            return
        self.set_library_analytics_slice(analytics_slice_without(analytics, key))

    @Slot()
    def clear_library_analytics_slice(self) -> None:
        self.set_library_analytics_slice(None)

    # 0.8.61: Back and Forward (ui/navigation_places.py) ------------------------------------

    def navigation_place(
        self, view: str | None = None
    ) -> tuple[str, tuple[tuple[str, object], ...]]:
        """Library's place for Back and Forward: ``view`` ("tracks" or "albums"; the one shown
        when None) and what a return restores. Albums: the Albums view's filter. Tracks: every
        filter of the track list, the Analytics bar it lists and the tracks another workspace
        asked it to show."""

        workspace = self._window.library_workspace
        shown = view or workspace.library_view
        if shown == "albums":
            controller = getattr(self._window, "albums_controller", None)
            album_filter = str(controller.state.filter) if controller is not None else ""
            return "albums", (("album_filter", album_filter),)
        return "tracks", (
            ("text", self.inventory_search_box.text()),
            ("pipeline", self.inventory_pipeline_filter.currentData()),
            ("format", self.inventory_format_filter.currentData()),
            ("quality", workspace.inventory_quality_filter.currentData()),
            ("needs", workspace.inventory_needs_filter.currentData()),
            ("plex", workspace.inventory_plex_filter.currentData()),
            ("genre", workspace.inventory_genre_filter.text()),
            ("year", workspace.inventory_year_filter.text()),
            ("track_view", workspace.current_track_view),
            ("folder", workspace.chosen_folder),
            ("analytics", self._library_analytics_slice),
            ("paths", tuple(self._window._assistant_library_paths)),
            ("listed", self._albums_library_label),
            ("source", self._albums_library_source),
        )

    def restore_navigation_place(self, view: str, state: dict[str, object]) -> None:
        """Show ``view`` with the filters ``navigation_place`` read (Back and Forward). Only
        what is shown changes: the track list reads its rows again, once, when its filters
        differ; nothing is selected, written or run."""

        workspace = self._window.library_workspace
        if view == "albums":
            workspace.show_library_view("albums")
            controller = getattr(self._window, "albums_controller", None)
            album_filter = state.get("album_filter")
            if (
                controller is not None
                and isinstance(album_filter, str)
                and album_filter
                and album_filter != controller.state.filter
            ):
                controller.set_filter(album_filter)
            return
        workspace.show_library_view("tracks")
        if not state or dict(self.navigation_place("tracks")[1]) == state:
            return
        paths = state.get("paths")
        if isinstance(paths, tuple) and paths:
            label = str(state.get("listed") or "")
            if label:
                self.show_tracks_in_library(
                    tuple(Path(str(path)) for path in paths),
                    label,
                    source=str(state.get("source") or "Albums"),
                    select=False,
                )
            else:
                self._window.assistant_hooks.show_assistant_tracks_in_library(
                    tuple(str(path) for path in paths), ""
                )
            return
        choices = (
            (self.inventory_pipeline_filter, state.get("pipeline")),
            (self.inventory_format_filter, state.get("format")),
            (workspace.inventory_quality_filter, state.get("quality")),
            (workspace.inventory_needs_filter, state.get("needs")),
            (workspace.inventory_plex_filter, state.get("plex")),
        )
        texts = (
            (self.inventory_search_box, state.get("text")),
            (workspace.inventory_genre_filter, state.get("genre")),
            (workspace.inventory_year_filter, state.get("year")),
        )
        controls = [control for control, _value in (*choices, *texts)]
        for control in controls:
            control.blockSignals(True)
        try:
            for combo, value in choices:
                found = combo.findData(value)
                combo.setCurrentIndex(found if found >= 0 else 0)
            for edit, text in texts:
                edit.setText(text if isinstance(text, str) else "")
            folder = state.get("folder")
            workspace.choose_folder_view(folder if isinstance(folder, ScanRoot) else None)
            track_view = state.get("track_view")
            if isinstance(track_view, str) and track_view in workspace.track_view_buttons:
                workspace.set_track_view(track_view)
        finally:
            for control in controls:
                control.blockSignals(False)
        analytics = state.get("analytics")
        self.set_library_analytics_slice(
            analytics if isinstance(analytics, AnalyticsSlice) else None, apply=False
        )
        self.apply_inventory_filters()

    # 0.8.10: the Library header, Show in Review and the track details -------------
    @Slot(str)
    def _open_pipeline_count(self, key: str) -> None:
        """Open what a header count stands for: Library filtered to it, or Review."""

        if key == "to_review":
            # 0.9.11: the proposals it counted, not every state under an earlier search.
            self.handle_pipeline_stage(4)
            self._window.review_queue_controller.show_whole_state("decide")
            return
        self.show_library_state("all" if key == "scanned" else key)

    def show_library_state(self, state: str, *, text: str = "") -> None:
        """0.9.11: list every song of one State (``text``: and of this search). A number of the
        whole Library, or one of its songs, led here, so a search, filter, view or Analytics bar
        chosen earlier would list fewer than it said, or not the song."""

        index = self.inventory_pipeline_filter.findData(state)
        if index < 0:
            return
        self.set_library_analytics_slice(None, apply=False)
        self.reset_inventory_filter_controls()
        self.inventory_pipeline_filter.blockSignals(True)
        self.inventory_pipeline_filter.setCurrentIndex(index)
        self.inventory_pipeline_filter.blockSignals(False)
        self.inventory_search_box.blockSignals(True)
        self.inventory_search_box.setText(text)
        self.inventory_search_box.blockSignals(False)
        self._window.navigation.setCurrentRow(Workspace.LIBRARY)
        self._window.library_workspace.show_library_view("tracks")
        self.apply_inventory_filters()
        self.inventory_table.setFocus()

    @Slot()
    def show_missing_covers(self) -> None:
        """Open the No cover view from Tools, with each track's existing Fix action."""

        self.set_library_analytics_slice(None, apply=False)
        self.reset_inventory_filter_controls()
        workspace = self._window.library_workspace
        workspace.show_library_view("tracks")
        workspace.set_track_view("no_cover")
        self.apply_inventory_filters()
        self._window.navigation.setCurrentRow(Workspace.LIBRARY)
        self.inventory_table.setFocus()

    @Slot()
    def show_video_tracks(self) -> None:
        """0.8.61: open Library on the files with a video track (State: With a video track),
        the files Duplicates leaves out; the other filters are cleared first."""

        self.show_library_state("video_track")

    @Slot()
    def show_selected_in_review(self) -> None:
        """Open Review with the selected tracks' proposals selected (those that have one)."""

        # 0.8.34: every row of the filter while Select all holds them.
        self.show_paths_in_review(
            self._window.library_actions_controller.selected_inventory_paths()
        )

    def show_paths_in_review(
        self, selected: tuple[Path, ...], *, proposals_wait: bool = False, research: bool = False
    ) -> None:
        """Open Review with these tracks' proposals selected (the Library, an album, a tool).
        ``proposals_wait``: the caller knows that each of them has one."""

        paths = tuple(Path(path).absolute() for path in selected)
        if not paths:
            return
        if research:
            self._window.review_queue_controller.show_research(paths)
        elif getattr(self._window, "_review_state_filter", "all") != "all":
            self._window.review_queue_controller.set_review_state_filter("all")
        self._window.navigation.setCurrentRow(Workspace.REVIEW)
        self._select_in_review(paths, proposals_wait, reads=_REVIEW_READS)
        self._window.review_page.review_table.setFocus()

    def _select_in_review(self, paths: tuple[Path, ...], proposals_wait: bool, reads: int) -> None:
        """Select the rows of ``paths``. 0.9.9: the rows shown can be older than the proposals
        (another program made them, or a check on the background server): these tracks are read
        again first, at most ``reads`` times."""

        queue, status = (
            self._window.review_queue_controller,
            self._window.review_page.review_action_status,
        )
        if reads < _REVIEW_READS:
            status.clear()  # it said that they were being read
        # 0.8.33: matched with the loaded rows' index, not a ``Path`` made per queue row.
        wanted = queue.review_paths_in_queue(paths)
        if wanted:
            queue.select_review_paths(wanted)
        missing = len(paths) - len(wanted)
        if not missing:
            return
        found = frozenset(wanted)
        absent = tuple(path for path in paths if path not in found)
        # Above the incremental refresh size, do one full background refresh.
        # A synchronous database probe here would block the window.
        full_read = len(absent) > MAX_ROWS
        if reads and (full_read or proposals_wait or self._waits_in_review(absent)):
            status.setText(words.HANDOFF_READING())
            queue.reload_review_queue(
                # The first read of the queue still runs: it brings these rows too.
                after_write=bool(self._window._review_items),
                changed_paths=absent,
                follow_saved_covers=False,
                then=partial(
                    self._select_in_review, paths, proposals_wait, 0 if full_read else reads - 1
                ),
            )
            return
        status.setText(
            words.LIBRARY_REVIEW_MISSING(n=missing) if wanted else words.LIBRARY_REVIEW_NONE()
        )

    def _waits_in_review(self, paths: tuple[Path, ...]) -> bool:
        """Whether Review would show a proposal of one of these tracks, as stored now. A whole
        library is not asked about."""

        with self._window._session_factory() as session:
            return review_shows_any(session, paths)

    @Slot()
    def refresh_library_roots(self, *_args: object) -> None:
        roots = tuple(
            root.path.absolute() for root in self._window.scan_controller.roots_from_model()
        )
        self._window.inventory_model.set_library_roots(roots)
        self._window.library_workspace.set_library_roots(
            roots,
            files=len(self._window.scan_controller._selected_scope_files),
            scan_roots=self._window.scan_controller.roots_from_model(),
        )

    @Slot(object)
    def _refresh_selected_details(self, paths: frozenset[Path]) -> None:
        record = self._track_details_record
        if (record is not None and record.path in paths) or (
            not self._window.library_workspace.track_details.multiple.isHidden()
        ):
            self.show_inventory_track_details()

    @Slot()
    def show_inventory_track_details(self, *_args: object) -> None:
        """Show the current track or a bounded summary of several selected tracks."""

        if getattr(self._window, "_components_shut_down", False):
            return
        workspace = self._window.library_workspace
        if not workspace.track_details_toggle.isChecked():
            workspace.track_details.multiple.clear()
            self._clear_track_evidence()
            return
        pane = workspace.track_details
        selection = self.inventory_table.selectionModel()
        actions = self._window.library_actions_controller
        count = actions.inventory_selection_count()
        model = self._window.inventory_model
        if count > 1:
            self._clear_track_evidence()
            one_album = False
            if count <= 64 and selected_row_count(selection) == count:
                records = (model.record_at(index.row()) for index in selection.selectedRows())
                album_keys = {
                    (
                        (record.album_artist or record.artist or "").strip().casefold(),
                        (record.album or "").strip().casefold(),
                    )
                    for record in records
                }
                one_album = len(album_keys) == 1 and bool(next(iter(album_keys))[1])
            pane.multiple.choose(
                actions.details_selection(),
                self._window._session_factory,
                self._window._user_settings.tag_editor_batch_size,
            )
            pane.show_selection(count, one_album)
            workspace._fit_details()
            return

        row = first_selected_row(selection)
        if row is None or not 0 <= row < model.rowCount():
            self._clear_track_evidence()
            pane.show_selection(0)
            return
        record = model.record_at(row)
        self._track_details_record = record
        state = model.index(row, INVENTORY_STATE_COLUMN)
        pane.show_track(
            record.title or record.filename,
            record.artist or words.LIBRARY_UNCREDITED(),
            str(state.data() or ""),
            str(state.data(Qt.ItemDataRole.ToolTipRole) or ""),
            path=record.path,
            album=" · ".join(
                value
                for value in (record.album, str(record.year or (record.date or "")[:4]))
                if value
            ),
            issues=str(model.index(row, INVENTORY_NEEDS_COLUMN).data() or "")
            if record.needs or record.recent_change == "outside"
            else "",
            facts=(
                str(model.index(row, INVENTORY_LENGTH_COLUMN).data() or ""),
                str(model.index(row, INVENTORY_FORMAT_COLUMN).data() or ""),
                str(model.index(row, 3).data() or ""),
            ),
        )
        self._update_details_cover(record)
        pane.fix_button.setVisible(count == 1 and bool(record.needs))
        undo = (
            self._window.track_menu_controller.last_change_undo_item((record.path,))
            if count == 1 and self._window._last_file_receipt is not None
            else None
        )
        if undo is None:
            pane.set_undo(None)
        else:
            pane.set_undo(undo.trigger, enabled=undo.enabled, tooltip=undo.tooltip)
        fields: list[tuple[str, str, str]] = [
            (words.LIBRARY_FULL_PATH(), str(record.path), str(record.path))
        ]
        more: list[DetailField] = []
        for column in (
            INVENTORY_TITLE_COLUMN,
            INVENTORY_ARTIST_COLUMN,
            INVENTORY_ALBUM_COLUMN,
            INVENTORY_YEAR_COLUMN,
            INVENTORY_LENGTH_COLUMN,
            INVENTORY_FORMAT_COLUMN,
            INVENTORY_STATE_COLUMN,
            *range(2, DETAIL_COLUMN_COUNT),
        ):
            value = model.data(model.index(row, column))
            tooltip = model.data(model.index(row, column), int(Qt.ItemDataRole.ToolTipRole))
            fields.append(
                (
                    str(model.headerData(column, Qt.Orientation.Horizontal) or ""),
                    "" if value is None else str(value),
                    tooltip if isinstance(tooltip, str) else "",
                )
            )
            if 2 <= column < DETAIL_COLUMN_COUNT and column != 3:
                more.append(fields[-1])
        # 0.8.x (unreleased; part Y): why the audio cannot be read, in plain words, right after
        # the State row.
        unreadable = unreadable_audio_text(record)
        if unreadable:
            fields.insert(min(8, len(fields)), (words.LIBRARY_UNREADABLE(), unreadable, unreadable))
            more.insert(0, (words.LIBRARY_UNREADABLE(), unreadable, unreadable))
        extras: list[DetailField] = []
        extras.append((words.LIBRARY_SIZE(), format_bytes(record.size_bytes), ""))
        if record.sample_rate:
            extras.append(
                (
                    words.LIBRARY_SAMPLE_RATE(),
                    f"{display_number(record.sample_rate / 1000)} kHz"
                    if viewing_draft()
                    else f"{record.sample_rate / 1000:g} kHz",
                    "",
                )
            )
        if custom := self._indexed_custom_details(record):
            tooltip = "<p>" + escape(custom).replace("\n", "<br>") + "</p>"
            extras.append((words.LIBRARY_CUSTOM(), custom, tooltip))
        self._track_base_fields = (*fields, *extras)
        self._track_more_fields = (*more, *extras)
        self._request_track_evidence(record)
        self._show_track_evidence()
        self._load_recognition_evidence((record.path, record.size_bytes, record.modified_time_ns))

    def _clear_track_evidence(self) -> None:
        self._custom_details_wanted = None
        self._load_recognition_evidence(None)
        self._track_details_record = None
        self._track_evidence_request = None
        self._track_evidence = None
        self._track_evidence_runner.discard()

    def _need_menu(self, row: int) -> QMenu | None:
        model = self._window.inventory_model
        if not 0 <= row < model.rowCount():
            return None
        record = model.record_at(row)
        if not record.needs:
            return None
        menu = QMenu(self._window.library_workspace)
        menu.setObjectName("libraryNeedFixMenu")
        selection = self.inventory_table.selectionModel()
        original_selection = selection.selection()
        generation = model.generation

        def fix(need: LibraryNeed) -> None:
            if (
                model.reloading
                or model.generation != generation
                or selection.selection() != original_selection
            ):
                self._window.status_label.setText(words.LIBRARY_NEED_CHANGED())
                return
            self._run_need_fix(row, record, need)

        menu.aboutToHide.connect(menu.deleteLater)
        for need in record.needs:
            action = menu.addAction(
                words.LIBRARY_FIX_NEED(need=inline_field(LIBRARY_NEED_NAMES[need]()))
            )
            action.triggered.connect(lambda _checked=False, choice=need: fix(choice))
        return menu

    @Slot(int, QPoint)
    def _show_row_needs(self, row: int, position: QPoint) -> None:
        menu = self._need_menu(row)
        if menu is not None:
            menu.popup(position)

    @Slot()
    def _show_current_needs(self) -> None:
        row = first_selected_row(self.inventory_table.selectionModel())
        if row is None:
            return
        button = self._window.library_workspace.track_details.fix_button
        self._show_row_needs(row, button.mapToGlobal(QPoint(0, button.height())))

    def _run_need_fix(self, row: int, original: InventoryRecord, need: LibraryNeed) -> None:
        window = self._window
        model = window.inventory_model
        if not 0 <= row < model.rowCount():
            return
        current = model.record_at(row)
        if (
            current.id != original.id
            or current.path != original.path
            or current.size_bytes != original.size_bytes
            or current.modified_time_ns != original.modified_time_ns
            or need not in current.needs
        ):
            window.status_label.setText(words.LIBRARY_NEED_CHANGED())
            return
        if need == "damaged":
            window.navigation.setCurrentRow(Workspace.REVIEW)
            window.lazy_pages.ensure(Workspace.REVIEW)
            review = window.review_page
            review.review_queue_tabs.setCurrentWidget(review.damaged_sources_panel)
            review.damaged_sources_panel.select_path(current.path)
            return
        if need == "similar_audio":
            window.look_alikes_controller.review_track_look_alikes(
                DuplicateCandidateMember(
                    current.id, current.path, current.size_bytes, current.modified_time_ns
                )
            )
            return
        if need == "incomplete_album":
            window.track_menu_controller.show_in_albums_item((current.path,)).trigger()
            return
        self.inventory_table.selectRow(row)
        if window.library_actions_controller.selected_inventory_paths() != (current.path,):
            return
        key = "write_cover" if need == "no_cover" else "edit_tags"
        item = next(
            (
                item
                for item in window.track_menu_controller.library_menu().shown_items()
                if item.key == key
            ),
            None,
        )
        if item is not None and item.enabled:
            item.trigger()
        elif item is not None:
            window.status_label.setText(item.tooltip)

    def _request_track_evidence(self, record: InventoryRecord) -> None:
        settings = self._window._user_settings
        request = TrackEvidenceRequest(
            record=record,
            model_generation=self._window.inventory_model.shown_reloads,
            recent_days=settings.library_recent_changes_days,
            plex_source=library_plex_source(settings, self._window._data_dir),
        )
        if request == self._track_evidence_request:
            return
        self._track_evidence_request = request
        self._track_evidence = None
        factory = self._window._session_factory
        runner = self._track_evidence_runner
        # The read returns display rows. Carry the window's catalog into this one worker
        # call, never setting the thread's locale or touching a widget there.
        context = copy_context()

        def start() -> None:
            runner.start(
                "track_details",
                lambda _progress: (request, context.run(read_track_evidence, factory, request)),
            )

        runner.replace_when_idle(start)

    @Slot(str, object)
    def _on_track_evidence(self, _phase: str, result: object) -> None:
        request, evidence = cast(tuple[TrackEvidenceRequest, TrackEvidence], result)
        if request is self._track_evidence_request:
            self._track_evidence = evidence
            self._show_track_evidence()

    def _show_track_evidence(self) -> None:
        workspace = self._window.library_workspace
        evidence = self._track_evidence or TrackEvidence()
        record = self._track_details_record
        recent: tuple[DetailField, ...] = ()
        if record is not None and record.recent_change == "outside":
            recent = ((words.LIBRARY_LAST(), words.LIBRARY_OUTSIDE(), ""),)
        elif evidence.last_change is not None:
            local = evidence.last_change.astimezone()
            when = (
                f"{display_date(local.date())} {display_time(local)}"
                if viewing_draft()
                else local.strftime("%Y-%m-%d %H:%M")
            )
            recent = ((words.LIBRARY_LAST_VERIFIED(), when, ""),)
        activity = (
            self._window.track_menu_controller.show_in_activity_item((record.path,)).trigger
            if evidence.last_change is not None and record is not None
            else None
        )
        workspace.track_details.set_activity(activity)
        pane = workspace.track_details
        pane.show_proposals(evidence.changes)
        pane.show_fields((*self._track_more_fields, *evidence.plex, *recent))
        pane.fields = [
            (label, value)
            for label, value, _ in (
                *evidence.proposed,
                *self._track_base_fields,
                *evidence.plex,
                *recent,
            )
        ]

    @Slot()
    def refresh_recognition_evidence(self) -> None:
        self._recognition_evidence_key = None
        self.show_inventory_track_details()

    def _load_recognition_evidence(self, key: tuple[Path, int, int] | None) -> None:
        if key == self._recognition_evidence_key:
            return
        self._recognition_evidence_key = key
        panel = self._window.library_workspace.track_details
        panel.set_recognition_evidence("")
        runner = self._recognition_evidence_runner
        if key is None:
            if runner is not None:
                runner.discard()
            return
        if runner is None:
            runner = TaskRunner(self)
            runner.succeeded.connect(self._show_recognition_evidence)
            self._recognition_evidence_runner = runner
        sessions = self._window._session_factory
        path = key[0]

        def read(_progress: object) -> str:
            with sessions() as session:
                evidence = RecognitionRepository(session).evidence_for_path(path)
            if evidence is None:
                return ""
            return f"{AUDD_EVIDENCE_LABEL}\n{recognition_evidence_text(evidence)}"

        active_runner = runner

        def start() -> None:
            active_runner.start("recognition_evidence", read)

        runner.replace_when_idle(start)

    @Slot(str, object)
    def _show_recognition_evidence(self, _phase: str, result: object) -> None:
        if isinstance(result, str):
            self._window.library_workspace.track_details.set_recognition_evidence(result)

    def _indexed_custom_details(self, record: InventoryRecord) -> str:
        key = (
            record.id,
            normalize_path(record.path),
            record.size_bytes,
            record.modified_time_ns,
            self._window.inventory_model.generation,
            self._custom_details_generation,
        )
        self._custom_details_wanted = key
        if self._custom_details is not None and self._custom_details.key == key:
            return self._custom_details.text
        if not self._custom_details_runner.busy:
            self._custom_details_pending = key
            factory = self._window._session_factory
            context = copy_context()
            read_details = self._read_custom_details
            self._custom_details_runner.start(
                "track_custom_details",
                lambda _progress: context.run(read_details, factory, key),
            )
        return ""

    @staticmethod
    def _read_custom_details(factory: SessionFactory, key: _CustomDetailsKey) -> _CustomDetailsRead:
        inventory_id, path, size, modified, _generation, _projection = key
        with factory() as session:
            snapshot = read_custom_tag_snapshots(session, (inventory_id,)).get(inventory_id)
        if snapshot is None or (
            snapshot.normalized_path,
            snapshot.size_bytes,
            snapshot.modified_time_ns,
        ) != (path, size, modified):
            return _CustomDetailsRead(
                key,
                words.LIBRARY_CUSTOM_UNINDEXED(),
            )
        lines = [f"{name}: {words.LIBRARY_CUSTOM_TOO_LONG()}" for name in snapshot.too_long]
        lines.extend(f"{name}: {' · '.join(values)}" for name, values in snapshot.values.items())
        details = "\n".join(lines)
        if len(details) > 2_048:
            details = details[:2_048].rstrip() + words.LIBRARY_CUSTOM_MORE()
        return _CustomDetailsRead(key, details)

    @Slot(str, object)
    def _show_custom_details(self, _phase: str, result: object) -> None:
        if not isinstance(result, _CustomDetailsRead):
            return
        self._custom_details_pending = None
        self._custom_details = result
        if self._custom_details_wanted is not None and (
            result.text or result.key != self._custom_details_wanted
        ):
            self.show_inventory_track_details()

    @Slot(str, str)
    def _custom_details_failed(self, phase: str, _message: str) -> None:
        if self._custom_details_pending is not None:
            self._show_custom_details(phase, _CustomDetailsRead(self._custom_details_pending))

    @Slot()
    def index_custom_tags(self) -> None:
        from beatneat.ui.operation_run_job import OperationRunJob

        window = self._window
        if window._safe_mode:
            window.status_label.setText(words.LIBRARY_CUSTOM_WRITER())
            return
        job = self._custom_tag_job
        if job is None:
            job = OperationRunJob(
                self,
                window._create_ui_automation_service,
                "library.tags.custom.index",
                key="custom_tag_index",
                label="Index custom tags",
                unit="tracks",
                server_factory=window.writer_lease_controller.connect_tool_server,
            )
            self._custom_tag_job = job
            window.register_tool_job(job.job)
            job.finished.connect(self._custom_tag_index_finished)
            job.changed.connect(self._custom_tag_index_changed)
        if job.can_continue:
            job.resume()
        elif job.start():
            window.status_label.setText(words.LIBRARY_CUSTOM_INDEXING())

    @Slot()
    def _custom_tag_index_changed(self) -> None:
        if self._custom_tag_job is not None and self._custom_tag_job.error:
            self._window.status_label.setText(self._custom_tag_job.error)

    @Slot(object)
    def _custom_tag_index_finished(self, run: object) -> None:
        self._custom_details_generation += 1
        self.show_inventory_track_details()
        if isinstance(run, dict) and run.get("status") == "completed":
            result = run.get("result") or {}
            indexed = result.get("indexed", 0)
            unavailable = result.get("unavailable", 0)
            self._window.status_label.setText(
                words.LIBRARY_CUSTOM_RESULTS(n=indexed, unavailable=unavailable)
            )

    @Slot()
    def open_saved_views(self) -> None:
        """Capture the displayed filters without making a transient scope persistent."""

        from beatneat.ui.saved_view_export_job import SavedViewExportJob
        from beatneat.ui.saved_view_services import SavedViewServices
        from beatneat.ui.saved_views_dialog import SavedViewsDialog

        window = self._window
        layout: ViewLayout
        if window.library_workspace.library_view == "albums":
            controller = window.albums_controller
            state = controller.state
            layout = AlbumViewLayout(
                text=controller.view.search_box.text(),
                album_filter=state.filter,
                sort=state.sort,
                descending=state.descending,
                one_track=cast(
                    Literal["show", "hide", "singles"],
                    "singles" if controller.in_singles else state.one_track,
                ),
            )
        else:
            if (
                self._library_analytics_slice
                or window.inventory_model.inventory_filter.scope_files
                or window._assistant_library_paths
                or bool(getattr(self, "_albums_library_label", ""))
            ):
                window.status_label.setText(words.LIBRARY_SAVED_CLEAR())
                return
            sort_column, descending = window.inventory_model.sql_sort
            layout = TrackViewLayout(
                text=self.inventory_search_box.text(),
                pipeline=cast(PipelineFilter, self.inventory_pipeline_filter.currentData()),
                formats=self._inventory_formats(),
                sort_key=TRACK_SORT_KEYS[sort_column],
                descending=descending,
            )
        services = SavedViewServices(window)
        if self._saved_view_export_job is None:
            self._saved_view_export_job = SavedViewExportJob(window)
        dialog = SavedViewsDialog(
            window,
            layout,
            invoke=services.invoke,
            apply=self._apply_saved_view,
            writable=services.writable,
            session_factory=window._session_factory,
            export_job=self._saved_view_export_job,
            export_writer=services.writer if services.writable else None,
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def _apply_saved_view(self, layout: ViewLayout) -> None:
        if isinstance(layout, AlbumViewLayout):
            self._window.albums_controller.apply_saved_filter(layout)
            return
        if not isinstance(layout, TrackViewLayout):
            raise ValueError("Open Review filters in Review.")
        pipeline_index = self.inventory_pipeline_filter.findData(layout.pipeline)
        formats = set(layout.formats)
        format_index = next(
            (
                i
                for i in range(self.inventory_format_filter.count())
                if set(filter(None, str(self.inventory_format_filter.itemData(i) or "").split(",")))
                == formats
            ),
            -1,
        )
        if pipeline_index < 0 or format_index < 0:
            raise ValueError("This view's format selection is available through its preview.")
        model = self._window.inventory_model
        if layout.sort_column not in model.sql_sort_columns:
            raise ValueError("This view's sort is available through its preview.")
        with (
            QSignalBlocker(self.inventory_search_box),
            QSignalBlocker(self.inventory_pipeline_filter),
            QSignalBlocker(self.inventory_format_filter),
        ):
            self.inventory_search_box.setText(layout.text)
            self.inventory_pipeline_filter.setCurrentIndex(pipeline_index)
            self.inventory_format_filter.setCurrentIndex(format_index)
        with model.batched_reloads():
            self.apply_inventory_filters()
            self.inventory_table.sortByColumn(
                model.sql_sort_columns.index(layout.sort_column),
                Qt.SortOrder.DescendingOrder if layout.descending else Qt.SortOrder.AscendingOrder,
            )

    def _export_stopped(self, message: str, *, detail: str = "") -> None:
        for label in (self.library_export_status, self._window.status_label):
            label.setText(message)
            label.setToolTip(detail or message)

    def _choose_export_privacy(self) -> PathPrivacy | None:
        """The stored ID selects privacy. Require a unique matching caption as well."""

        choices = (
            _ExportPrivacy("filename", words.LIBRARY_EXPORT_FILENAME()),
            _ExportPrivacy("relative", words.LIBRARY_EXPORT_RELATIVE()),
            _ExportPrivacy("absolute", words.LIBRARY_EXPORT_ABSOLUTE()),
        )
        labels = [choice.caption for choice in choices]
        if len(set(labels)) != len(labels) or not all(label.strip() for label in labels):
            self._export_stopped(words.LIBRARY_EXPORT_PRIVACY_INVALID())
            return None

        dialog = QInputDialog(self._window)
        try:
            dialog.setWindowTitle(words.LIBRARY_EXPORT_PRIVACY())
            dialog.setLabelText(words.LIBRARY_EXPORT_DETAIL())
            dialog.setComboBoxItems(labels)
            dialog.setComboBoxEditable(False)
            picker = dialog.findChild(QComboBox)
            if picker is None:
                self._export_stopped(words.LIBRARY_EXPORT_PRIVACY_INVALID())
                return None
            for index, choice in enumerate(choices):
                picker.setItemData(index, choice.key)
            picker.setCurrentIndex(0)
            if dialog.exec() != QInputDialog.DialogCode.Accepted:
                return None
            index = picker.currentIndex()
            if 0 <= index < len(choices):
                selected = choices[index]
                if selected.matches(picker.currentData(), picker.currentText()):
                    return selected.key
            self._export_stopped(words.LIBRARY_EXPORT_PRIVACY_INVALID())
            return None
        finally:
            dialog.deleteLater()

    @Slot()
    def export_library(self) -> None:
        path_privacy = self._choose_export_privacy()
        if path_privacy is None:
            return
        relative_root = None
        if path_privacy == "relative":
            relative_value = QFileDialog.getExistingDirectory(
                self._window,
                words.LIBRARY_EXPORT_ROOT(),
                self._window._user_settings.default_library_location or "",
            )
            if not relative_value:
                return
            relative_root = Path(relative_value)
        # Qt returns a filter string. Map only this dialog's offered filters. The
        # extensions are part of the format contract, outside the translated titles.
        formats: tuple[tuple[LibraryExportFormat, str], ...] = (
            ("csv", words.LIBRARY_EXPORT_CSV()),
            ("json", words.LIBRARY_EXPORT_JSON()),
            ("m3u8", words.LIBRARY_EXPORT_M3U8()),
        )
        offered = {f"{title} (*.{key})": key for key, title in formats}
        destination_value, selected_filter = QFileDialog.getSaveFileName(
            self._window,
            words.LIBRARY_EXPORT_TITLE(),
            "beatneat-library.csv",
            ";;".join(offered),
        )
        if not destination_value:
            return
        destination = Path(destination_value)
        export_format = offered.get(selected_filter)
        if export_format is None:
            suffix = destination.suffix.casefold()
            export_format = next((key for key, _ in formats if suffix == f".{key}"), None)
        if export_format is None:
            self._export_stopped(words.LIBRARY_EXPORT_FORMAT_INVALID())
            return
        if not destination.suffix:
            destination = destination.with_suffix(f".{export_format}")
        try:
            result = LibraryExportService(self._window._session_factory).export(
                target=destination,
                export_format=export_format,
                path_privacy=path_privacy,
                relative_root=relative_root,
                # Review T1011h: the Plex read the list on screen counted.
                inventory_filter=self._window.inventory_model.shown_filter,
                replace_existing=destination.exists(),
            )
        except (LibraryExportError, OSError, ValueError) as exc:
            self._export_stopped(export_failed_text(exc), detail=safe_status_error(str(exc)))
            return
        self.library_export_status.setText(
            words.LIBRARY_EXPORT_SUCCESS(
                n=result.record_count, size=format_bytes(result.byte_count)
            )
        )
        paths = {
            "filename": words.LIBRARY_EXPORT_FILENAME_PATHS,
            "relative": words.LIBRARY_EXPORT_RELATIVE_PATHS,
            "absolute": words.LIBRARY_EXPORT_ABSOLUTE_PATHS,
        }
        self.library_export_status.setToolTip(
            f"{result.export_format.upper()} · {paths[result.path_privacy]()} · {result.target}"
        )
        self._window.status_label.setText(self.library_export_status.text())
        self._window.status_label.setToolTip(self.library_export_status.toolTip())
        self._window.navigation_controller.refresh_environment_card()

    @Slot()
    def import_tags(self) -> None:
        from beatneat.automation.tag_editor import MAX_TAG_BATCH
        from beatneat.ui.tag_editor_dialog import editable_tag_labels
        from beatneat.ui.tag_import_dialog import TagImportDialog
        from beatneat.ui.tool_server_service import ToolServerService, ToolService

        window = self._window
        if reason := window.track_menu_controller.server_change_blocker("files"):
            window.status_label.setText(reason)
            window.writer_lease_controller.ask_to_write(
                "import tags",
                retry=SameClick(
                    self.import_tags,
                    self._window.library_actions_controller.selected_inventory_paths,
                    "Import tags",
                ),
            )
            return
        if window.writer_lease_controller.server_click(
            "import tags",
            SameClick(
                self.import_tags,
                self._window.library_actions_controller.selected_inventory_paths,
                "Import tags",
            ),
        ):
            return
        filename, _ = QFileDialog.getOpenFileName(
            window, "Import tags from CSV", "", "CSV spreadsheet (*.csv)"
        )
        if not filename:
            return
        service: ToolService | None = None

        def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            nonlocal service
            if service is None:
                service = window.tools_wiring._tool_workflow_service()
            if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
                raise ValueError("The writer changed. Open a fresh tag import preview.")
            return service.invoke(operation, arguments)

        dialog = TagImportDialog(
            Path(filename),
            invoke=invoke,
            field_labels=editable_tag_labels(window._user_settings.tag_editor_custom_fields),
            max_rows=MAX_TAG_BATCH,
            write_blocker=window.reviewer_decisions_controller.cover_only_write_blocker,
            parent=window,
        )
        dialog.changed.connect(self._after_tag_write)
        dialog.exec()
        if service is not None and not isinstance(service, ToolServerService):
            service.operation_runs.stop()
        dialog.deleteLater()

    @Slot()
    def _table_rows_reloaded(self) -> None:
        if self._window._defer_startup_work and self.inventory_table.isVisible():
            self.inventory_table.fit_new_rows()
            # The populated viewport paints before the rail and the paging text relayout.
            self._table_chrome_timer.start()
        else:
            self._refresh_table_chrome()

    @Slot()
    def _refresh_table_chrome(self) -> None:
        self.refresh_inventory_filter_count()
        self.refresh_summary_for_table()

    def refresh_summary_for_table(self) -> None:
        """The track table was read again (a filter, or a reload a change already announced)."""

        self._table_summary = True
        try:
            self.refresh_summary()
        finally:
            self._table_summary = False

    def refresh_summary(self) -> None:
        if not getattr(self._window, "_window_constructed", True):
            # 0.7.74: once, when the window is built (three times during the build before:
            # ~1.4 s each on production for the pipeline counts).
            self._window._summary_due_after_construction = True
            return
        # The window's data changed (a scan, a write, a removal): the Albums view reads its
        # albums again when it shows (a filter of the track table alone changes no album).
        if hasattr(self._window, "albums_controller") and not getattr(
            self, "_table_summary", False
        ):
            self._window.albums_controller.mark_stale()
            # 0.8.15: the cover facts a write left stale are read again.
            self._window._cover_facts_after_write()
        scope_roots = tuple(self._window.scan_controller.roots_from_model())
        scope_files = tuple(self._window.scan_controller._selected_scope_files)
        scope_filter = InventoryFilter(
            scope_roots=scope_roots,
            scope_files=scope_files,
            scope_required=bool(scope_roots or scope_files),
            include_unavailable=False,
        )
        if self._window._defer_startup_work:
            # 0.8.33 (part RA): the desktop application reads the counts off the GUI thread
            # (a grouped read of every inventory row, about 1.4 s on production, per Review visit).
            self._read_summary_in_background(scope_roots, scope_files, scope_filter)
            return
        with self._window._session_factory() as session:
            # 0.8.10: the summary, "ready to identify" and the header's "N identified"
            # in one scan of the inventory (four scans took 3.6 s on a production-size library).
            pipeline_counts = InventoryRepository(session).pipeline_counts(
                inventory_filter=scope_filter, remember=True
            )
            root_count = len(RootRepository(session).list_roots())
            matroska_names = noted_names(session, scope_filter, self._window._user_settings)
        self._show_summary(
            SummaryRead(scope_roots, scope_files, pipeline_counts, root_count, matroska_names)
        )

    def _read_summary_in_background(
        self,
        scope_roots: tuple[ScanRoot, ...],
        scope_files: tuple[Path, ...],
        scope_filter: InventoryFilter,
    ) -> None:
        """Read the summary's counts on a worker; a refresh asked meanwhile reads once more."""

        runner = self._summary_runner
        if runner is None:
            runner = TaskRunner(self._window)
            runner.succeeded.connect(self._on_summary_read)
            runner.failed.connect(self._on_summary_read_failed)
            self._summary_runner = runner
        if runner.busy:
            self._summary_waiting = True
            return
        self._summary_waiting = False
        factory = self._window._session_factory
        settings = self._window._user_settings

        def work(_progress: object) -> SummaryRead:
            with factory() as session:
                counts = InventoryRepository(session).pipeline_counts(
                    inventory_filter=scope_filter, remember=True
                )
                root_count = len(RootRepository(session).list_roots())
                matroska_names = noted_names(session, scope_filter, settings)
            return SummaryRead(scope_roots, scope_files, counts, root_count, matroska_names)

        runner.start("library_summary", work)

    @Slot(str, object)
    def _on_summary_read(self, _phase: str, result: object) -> None:
        waiting = self._summary_waiting
        if isinstance(result, SummaryRead):
            if result.scope_roots == tuple(
                self._window.scan_controller.roots_from_model()
            ) and result.scope_files == tuple(self._window.scan_controller._selected_scope_files):
                self._show_summary(result)
            else:
                waiting = True  # the scope changed while it was read: read it for the new one
        if waiting:
            self.refresh_summary()

    @Slot(str, str)
    def _on_summary_read_failed(self, _phase: str, _message: str) -> None:
        # The counts shown stay; the next change reads them again.
        if self._summary_waiting:
            self.refresh_summary()

    def show_matroska_names_note(self, count: int) -> None:
        """The Library's note (0.8.62): ``count`` .webm and .mkv files a media server set up here
        skips, shown while ``matroska_rename_to_mka`` is off; hidden otherwise."""

        note = getattr(self, "matroska_names_note", None)
        if note is None:
            return
        settings = self._window._user_settings
        servers = configured_skipping_servers(settings)
        shown = bool(count) and bool(servers) and not settings.matroska_rename_to_mka
        note.setText(library_note(servers, count) if shown else "")
        note.setVisible(shown)

    def _show_summary(self, read: SummaryRead) -> None:
        """Show the summary's counts (read for ``read``'s scope) with the loaded Review rows'."""

        scope_roots, scope_files = read.scope_roots, read.scope_files
        pipeline_counts = read.counts
        pipeline_summary = pipeline_counts.summary
        total = pipeline_summary.total
        not_fingerprinted = pipeline_counts.not_fingerprinted
        ready_to_identify = pipeline_counts.ready_to_identify
        identified = pipeline_counts.identified
        # Inventory may retain historical ``required`` flags whose current candidate is no
        # longer eligible for Review, or whose live comparison is already a no-op. The stage
        # counter must describe the actionable queue the user can actually work, not those
        # lower-level pipeline flags. 0.8.33: counted from the loaded rows' index.
        awaiting_review = self._window.review_queue_controller.awaiting_review_count(
            scope_roots, scope_files
        )
        self.library_pipeline_counts.buttons["scanned"].setToolTip(
            words.LIBRARY_CURRENT_FILES(n=total, formats=SUPPORTED_MEDIA_LABEL)
        )
        files = self._window.scan_controller._selected_scope_files
        self.scope_card.setText(
            words.LIBRARY_SCOPE_COUNT(
                folders=words.LIBRARY_FOLDERS_COUNT(n=read.root_count), n=len(files)
            )
        )
        self.show_matroska_names_note(read.matroska_names)
        self.approve_all_proposals_button.setEnabled(
            awaiting_review > 0 and not self._window._has_active_job(ignore_cover_discovery=True)
        )
        self.approve_all_proposals_button.setText(
            words.LIBRARY_APPROVE_COUNT(n=awaiting_review)
            if awaiting_review
            else words.LIBRARY_APPROVE()
        )
        counts = PipelineCounts(
            indexed=total,
            not_fingerprinted=not_fingerprinted,
            ready_to_identify=ready_to_identify,
            awaiting_review=self._window.review_queue_controller.to_decide_count(),
            approved=pipeline_summary.approved,
            scope_items=read.root_count + len(self._window.scan_controller._selected_scope_files),
            applied=pipeline_summary.applied,
            fingerprint_ready=pipeline_summary.fingerprint_ready,
            fingerprint_attention=pipeline_summary.fingerprint_attention,
            review_total=pipeline_summary.review,
            attention=pipeline_summary.attention,
            preparing=pipeline_summary.preparing,
            no_changes=pipeline_summary.no_changes,
            outcome_total=pipeline_summary.total,
            identified=identified,
        )
        self._window.library_workspace.update_pipeline_counts(counts)
        # 0.8.58: Review's Identify more… names the tracks ready for provider lookup.
        self._window.review_workspace.set_identify_count(counts.ready_to_identify)
        # 0.8.4 (part B): Home and the rail's Review count share these counts.
        self._window.home_workspace.set_lookup_ready(self._window._provider_settings_ready())
        self._window.home_workspace.set_pipeline_counts(
            replace(counts, approved=self._window.review_queue_controller.apply_count)
        )
        # The navigation badge matches Home. Apply has its own count.
        self._window.review_queue_controller.show_review_rail_count_for_scope(
            scope_roots, scope_files
        )
