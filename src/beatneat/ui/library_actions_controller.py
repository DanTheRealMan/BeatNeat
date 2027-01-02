"""Which of Library's and the scope's actions are enabled, and what the selection is.

``LibraryActionsController`` keeps Library's buttons in step with the selection, Safe Mode, the
writer lease, the Plex setup and every running job (``update_library_actions``,
``update_filename_rename_action``, ``update_scope_actions``, the integrity status line), and
answers what is selected (``selected_inventory_paths``, ``selected_review_paths``,
``processing_filter``, the rename selection). It runs the header checkboxes of the scope and
track tables, including Select all across the Library's pages. It changes no file.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QModelIndex, Qt, Slot
from PySide6.QtWidgets import QApplication

from beatneat.db.repositories import InventoryRecord
from beatneat.domain.library import InventoryFilter
from beatneat.domain.pipeline import FingerprintState, ReviewState
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker, waits_for
from beatneat.ui.filename_rename_controller import rename_job_conflict
from beatneat.ui.inventory_table_model import audio_integrity_tooltip
from beatneat.ui.library_labels import pipeline_label
from beatneat.ui.library_selection import FilterSelection, read_filter_selection
from beatneat.ui.library_selection_details import Selection
from beatneat.ui.review_items import KEEP_CURRENT_PATH_MODE, REVIEW_REFRESH_HOLD_TEXT
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_widgets import (
    first_selected_row,
    selected_row_count,
    selected_rows,
    selection_rows,
)
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


def _selection_number(count: int) -> str:
    """Accessible counts originally use ungrouped digits on the English desktop."""
    return display_number(count) if viewing_draft() else str(count)


# Shown when Select all stops before every row was read (Clear, a click, the header, Escape).
SELECT_ALL_STOPPED_TEXT = words.LIBRARY_ALL_STOPPED.text


@dataclass(frozen=True, slots=True)
class _ToolSelection:
    """The choice before a tool write. Only matching pairs may remain checked."""

    ids: tuple[int, ...]
    paths: tuple[str | Path, ...]
    excluded: set[int]

    def exclusions_after(self, selection: FilterSelection, total: int) -> set[int]:
        paths = dict(zip(self.ids, self.paths, strict=True))
        if (
            len(paths) != len(self.ids)
            or selection.count != total
            or len(set(selection.ids)) != total
        ):
            raise ValueError("Incomplete Library selection")
        return {
            key
            for key, path in zip(selection.ids, selection.paths, strict=True)
            if key in self.excluded or paths.get(key) != path
        }


@dataclass(slots=True)
class _SelectionSummary:
    """What the Library's actions ask about the selection, worked out once per change."""

    count: int
    waiting_in_review: int
    # Every selected track is fingerprinted (False with nothing selected).
    fingerprinted: bool
    # The one selected record (the integrity line and single-track actions), else None.
    single: InventoryRecord | None
    absolute_paths: Callable[[], frozenset[Path]]
    _paths: frozenset[Path] | None = field(default=None)
    indexed_overlap: Callable[[frozenset[Path]], bool] | None = None

    def overlaps(self, active: frozenset[Path]) -> bool:
        if not active:
            return False
        if self.indexed_overlap is not None:
            return self.indexed_overlap(active)
        return not self.paths().isdisjoint(active)

    def paths(self) -> frozenset[Path]:
        if self._paths is None:
            self._paths = self.absolute_paths()
        return self._paths


@dataclass(frozen=True, slots=True)
class FilteredPaths:
    """A menu's immutable view of Select all. Only the exclusions need copying."""

    selection: FilterSelection
    excluded: frozenset[int]

    @property
    def count(self) -> int:
        return len(self.selection.ids) - len(self.excluded)

    def paths(self) -> tuple[Path, ...]:
        return tuple(
            Path(path)
            for record_id, path in zip(self.selection.ids, self.selection.paths, strict=True)
            if record_id not in self.excluded
        )


class LibraryActionsController(WindowController):
    """Enables Library's and the scope's actions and answers what is selected.

    0.8.34 (part SA): Select all over a paged table is a selection of the filter (a
    ``FilterSelection`` read on a worker), not every row paged in on the GUI thread; Clear, a
    click, Escape or the header stop it while it is read, and the selection the user left
    stays. The selection's size and what the actions need are counted from its ranges, once per
    change, so no handler walks every selected row.
    """

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # Every row of the filter is selected: the rows read for it, and the rows deselected
        # since with a checkbox or Ctrl by their record id.
        self._select_all: FilterSelection | None = None
        self._all_loaded = False
        self._select_all_excluded: set[int] = set()
        self._restore_all: _ToolSelection | None = None
        self._select_all_waiting: set[int] = set()
        self._select_all_not_ready: set[int] = set()
        self._select_all_runner: TaskRunner | None = None
        # Each Select all request (and each stop) is a new generation; an older read is dropped.
        self._select_all_request = 0
        self._select_all_restart = False
        self._select_all_queued = 0
        # >0 while this controller changes the table's selection itself.
        self._selecting = 0
        self._summary: _SelectionSummary | None = None

    def processing_filter(self) -> InventoryFilter:
        """Freeze the clicked scope before the worker reads any inventory rows."""
        scope_roots = tuple(self._window.scan_controller.roots_from_model())
        scope_files = tuple(self._window.scan_controller._selected_scope_files)
        return InventoryFilter(
            scope_roots=scope_roots,
            scope_files=scope_files,
            scope_required=bool(scope_roots or scope_files),
            include_unavailable=False,
        )

    def details_selection(self) -> Selection:
        """Snapshot the table order. A filtered selection already owns its ordered IDs."""
        selection = self._select_all
        if selection is not None:
            return Selection(
                selection.ids, selection.inventory_filter, frozenset(self._select_all_excluded)
            )
        return Selection(tuple(row.id for row in self.selected_inventory_records()))

    def large_selection(self) -> FilteredPaths | None:
        selection = self._select_all
        if selection is None or len(selection.ids) - len(self._select_all_excluded) <= 500:
            return None
        return FilteredPaths(selection, frozenset(self._select_all_excluded))

    def selected_inventory_paths(self) -> tuple[Path, ...]:
        """Return the exact currently selected Inventory path snapshot in visible row order.

        0.8.34: with every row of the filter selected (Select all over a paged table) these are
        all of the filter's rows in the table's order, less the ones deselected since."""

        selection = self._select_all
        if selection is not None:
            return FilteredPaths(selection, frozenset(self._select_all_excluded)).paths()
        model = self._window.inventory_model
        return tuple(model.record_at(row).path for row in self._selected_table_rows())

    def selected_inventory_records(self, limit: int | None = None) -> tuple[InventoryRecord, ...]:
        """The selected rows' records shown in the table, in row order (at most ``limit``).

        With every row of the filter selected only the loaded rows have records: callers
        bounded to fewer rows than a page check ``inventory_selection_count`` first."""

        rows = self._selected_table_rows()
        if limit is not None:
            rows = rows[:limit]
        model = self._window.inventory_model
        excluded = self._select_all_excluded if self._select_all is not None else set()
        records = (model.record_at(row) for row in rows)
        return tuple(record for record in records if record.id not in excluded)

    def selected_tag_editor_tracks(self) -> tuple[tuple[int, Path], ...]:
        return self.tag_editor_track_source()()

    def tag_editor_track_source(
        self, *, limit: int | None = None
    ) -> Callable[[], tuple[tuple[int, Path], ...]]:
        """The selected tracks as a snapshot read later, off the GUI thread (0.8.58).

        With Select all over 300,000 rows, pairing every id with its path takes longer than the
        GUI's 50 ms budget, so only the immutable snapshot (and the rows deselected since) is
        taken here; the tag editor's worker builds the list."""

        selection = self._select_all
        if selection is not None:
            ids, paths = selection.ids, selection.paths
            excluded = frozenset(self._select_all_excluded)

            def every_filtered_row() -> tuple[tuple[int, Path], ...]:
                rows = (
                    (record_id, Path(path))
                    for record_id, path in zip(ids, paths, strict=True)
                    if record_id not in excluded
                )
                return tuple(islice(rows, limit))

            return every_filtered_row
        rows = tuple(
            (record.id, record.path) for record in self.selected_inventory_records(limit=limit)
        )
        return lambda: rows

    def first_selected_inventory_record(self) -> InventoryRecord | None:
        """The first selected row's record (the tools open at its folder or artist)."""

        row = first_selected_row(self._window.library_page.inventory_table.selectionModel())
        return None if row is None else self._window.inventory_model.record_at(row)

    def inventory_selection_count(self) -> int:
        """How many Library tracks are selected (every row of the filter with Select all)."""

        return self._selection_summary().count

    def inventory_selection_fingerprinted(self) -> bool:
        """Every selected Library track is fingerprinted (False with none selected)."""

        return self._selection_summary().fingerprinted

    @property
    def every_filtered_row_selected(self) -> FilterSelection | None:
        """The filter's rows while Select all holds every one of them, else None."""

        return self._select_all

    def _selected_table_rows(self) -> list[int]:
        model = self._window.inventory_model
        rows = selected_rows(self._window.library_page.inventory_table.selectionModel())
        count = model.rowCount()
        return [row for row in rows if row < count]

    def _selection_summary(self) -> _SelectionSummary:
        summary = self._summary
        if summary is None:
            summary = self._summarize_selection()
            self._summary = summary
        return summary

    def _summarize_selection(self) -> _SelectionSummary:
        selection = self._select_all
        if selection is not None:
            excluded = self._select_all_excluded
            count = selection.count - len(excluded)
            not_ready = len(self._select_all_not_ready - excluded)

            def filter_paths() -> frozenset[Path]:
                return frozenset(path.absolute() for path in self.selected_inventory_paths())

            return _SelectionSummary(
                count=count,
                waiting_in_review=len(self._select_all_waiting - excluded),
                fingerprinted=count > 0 and not_ready == 0,
                single=None,
                absolute_paths=filter_paths,
                indexed_overlap=(
                    (lambda active: selection.overlaps(active, excluded))
                    if selection.by_hash is not None
                    else None
                ),
            )
        records = self.selected_inventory_records()
        return _SelectionSummary(
            count=len(records),
            waiting_in_review=sum(
                record.review_state in {ReviewState.REQUIRED, ReviewState.APPROVED}
                for record in records
            ),
            fingerprinted=bool(records)
            and all(record.fingerprint_state is FingerprintState.READY for record in records),
            single=records[0] if len(records) == 1 else None,
            absolute_paths=lambda: frozenset(record.path.absolute() for record in records),
        )

    def selection_changed_elsewhere(self) -> None:
        """The table's rows changed under the selection (a refreshed record): count again."""

        self._summary = None

    def selected_review_paths(self) -> tuple[Path, ...]:
        """Return selected Apply proposal paths without depending on visible sort order."""

        selected = sorted(
            self._window.review_page.review_table.selectionModel().selectedRows(),
            key=lambda index: index.row(),
        )
        paths: list[Path] = []
        for index in selected:
            try:
                paths.append(
                    Path(self._window.review_queue_controller.review_item_at_row(index.row()).path)
                )
            except IndexError:
                continue
        return tuple(paths)

    def filename_rename_selection(self) -> tuple[tuple[Path, ...], str]:
        """Prefer the visible Apply selection; retain Library as an explicit fallback."""

        review_paths = self.selected_review_paths()
        if review_paths:
            return review_paths, "Apply"
        return self.selected_inventory_paths(), "Library"

    @Slot()
    def update_library_actions(self) -> None:
        page = self._window.library_page
        summary = self._selection_summary()
        selection_count = summary.count
        limit = self._window._user_settings.tag_editor_batch_size
        set_action_blocker(
            self._window.library_workspace.tag_editor_button,
            words.LIBRARY_EDITOR_LIMIT(n=limit)
            if limit is not None and selection_count > limit
            else "",
            enabled=selection_count > 0,
        )
        # 0.9.8: Paste a track list needs one song; Copy album details needs two.
        self._window.library_workspace.track_list_button.setEnabled(selection_count > 0)
        self._window.library_workspace.album_details_button.setEnabled(selection_count > 1)
        selected = selection_count > 0
        busy = self._window._has_active_job()
        busy_reason = (
            waits_for(self._window._blocking_job_key() or "active job") if busy and selected else ""
        )
        # 0.8.10: the selection bar says how many tracks it acts on.
        self._window.library_workspace.set_selection_count(selection_count)
        if self._window._inventory_select_all_pending:
            # 0.8.34: Clear stops a Select all that is still being read.
            self._window.library_workspace.clear_selection_button.setEnabled(True)
        in_review = summary.waiting_in_review
        page.show_in_review_button.setEnabled(in_review > 0)
        shortcuts = self._window.library_workspace.selection_actions
        if in_review:
            shortcuts.keep_visible(page.identify_button, page.show_in_review_button)
        elif selected:
            shortcuts.keep_visible(page.identify_button)
        else:
            shortcuts.keep_visible()
        page.show_in_review_button.setToolTip(
            words.LIBRARY_SHOW_REVIEW_TIP()
            if in_review
            else words.LIBRARY_SELECT_READY()
            if selected
            else words.LIBRARY_SELECT_FIRST()
        )
        parallel_blocker = self._window._has_active_job(
            ignore_library_processing=True,
            ignore_full_auto=True,
        )
        # 0.8.34: the selection's paths are made only when a background batch owns tracks.
        owned_batch = self._window.library_processing_controller.owned_background_batch_paths()
        owned_processing = (
            self._window.library_processing_controller.owned_library_processing_paths()
        )
        process_overlap = summary.overlaps(owned_batch)
        full_auto_overlap = summary.overlaps(owned_processing)
        process_lane_available = self._window._library_processing_thread is None or (
            selected and len(self._window._pending_library_processing_batches) < 8
        )
        process_ready = (
            (selected or self._window.scope_model.rowCount() > 0)
            and process_lane_available
            and not parallel_blocker
            and not process_overlap
            and (selected or self._window.full_auto_controller.job.thread is None)
        )
        page.scan_button.setEnabled(not busy)
        page.play_track_button.setEnabled(selection_count == 1)
        page.cover_only_button.setEnabled(selection_count > 0)
        page.process_library_button.setEnabled(process_ready)
        if selected:
            count = selection_count
            page.process_library_button.setText(
                words.LIBRARY_QUEUE_COUNT(n=count)
                if self._window._library_processing_thread is not None
                else words.LIBRARY_PROCESS_COUNT(n=count)
            )
            page.process_library_button.setAccessibleName(
                words.LIBRARY_PROCESS_SELECTION(n=count, count=_selection_number(count))
            )
            page.process_library_button.setToolTip(
                words.LIBRARY_QUEUE_PROCESS_TIP()
                if self._window._library_processing_thread is not None
                else words.LIBRARY_SELECTION_TIP()
            )
        else:
            count = self._window.inventory_model.total_rows
            page.process_library_button.setText(words.LIBRARY_PROCESS_COUNT(n=count))
            page.process_library_button.setAccessibleName(
                words.LIBRARY_PROCESS_LIBRARY(n=count, count=_selection_number(count))
            )
            page.process_library_button.setToolTip(words.LIBRARY_RESCAN_PROCESS_TIP())
        full_auto_enabled = self._window._user_settings.full_auto_processing_enabled
        full_auto_ready = (
            selected
            and self._window.full_auto_controller.job.thread is None
            and not parallel_blocker
            and not full_auto_overlap
        )
        page.full_auto_process_button.setText(words.LIBRARY_AUTO_COUNT(n=selection_count))
        page.full_auto_process_button.setEnabled(full_auto_ready)
        setup_blocker = self._window.full_auto_controller.full_auto_setup_blocker()
        page.full_auto_decision_panel.refresh_setup(setup_blocker)
        page.full_auto_process_button.setProperty("writeAction", setup_blocker is None)
        page.full_auto_process_button.setProperty("setupAction", setup_blocker is not None)
        full_auto_style = page.full_auto_process_button.style()
        full_auto_style.unpolish(page.full_auto_process_button)
        full_auto_style.polish(page.full_auto_process_button)
        if not full_auto_enabled:
            page.full_auto_process_button.setToolTip(words.LIBRARY_AUTO_OFF())
        elif not selected:
            page.full_auto_process_button.setToolTip(words.LIBRARY_AUTO_SELECT())
        elif not self._window._user_settings.online_lookup_enabled:
            page.full_auto_process_button.setToolTip(words.LIBRARY_AUTO_ONLINE())
        elif not self._window._user_settings.embed_artwork:
            page.full_auto_process_button.setToolTip(words.LIBRARY_AUTO_COVER())
        elif not self._window._user_settings.backup_directory:
            page.full_auto_process_button.setToolTip(words.LIBRARY_AUTO_BACKUP())
        elif self._window._safe_mode:
            page.full_auto_process_button.setToolTip(words.LIBRARY_AUTO_SAFE())
        elif self._window.full_auto_controller.job.thread is not None:
            page.full_auto_process_button.setToolTip(words.LIBRARY_AUTO_BUSY())
        elif parallel_blocker:
            page.full_auto_process_button.setToolTip(words.LIBRARY_WAIT())
        elif full_auto_overlap:
            page.full_auto_process_button.setToolTip(words.LIBRARY_OVERLAP())
        else:
            page.full_auto_process_button.setToolTip(words.LIBRARY_AUTO_ENABLED())
        plex_setup_blocker = self._window.plex_sync_controller.plex_setup_blocker()
        plex_busy = self._window._plex_sync_thread is not None
        plex_ready = (
            selected
            and not plex_busy
            and not self._window._safe_mode
            and plex_setup_blocker is None
        )
        plex_folder_ready = (
            bool(self._window.scan_controller.roots_from_model())
            and not plex_busy
            and not self._window._safe_mode
            and plex_setup_blocker is None
        )
        page.sync_plex_button.setText(
            words.LIBRARY_SYNCING() if plex_busy else words.LIBRARY_SYNC_COUNT(n=selection_count)
        )
        page.sync_plex_folder_button.setText(
            words.LIBRARY_SYNCING() if plex_busy else words.LIBRARY_SYNC_FOLDER()
        )
        page.sync_plex_button.setEnabled(plex_ready)
        page.sync_plex_folder_button.setEnabled(plex_folder_ready)
        page.plex_setup_button.setVisible(plex_setup_blocker is not None)
        page.plex_setup_button.setToolTip(
            words.LIBRARY_SETUP_PLEX(reason=plex_setup_blocker)
            if plex_setup_blocker is not None
            else words.LIBRARY_PLEX_READY()
        )
        if plex_setup_blocker is not None:
            page.sync_plex_button.setToolTip(plex_setup_blocker)
            page.sync_plex_folder_button.setToolTip(plex_setup_blocker)
        elif not selected:
            page.sync_plex_button.setToolTip(words.LIBRARY_PLEX_SELECT())
        elif plex_busy:
            page.sync_plex_button.setToolTip(words.LIBRARY_PLEX_BUSY())
        else:
            page.sync_plex_button.setToolTip(words.LIBRARY_PLEX_SELECTION())
        if plex_setup_blocker is None and not plex_busy:
            page.sync_plex_folder_button.setToolTip(words.LIBRARY_PLEX_SCOPE())
        set_action_blocker(page.fingerprint_button, busy_reason, enabled=selected)
        page.delete_library_files_button.setEnabled(
            selected
            and not self._window._safe_mode
            and self._window._library_delete_thread is None
            and not (
                summary.overlaps(self._window._active_background_processing_paths())
                if summary.indexed_overlap is not None
                else self._window._background_processing_conflicts(tuple(summary.paths()))
            )
        )
        # 0.8.10: plain words with the count; the confirmation follows ("…").
        page.delete_library_files_button.setText(
            words.LIBRARY_REMOVE_COUNT(n=selection_count)
            if selected
            else words.LIBRARY_REMOVE_LIBRARY()
        )
        set_action_blocker(page.research_selected_button, busy_reason, enabled=selected)
        set_action_blocker(page.audio_integrity_button, busy_reason, enabled=selected)
        tools = self._window.audio_tools_controller
        frames_wait = busy_reason or (
            waits_for("frame_repair") if tools.frame_repair_job.thread is not None else ""
        )
        set_action_blocker(page.repair_frames_button, frames_wait, enabled=selected)
        # 0.8.x (part D): the lossless repairs, one confirmed batch at a time.
        repair_wait = busy_reason or (
            waits_for("lossless_repair") if tools.lossless_repair_job.thread is not None else ""
        )
        for button in (
            page.repair_duration_header_button,
            page.repair_flac_button,
            # 0.8.64: opens Tools' Repair MP4 containers page for the selection.
            page.repair_mp4_container_button,
            page.replace_from_backup_button,
        ):
            set_action_blocker(button, repair_wait, enabled=selected)
        # 0.8.36 (U-21): Rename's own check (the selected proposal's cover search does not hold
        # it); this method's ``busy`` counts the search, and disabled Rename while it ran, so a
        # click as a row was selected did nothing.
        self.update_filename_rename_action()
        provider_ready = self._window._provider_settings_ready()
        fingerprints_ready = summary.fingerprinted
        deep_ready = self._window._deep_research_settings_ready()
        page.deep_research_selected_button.setEnabled(
            selected and not busy and fingerprints_ready and deep_ready
        )
        if not selected:
            page.deep_research_selected_button.setToolTip(words.LIBRARY_DEEP_SELECT())
        elif not fingerprints_ready:
            page.deep_research_selected_button.setToolTip(words.LIBRARY_DEEP_PRINT())
        elif not deep_ready:
            page.deep_research_selected_button.setToolTip(words.LIBRARY_DEEP_ONLINE())
        else:
            page.deep_research_selected_button.setToolTip(words.LIBRARY_DEEP_READY())
        page.identify_button.setEnabled(
            selected and not busy and fingerprints_ready and provider_ready
        )
        if not selected:
            page.identify_button.setToolTip(words.LIBRARY_SELECT_PRINTED())
        elif busy_reason:
            page.identify_button.setToolTip(busy_reason)
        elif not fingerprints_ready:
            page.identify_button.setToolTip(words.LIBRARY_PRINT_FIRST())
        elif not provider_ready:
            page.identify_button.setToolTip(words.LIBRARY_SETUP_PROVIDERS())
        else:
            page.identify_button.setToolTip(words.LIBRARY_IDENTIFY_READY())

    def update_filename_rename_action(self, *, busy: bool | None = None) -> None:
        """Keep the Apply-stage filename action aligned with its exact visible scope."""

        if not hasattr(self._window.review_page, "rename_selected_files_button"):
            return
        # 0.8.34: counted, not listed (each Review click built a path per selected Library row:
        # 6-22 s with every Library row selected).
        count = self._window.review_selection_controller.selected_count()
        source = "Apply"
        if not count:
            count, source = self.inventory_selection_count(), "Library"
        ready, tooltip = self.rename_readiness(count, source, busy=busy)
        button = self._window.review_page.rename_selected_files_button
        button.setEnabled(ready)
        button.setText(words.LIBRARY_RENAME())
        button.setAccessibleName(
            words.LIBRARY_RENAME_COUNT(
                n=count,
                count=_selection_number(count),
                source=words.APPLY() if source == "Apply" else words.NAV_LIBRARY(),
            )
            if count
            else words.LIBRARY_RENAME_ANY()
        )
        button.setToolTip(tooltip)

    def rename_readiness(
        self, count: int, source: str, *, busy: bool | None = None
    ) -> tuple[bool, str]:
        """Whether Rename may start for ``count`` files of ``source`` ("Apply" or "Library"),
        and the words that say so or why not (Review's Rename and Library's menu share them)."""

        # 0.8.36 (U-21): the selected proposal's cover search does not hold a rename.
        busy = rename_job_conflict(self._window) if busy is None else busy
        # 0.7.80: Apply rows older than the last change wait for Review's refresh.
        held = source == "Apply" and self._window.review_queue_controller._review_rows_predate_write
        ready = bool(
            count > 0
            and not busy
            and not held
            and not self._window._safe_mode
            and self._window._user_settings.path_update_mode != KEEP_CURRENT_PATH_MODE
            and self._window._user_settings.backup_directory
        )
        if not count:
            return ready, (words.LIBRARY_RENAME_CHOOSE())
        if self._window._safe_mode:
            return ready, words.LIBRARY_RENAME_SAFE()
        if busy:
            return ready, waits_for(self._window._blocking_job_key() or "the active job")
        if held:
            return ready, REVIEW_REFRESH_HOLD_TEXT
        if self._window._user_settings.path_update_mode == KEEP_CURRENT_PATH_MODE:
            return ready, (words.LIBRARY_RENAME_FORMAT())
        if not self._window._user_settings.backup_directory:
            return ready, (words.LIBRARY_RENAME_BACKUP())
        precedence = (
            words.LIBRARY_RENAME_APPLY() if source == "Apply" else words.LIBRARY_RENAME_SCOPE()
        )
        return ready, (words.LIBRARY_RENAME_PREVIEW(precedence=precedence))

    @Slot()
    def update_audio_integrity_selection_status(self) -> None:
        """Explain the selected file's persisted integrity state next to the audit action."""

        page = self._window.library_page
        if self._window.audio_tools_controller.integrity_job.thread is not None:
            return
        selection = self._selection_summary()
        if not selection.count:
            page.audio_integrity_status.setText(words.LIBRARY_INTEGRITY_SELECT())
            page.audio_integrity_status.setToolTip(words.LIBRARY_INTEGRITY_NOTE_TIP())
            return
        if selection.count > 1 or selection.single is None:
            page.audio_integrity_status.setText(
                words.LIBRARY_AUDIT_COUNT(
                    n=selection.count, count=_selection_number(selection.count)
                )
            )
            page.audio_integrity_status.setToolTip(words.LIBRARY_INTEGRITY_RESULT())
            return
        record = selection.single
        state = pipeline_label(record.audio_integrity_state)
        summary = record.audio_integrity_summary or words.LIBRARY_NO_AUDIT()
        action = (
            words.LIBRARY_RUN_AUDIT()
            if record.audio_integrity_summary is None
            else words.LIBRARY_REPEAT_AUDIT()
        )
        if record.integrity_class == "outdated":
            # 0.8.63: a verdict from an older audit version is not today's (domain/audit_currency).
            state = words.LIBRARY_INTEGRITY_OUTDATED()
            summary = words.LIBRARY_AUDIT_OLD(summary=summary)
            action = words.LIBRARY_LATEST_AUDIT()
        page.audio_integrity_status.setText(f"{state} · {summary} · {action}")
        page.audio_integrity_status.setToolTip(audio_integrity_tooltip(record))

    @Slot(bool)
    def toggle_all_scope_rows(self, checked: bool) -> None:
        """Select or clear every current Scan Scope row."""

        if checked:
            self._window.library_page.scope_view.selectAll()
        else:
            self._window.library_page.scope_view.clearSelection()
        self.sync_scope_header_checkbox()

    @Slot()
    def sync_scope_header_checkbox(self) -> None:
        total_rows = self._window.scope_model.rowCount()
        selected_rows = len(self._window.library_page.scope_view.selectionModel().selectedRows())
        state = (
            Qt.CheckState.Unchecked
            if selected_rows == 0 or total_rows == 0
            else Qt.CheckState.Checked
            if selected_rows == total_rows
            else Qt.CheckState.PartiallyChecked
        )
        self._window.library_page.scope_header.set_check_state(state)

    @Slot()
    def update_scope_actions(self) -> None:
        """Keep multi-row Scan Scope actions truthful and safely bounded."""

        page = self._window.library_page
        selected_count = len(page.scope_view.selectionModel().selectedRows())
        busy = self._window._has_active_job()
        has_inventory = self._window.inventory_model.total_rows > 0
        page.remove_button.setEnabled(selected_count > 0 and not busy)
        # 0.8.10: "Scan now"; with folders checked in the folder list, it scans those.
        if selected_count:
            page.scan_button.setText(words.LIBRARY_SCAN_FOLDERS(n=selected_count))
            page.scan_button.setAccessibleName(
                words.LIBRARY_SCAN_ITEMS(n=selected_count, count=_selection_number(selected_count))
            )
            page.scan_button.setToolTip(words.LIBRARY_SCAN_SOME_TIP())
        else:
            page.scan_button.setText(words.LIBRARY_SCAN())
            page.scan_button.setAccessibleName(
                words.LIBRARY_SCAN_ALL() if has_inventory else words.LIBRARY_SCAN_LIBRARY()
            )
            page.scan_button.setToolTip(words.LIBRARY_SCAN_ALL_TIP())
        page.scan_button.setEnabled(not busy)

    @Slot(bool)
    def toggle_all_inventory_rows(self, checked: bool) -> None:
        """Select or clear every filtered inventory row via the header checkbox.

        0.8.34 (part SA): when every row is loaded the table selects them at once. Otherwise
        the filter's rows are read on a worker (``read_filter_selection``) and, unless the
        selection changed meanwhile, every row of the filter becomes the selection; the table
        shows its loaded rows selected, and rows loaded later join it."""

        if checked:
            self._restore_all = None
            self._leave_select_all()
            self._select_all_request += 1
            self._set_select_all_pending(True)
            total = self._window.inventory_model.total_rows
            self._window.status_label.setText(words.LIBRARY_PREPARING(n=total))
            self._window.library_page.inventory_header.set_check_state(
                Qt.CheckState.PartiallyChecked
            )
            self.update_library_actions()
            self._queue_select_all(self._select_all_request)
        else:
            self.stop_select_all(clear=True)
        self.sync_inventory_header_checkbox()

    def _set_select_all_pending(self, pending: bool) -> None:
        self._window._inventory_select_all_pending = pending
        # While it is read, a reload does not select the first row (that would stop it).
        self._window.library_page.inventory_table.suspend_initial_row_selection(pending)

    def prepare_tool_reload(self) -> None:
        """Keep the whole choice across a tool write, including any still being restored."""
        table = self._window.library_page.inventory_table
        if self._select_all is not None:
            # _leave_select_all replaces the set. The worker owns the old one from here.
            self._restore_all = _ToolSelection(
                self._select_all.ids, self._select_all.paths, self._select_all_excluded
            )
        elif self._all_loaded:
            # Select all uses the table directly if the last page was already loaded.
            rows = self.selected_inventory_records()
            self._restore_all = _ToolSelection(
                tuple(row.id for row in rows), tuple(str(row.path) for row in rows), set()
            )
        if self._restore_all is None:
            return
        self._select_all_request += 1
        self._set_select_all_pending(True)
        self._leave_select_all()
        with self._selecting_rows():
            table.clearSelection()
        self.update_library_actions()

    def check_tool_reload(self) -> None:
        """A failed page read leaves the old table visible without emitting modelReset."""
        model = self._window.inventory_model
        if (
            self._restore_all is not None
            and model.total_for_shown_filter(model.inventory_filter) is None
        ):
            self._on_select_all_failed("", "")

    def _queue_select_all(self, request: int) -> None:
        """Start ``request`` once the table shows the rows of its newest read."""

        if self._select_all_queued == request:
            return
        self._select_all_queued = request

        def start() -> None:
            if self._select_all_queued == request:
                self._select_all_queued = 0
            self._start_select_all(request)

        self._window.inventory_model.when_reloaded(start)

    def _start_select_all(self, request: int) -> None:
        """Select every row of the table's filter (``request``: the Select all asked for)."""

        if request != self._select_all_request or not self._window._inventory_select_all_pending:
            return
        model = self._window.inventory_model
        restoring = self._restore_all
        if restoring is not None and model.read_problem:
            self._on_select_all_failed("", "")
            return
        if not model.canFetchMore() and restoring is None:
            # Every row of the filter is in the table: select them now.
            self._set_select_all_pending(False)
            with self._selecting_rows():
                self._window.library_page.inventory_table.selectAll()
            self._all_loaded = True
            self._summary = None
            self._show_selected_count(model.rowCount())
            self.sync_inventory_header_checkbox()
            self.update_library_actions()
            return
        runner = self._select_all_runner
        if runner is None:
            runner = TaskRunner(self)
            runner.progress.connect(self._on_select_all_progress)
            runner.succeeded.connect(self._on_select_all_read)
            runner.failed.connect(self._on_select_all_failed)
            runner.busy_changed.connect(self._on_select_all_runner_busy)
            self._select_all_runner = runner
        if runner.busy:
            # An older read still runs: this one starts when it has ended.
            runner.discard()
            self._select_all_restart = True
            return
        factory = self._window._session_factory
        inventory_filter = model.shown_filter
        sort_column, descending = model.sql_sort
        generation = model.generation

        total = model.total_rows

        def work(progress: Progress) -> tuple[int, FilterSelection, set[int]]:
            selection = read_filter_selection(
                factory,
                inventory_filter=inventory_filter,
                sort_column=sort_column,
                descending=descending,
                model_generation=generation,
                stopped=lambda: request != self._select_all_request,
                progress=lambda count: progress(count, total, ""),
            )
            excluded = restoring.exclusions_after(selection, total) if restoring else set()
            return request, selection, excluded

        # Small synchronous Library views finish their reload before returning to the tool.
        # The desktop and all large selections keep the full read on the worker.
        if (
            restoring is not None
            and not self._window._defer_startup_work
            and max(total, len(restoring.ids)) <= 500
        ):
            try:
                result = work(lambda *_: None)
            except Exception:
                self._on_select_all_failed("", "")
            else:
                self._on_select_all_read("", result)
            return
        runner.start("library_select_all", work)

    @Slot(str, int, int, str)
    def _on_select_all_progress(self, _phase: str, done: int, total: int, _text: str) -> None:
        if self._window._inventory_select_all_pending:
            self._window.status_label.setText(words.LIBRARY_SELECTING(done=done, total=total))

    @Slot(bool)
    def _on_select_all_runner_busy(self, busy: bool) -> None:
        if busy or not self._select_all_restart:
            return
        self._select_all_restart = False
        self._start_select_all(self._select_all_request)

    @Slot(str, object)
    def _on_select_all_read(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 3:
            return
        request, selection, excluded = result
        model = self._window.inventory_model
        if (
            request != self._select_all_request
            or not self._window._inventory_select_all_pending
            or not isinstance(selection, FilterSelection)
        ):
            return  # stopped meanwhile (Clear, a click, Escape, the header, a new filter)
        if selection.model_generation != model.generation or model.reloading:
            # The table was read again meanwhile: select the rows of what it shows now.
            self._queue_select_all(request)
            return
        restoring = self._restore_all is not None
        if restoring and (
            selection.count != model.total_rows
            or model.rowCount() > selection.count
            or any(
                record.id != selection.ids[row] or str(record.path) != str(selection.paths[row])
                for row in range(model.rowCount())
                for record in (model.record_at(row),)
            )
        ):
            self._on_select_all_failed("", "")
            return
        self._restore_all = None
        self._set_select_all_pending(False)
        self._select_all = selection
        self._select_all_excluded = excluded
        self._select_all_waiting = set(selection.waiting_in_review)
        self._select_all_not_ready = set(selection.not_fingerprinted)
        self._summary = None
        if restoring:
            if selection.count != len(excluded):
                self.on_inventory_rows_inserted(QModelIndex(), 0, model.rowCount() - 1)
            if not model.canFetchMore() or selection.count == len(excluded):
                self._leave_select_all()
                self._all_loaded = selection.count != len(excluded)
        else:
            with self._selecting_rows():
                self._window.library_page.inventory_table.selectAll()
        self._window.library_page.show_inventory_track_details()
        self._show_selected_count(selection.count - len(excluded))
        self.sync_inventory_header_checkbox()
        self.update_library_actions()
        self.update_audio_integrity_selection_status()

    @Slot(str, str)
    def _on_select_all_failed(self, _phase: str, message: str) -> None:
        if not self._window._inventory_select_all_pending:
            return
        if self._restore_all is not None:
            self.stop_select_all(clear=True)
            self._window.status_label.setText(words.LIBRARY_TRACK_SELECTION_CHANGED())
            return
        self._set_select_all_pending(False)
        self._window.status_label.setText(words.LIBRARY_ALL_FAILED())
        self._window.status_label.setToolTip(message)
        self.sync_inventory_header_checkbox()
        self.update_library_actions()

    def stop_select_all(self, *, clear: bool = False) -> None:
        """Stop a Select all still being read, and leave every-row selection (0.8.34).

        ``clear`` also clears the table's selection (the header unticked, Clear)."""

        was_pending = self._window._inventory_select_all_pending
        self._restore_all = None
        self._set_select_all_pending(False)
        self._select_all_request += 1
        self._select_all_queued = 0
        self._select_all_restart = False
        if self._select_all_runner is not None and self._select_all_runner.busy:
            self._select_all_runner.discard()
        self._leave_select_all()
        if clear:
            with self._selecting_rows():
                self._window.library_page.inventory_table.clearSelection()
        self._summary = None
        if was_pending:
            self._window.status_label.setText(words.LIBRARY_ALL_STOPPED())
        self.sync_inventory_header_checkbox()
        self.update_library_actions()

    def _show_selected_count(self, count: int) -> None:
        label = self._window.status_label
        label.setText(words.LIBRARY_ALL_SELECTED(n=count))
        label.selection_notice = label.revision

    def _clear_selection_notice(self) -> None:
        label = self._window.status_label
        if label.revision == label.selection_notice:
            label.clear()
        label.selection_notice = None

    def _leave_select_all(self) -> None:
        self._clear_selection_notice()
        self._all_loaded = False
        self._select_all = None
        self._select_all_excluded = set()
        self._select_all_waiting = set()
        self._select_all_not_ready = set()
        self._summary = None

    @contextmanager
    def _selecting_rows(self) -> Iterator[None]:
        self._selecting += 1
        try:
            yield
        finally:
            self._selecting -= 1

    @Slot(QItemSelection, QItemSelection)
    def on_inventory_selection_changed(
        self, selected: QItemSelection, deselected: QItemSelection
    ) -> None:
        """Runs first on every Library selection change (0.8.34).

        A change the user makes while Select all is read stops it (the selection made meanwhile
        stays). Checkboxes and Ctrl edit the selection across pages. A new row selection
        replaces it with the table's own selection."""

        self._summary = None
        if self._selecting:
            return
        self._clear_selection_notice()
        if self._window._inventory_select_all_pending:
            self.stop_select_all()
            return
        editing = self._window.library_page.inventory_table.row_checks.changing or bool(
            QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier
        )
        if self._select_all is None:
            if not editing:
                self._all_loaded = False
            return
        model = self._window.inventory_model
        rows = model.rowCount()
        added = [row for row in selection_rows(selected) if row < rows]
        removed = [row for row in selection_rows(deselected) if row < rows]
        if editing and removed and not added:
            self._select_all_excluded.update(model.record_at(row).id for row in removed)
            return
        if editing and added and not removed:
            ids = {model.record_at(row).id for row in added}
            if ids <= self._select_all_excluded:
                self._select_all_excluded.difference_update(ids)
                return
        self._leave_select_all()

    @Slot(QModelIndex, int, int)
    def on_inventory_rows_inserted(self, _parent: QModelIndex, first: int, last: int) -> None:
        """Rows loaded while every row of the filter is selected are selected too."""

        if self._select_all is None:
            return
        model = self._window.inventory_model
        excluded = self._select_all_excluded
        last_column = model.columnCount() - 1
        selection = QItemSelection()
        start: int | None = None
        for row in range(first, last + 2):
            keep = row <= last and model.record_at(row).id not in excluded
            if keep and start is None:
                start = row
            elif not keep and start is not None:
                selection.select(model.index(start, 0), model.index(row - 1, last_column))
                start = None
        if selection.isEmpty():
            return
        with self._selecting_rows():
            self._window.library_page.inventory_table.selectionModel().select(
                selection,
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
        self._summary = None

    @Slot()
    def on_inventory_model_reset(self) -> None:
        """The table was read again: its selection is gone, and so is a Select all; one still
        being read selects the rows of the new read."""

        self._summary = None
        self._leave_select_all()
        if self._window._inventory_select_all_pending:
            self._queue_select_all(self._select_all_request)

    @Slot(QModelIndex, QModelIndex)
    def on_inventory_rows_changed(self, top_left: QModelIndex, bottom_right: QModelIndex) -> None:
        """A refreshed row's states count for the every-row selection as they are now."""

        self._summary = None
        if self._select_all is None:
            return
        model = self._window.inventory_model
        waiting = {ReviewState.REQUIRED, ReviewState.APPROVED}
        for row in range(max(0, top_left.row()), min(bottom_right.row(), model.rowCount() - 1) + 1):
            record = model.record_at(row)
            if record.review_state in waiting:
                self._select_all_waiting.add(record.id)
            else:
                self._select_all_waiting.discard(record.id)
            if record.fingerprint_state is FingerprintState.READY:
                self._select_all_not_ready.discard(record.id)
            else:
                self._select_all_not_ready.add(record.id)

    def stop_select_all_on_escape(self) -> bool:
        """Escape in the track table stops a Select all being read (True when it did)."""

        if not self._window._inventory_select_all_pending:
            return False
        self.stop_select_all()
        return True

    @Slot()
    def sync_inventory_header_checkbox(self) -> None:
        """Reflect whether all loaded rows are selected back onto the header checkbox.

        0.8.34: while every row of the filter is selected the header is ticked (partly, when
        rows were deselected)."""
        page = self._window.library_page
        if self._window._inventory_select_all_pending:
            page.inventory_header.set_check_state(Qt.CheckState.PartiallyChecked)
            return
        if self._select_all is not None:
            page.inventory_header.set_check_state(
                Qt.CheckState.PartiallyChecked
                if self._select_all_excluded
                else Qt.CheckState.Checked
            )
            return
        total_rows = self._window.inventory_model.rowCount()
        selected = selected_row_count(page.inventory_table.selectionModel())
        state = (
            Qt.CheckState.Unchecked
            if selected == 0 or total_rows == 0
            else Qt.CheckState.Checked
            if selected == total_rows
            else Qt.CheckState.PartiallyChecked
        )
        page.inventory_header.set_check_state(state)
