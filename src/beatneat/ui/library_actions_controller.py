"""Which of Library's and the scope's actions are enabled, and what the selection is.

``LibraryActionsController`` keeps Library's buttons in step with the selection, Safe Mode, the
writer lease, the Plex setup and every running job (``update_library_actions``,
``update_filename_rename_action``, ``update_scope_actions``, the integrity status line), and
answers what is selected (``selected_inventory_paths``, ``selected_review_paths``,
``all_inventory_paths``, the rename selection). It runs the header checkboxes of the scope and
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

from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.pipeline import FingerprintState, ReviewState
from beatneat.domain.source_damage import OUTDATED_LABEL
from beatneat.ui.action_availability import set_action_blocker, waits_for
from beatneat.ui.filename_rename_controller import rename_job_conflict
from beatneat.ui.home_workspace import plural
from beatneat.ui.inventory_table_model import audio_integrity_tooltip
from beatneat.ui.library_selection import FilterSelection, read_filter_selection
from beatneat.ui.review_items import KEEP_CURRENT_PATH_MODE, REVIEW_REFRESH_HOLD_TEXT
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import (
    first_selected_row,
    selected_row_count,
    selected_rows,
    selection_rows,
)
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_text import friendly_pipeline_label

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

# Shown when Select all stops before every row was read (Clear, a click, the header, Escape).
SELECT_ALL_STOPPED_TEXT = "Select all stopped; the selection is as you left it"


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

    def paths(self) -> frozenset[Path]:
        if self._paths is None:
            self._paths = self.absolute_paths()
        return self._paths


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
        # since with Ctrl (Ctrl+click or Ctrl+Space) by their record id.
        self._select_all: FilterSelection | None = None
        self._select_all_excluded: set[int] = set()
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

    def all_inventory_paths(self) -> tuple[Path, ...]:
        paths: list[Path] = []
        offset = 0
        scope_roots = tuple(self._window.scan_controller.roots_from_model())
        scope_files = tuple(self._window.scan_controller._selected_scope_files)
        inventory_filter = InventoryFilter(
            scope_roots=scope_roots,
            scope_files=scope_files,
            scope_required=bool(scope_roots or scope_files),
            include_unavailable=False,
        )
        with self._window._session_factory() as session:
            repository = InventoryRepository(session)
            while True:
                page = repository.list_page(
                    limit=500,
                    offset=offset,
                    inventory_filter=inventory_filter,
                )
                paths.extend(record.path for record in page)
                if len(page) < 500:
                    break
                offset += len(page)
        return tuple(paths)

    def selected_inventory_paths(self) -> tuple[Path, ...]:
        """Return the exact currently selected Inventory path snapshot in visible row order.

        0.8.34: with every row of the filter selected (Select all over a paged table) these are
        all of the filter's rows in the table's order, less the ones deselected with Ctrl."""

        selection = self._select_all
        if selection is not None:
            excluded = self._select_all_excluded
            if not excluded:
                return selection.paths
            return tuple(
                path
                for record_id, path in zip(selection.ids, selection.paths, strict=True)
                if record_id not in excluded
            )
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
                    (record_id, path)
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
        self._window.library_workspace.tag_editor_button.setEnabled(selection_count > 0)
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
        page.show_in_review_button.setToolTip(
            "Open Review with the selected tracks' proposals selected."
            if in_review
            else "Select a track that waits in Review (its State is Ready or Approved)."
            if selected
            else "Select tracks first."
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
        process_overlap = bool(owned_batch) and bool(owned_batch.intersection(summary.paths()))
        full_auto_overlap = bool(owned_processing) and bool(
            owned_processing.intersection(summary.paths())
        )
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
                f"Queue process to approval ({count:,})"
                if self._window._library_processing_thread is not None
                else f"Process to approval ({count:,})"
            )
            page.process_library_button.setAccessibleName(
                f"Process {count} selected Inventory tracks to Review approval"
            )
            page.process_library_button.setToolTip(
                "Snapshot and queue these disjoint Inventory rows behind the active read/"
                "research batch. A disjoint Full Auto batch may continue in parallel."
                if self._window._library_processing_thread is not None
                else "Audit, fingerprint, identify, research, and conditionally Deep Research "
                "only the selected Inventory rows. The exact selection is snapshotted at "
                "start; MP3 tags are not changed. A disjoint Full Auto batch may run beside it."
            )
        else:
            count = self._window.inventory_model.total_rows
            page.process_library_button.setText(f"Process to approval ({count:,})")
            page.process_library_button.setAccessibleName(
                f"Rescan and process all {count} current Library tracks to Review approval"
            )
            page.process_library_button.setToolTip(
                "Rescan the current Scan Scope, then audit, fingerprint, identify, research, "
                "and conditionally Deep Research every current Library file."
            )
        full_auto_enabled = self._window._user_settings.full_auto_processing_enabled
        full_auto_ready = (
            selected
            and selection_count <= 256
            and self._window.full_auto_controller.job.thread is None
            and not parallel_blocker
            and not full_auto_overlap
        )
        page.full_auto_process_button.setText(f"Full Auto Process ({selection_count:,})")
        page.full_auto_process_button.setEnabled(full_auto_ready)
        setup_blocker = self._window.full_auto_controller.full_auto_setup_blocker()
        page.full_auto_process_button.setProperty("writeAction", setup_blocker is None)
        page.full_auto_process_button.setProperty("setupAction", setup_blocker is not None)
        full_auto_style = page.full_auto_process_button.style()
        full_auto_style.unpolish(page.full_auto_process_button)
        full_auto_style.polish(page.full_auto_process_button)
        if not full_auto_enabled:
            page.full_auto_process_button.setToolTip(
                "Full Auto Process is disabled. Click to open the Auto Processing Studio and "
                "continue to its exact Settings requirement."
            )
        elif not selected:
            page.full_auto_process_button.setToolTip(
                "Select one or more Inventory tracks to run Full Auto Process."
            )
        elif selection_count > 256:
            page.full_auto_process_button.setToolTip(
                "Full Auto Process accepts at most 256 exact tracks per safety-gated batch."
            )
        elif not self._window._user_settings.online_lookup_enabled:
            page.full_auto_process_button.setToolTip(
                "Enable Online Lookup in Settings > Identification and research > Online sources "
                "before Full Auto Process."
            )
        elif not self._window._user_settings.embed_artwork:
            page.full_auto_process_button.setToolTip(
                "Enable artwork embedding in Settings > Covers and art > Writing covers before "
                "Full Auto Process."
            )
        elif not self._window._user_settings.backup_directory:
            page.full_auto_process_button.setToolTip(
                "Choose a backup directory in Settings > Backups and recovery > Backups and Undo "
                "before Full Auto Process."
            )
        elif self._window._safe_mode:
            page.full_auto_process_button.setToolTip(
                "Full Auto Process is unavailable in Safe Mode because it changes files."
            )
        elif self._window.full_auto_controller.job.thread is not None:
            page.full_auto_process_button.setToolTip("A Full Auto Process batch is already active.")
        elif parallel_blocker:
            page.full_auto_process_button.setToolTip(
                "Wait for the conflicting active task to finish."
            )
        elif full_auto_overlap:
            page.full_auto_process_button.setToolTip(
                "The selection overlaps the active Process to approval batch. Select disjoint "
                "tracks to run both jobs in parallel."
            )
        else:
            page.full_auto_process_button.setToolTip(
                "Process the exact selected tracks, choose the strongest artwork, approve the "
                "best proposals, and apply verified changes with backup and transaction history. "
                "A disjoint Process to approval batch may run beside it."
            )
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
            "Syncing Plex…" if plex_busy else f"Sync with Plex ({selection_count:,})"
        )
        page.sync_plex_folder_button.setText("Syncing Plex…" if plex_busy else "Sync Plex folder")
        page.sync_plex_button.setEnabled(plex_ready)
        page.sync_plex_folder_button.setEnabled(plex_folder_ready)
        page.plex_setup_button.setVisible(plex_setup_blocker is not None)
        page.plex_setup_button.setToolTip(
            f"{plex_setup_blocker} Open Plex setup."
            if plex_setup_blocker is not None
            else "Plex setup is complete and verified for this session."
        )
        if plex_setup_blocker is not None:
            page.sync_plex_button.setToolTip(plex_setup_blocker)
            page.sync_plex_folder_button.setToolTip(plex_setup_blocker)
        elif not selected:
            page.sync_plex_button.setToolTip("Select Inventory tracks to sync with Plex.")
        elif plex_busy:
            page.sync_plex_button.setToolTip("A Plex synchronization is already active.")
        else:
            page.sync_plex_button.setToolTip(
                "Compare the exact selection, directly update changed Plex fields in parallel, "
                "and verify without changing MP3 files or Plex-wide policy."
            )
        if plex_setup_blocker is None and not plex_busy:
            page.sync_plex_folder_button.setToolTip(
                "Synchronize every current track under the selected Scan Scope folder. Each "
                "root is scanned once and path-stable tracks update while scanning continues."
            )
        set_action_blocker(page.fingerprint_button, busy_reason, enabled=selected)
        page.delete_library_files_button.setEnabled(
            selected
            and selection_count <= 256
            and not self._window._safe_mode
            and self._window._library_delete_thread is None
            and not self._window._background_processing_conflicts(tuple(summary.paths()))
        )
        # 0.8.10: plain words with the count; the confirmation follows ("…").
        page.delete_library_files_button.setText(
            f"Remove {selection_count:,} from Library…" if selected else "Remove from Library…"
        )
        set_action_blocker(page.research_selected_button, busy_reason, enabled=selected)
        bounded_selection = selected and selection_count <= 256
        set_action_blocker(page.audio_integrity_button, busy_reason, enabled=bounded_selection)
        tools = self._window.audio_tools_controller
        frames_wait = busy_reason or (
            waits_for("frame_repair") if tools.frame_repair_job.thread is not None else ""
        )
        set_action_blocker(page.repair_frames_button, frames_wait, enabled=bounded_selection)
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
            set_action_blocker(button, repair_wait, enabled=bounded_selection)
        # 0.8.36 (U-21): Rename's own check (the selected proposal's cover search does not hold
        # it); this method's ``busy`` counts the search, and disabled Rename while it ran, so a
        # click as a row was selected did nothing.
        self.update_filename_rename_action()
        provider_ready = self._window._provider_settings_ready()
        fingerprints_ready = summary.fingerprinted
        deep_ready = self._window._deep_research_settings_ready()
        page.deep_research_selected_button.setEnabled(
            selected and selection_count <= 256 and not busy and fingerprints_ready and deep_ready
        )
        if not selected:
            page.deep_research_selected_button.setToolTip(
                "Select one or more unresolved fingerprinted tracks."
            )
        elif not fingerprints_ready:
            page.deep_research_selected_button.setToolTip(
                "Fingerprint every selected track so its local duration can be verified."
            )
        elif not deep_ready:
            page.deep_research_selected_button.setToolTip(
                "Enable Online lookup and MusicBrainz in Provider Settings."
            )
        else:
            page.deep_research_selected_button.setToolTip(
                "Use filenames, current tags, MusicBrainz search, known-version labels, and "
                "duration matching. Results require Review and no tags are written."
            )
        page.identify_button.setEnabled(
            selected and not busy and fingerprints_ready and provider_ready
        )
        if not selected:
            page.identify_button.setToolTip("Select one or more fingerprinted inventory rows.")
        elif busy_reason:
            page.identify_button.setToolTip(busy_reason)
        elif not fingerprints_ready:
            page.identify_button.setToolTip(
                "Fingerprint every selected file before identification."
            )
        elif not provider_ready:
            page.identify_button.setToolTip(
                "In Provider Settings, enable online lookup, AcoustID, MusicBrainz, and a "
                "keyring credential reference."
            )
        else:
            page.identify_button.setToolTip(
                "Look up selected fingerprints with AcoustID and MusicBrainz; no tags are written."
            )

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
        button.setText("Rename")
        button.setAccessibleName(
            f"Rename {count} selected {source} files with the saved naming format"
            if count
            else "Rename selected files with the saved naming format"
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
            1 <= count <= 256
            and not busy
            and not held
            and not self._window._safe_mode
            and self._window._user_settings.path_update_mode != KEEP_CURRENT_PATH_MODE
            and self._window._user_settings.backup_directory
        )
        if not count:
            return ready, (
                "Select 1-256 proposal rows in Apply. If none are selected there, the exact "
                "Library selection is used as a fallback."
            )
        if self._window._safe_mode:
            return ready, "Filename updates are disabled in Safe Mode."
        if busy:
            return ready, waits_for(self._window._blocking_job_key() or "the active job")
        if held:
            return ready, REVIEW_REFRESH_HOLD_TEXT
        if self._window._user_settings.path_update_mode == KEEP_CURRENT_PATH_MODE:
            return ready, (
                "Choose a filename or folder naming format in Settings > Tags and names first."
            )
        if not self._window._user_settings.backup_directory:
            return ready, (
                "Choose a backup directory in Settings > Backups and recovery before "
                "renaming files."
            )
        if count > 256:
            return ready, "Filename updates are bounded to 256 selected files per transaction."
        precedence = (
            "These selected Apply proposal rows take precedence over any Library selection."
            if source == "Apply"
            else "No Apply rows are selected, so the Library selection is the exact scope."
        )
        return ready, (
            f"{precedence} Preview the saved Naming format, then confirm one "
            "byte-preserving, undoable filename transaction."
        )

    @Slot()
    def update_audio_integrity_selection_status(self) -> None:
        """Explain the selected file's persisted integrity state next to the audit action."""

        page = self._window.library_page
        if self._window.audio_tools_controller.integrity_job.thread is not None:
            return
        selection = self._selection_summary()
        if not selection.count:
            page.audio_integrity_status.setText(
                "Integrity is separate from Scan · select up to 256 files, then run Audit selected."
            )
            page.audio_integrity_status.setToolTip(
                "Scan inventories files and reads tags. Audit selected performs bounded "
                "structural, parser, technical-quality, and duration checks."
            )
            return
        if selection.count > 1 or selection.single is None:
            page.audio_integrity_status.setText(
                f"{selection.count} files selected · Audit selected checks their current exact "
                "snapshots without changing media."
            )
            page.audio_integrity_status.setToolTip(
                "Results are Pass, Attention, or Fail and reset after a later file change."
            )
            return
        record = selection.single
        state = friendly_pipeline_label(record.audio_integrity_state)
        summary = record.audio_integrity_summary or "No integrity audit has been run for this file."
        action = (
            "Run Audit selected to check it."
            if record.audio_integrity_summary is None
            else "Audit selected reruns the checks against the current file."
        )
        if record.integrity_class == "outdated":
            # 0.8.63: a verdict from an older audit version is not today's (domain/audit_currency).
            state = OUTDATED_LABEL
            summary = f"an older version of the audit said: {summary}"
            action = "Audit selected checks it with today's audit."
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
            page.scan_button.setText(f"Scan {plural(selected_count, 'folder', 'folders')} now")
            page.scan_button.setAccessibleName(f"Scan {selected_count} selected scope items")
            page.scan_button.setToolTip(
                "Read only the folders and files checked in the folder list: new, changed and "
                "missing files. Scanning never changes a file."
            )
        else:
            page.scan_button.setText("Scan now")
            page.scan_button.setAccessibleName(
                "Scan all scope items" if has_inventory else "Scan the library folders"
            )
            page.scan_button.setToolTip(
                "Read every library folder again: new, changed and missing files. Results "
                "already found are kept; changed files are read again. Scanning never changes a "
                "file."
            )
        page.scan_button.setEnabled(not busy)

    @Slot(bool)
    def toggle_all_inventory_rows(self, checked: bool) -> None:
        """Select or clear every filtered inventory row via the header checkbox.

        0.8.34 (part SA): when every row is loaded the table selects them at once. Otherwise
        the filter's rows are read on a worker (``read_filter_selection``) and, unless the
        selection changed meanwhile, every row of the filter becomes the selection; the table
        shows its loaded rows selected, and rows loaded later join it."""

        if checked:
            self._leave_select_all()
            self._select_all_request += 1
            self._set_select_all_pending(True)
            total = self._window.inventory_model.total_rows
            self._window.status_label.setText(f"Preparing selection of {total:,} filtered tracks…")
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
        if not model.canFetchMore():
            # Every row of the filter is in the table: select them now.
            self._set_select_all_pending(False)
            with self._selecting_rows():
                self._window.library_page.inventory_table.selectAll()
            self._summary = None
            self._window.status_label.setText(
                f"Selected {model.rowCount():,} filtered Library tracks"
            )
            self.sync_inventory_header_checkbox()
            self.update_library_actions()
            return
        runner = self._select_all_runner
        if runner is None:
            runner = TaskRunner(self)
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
        inventory_filter = model.inventory_filter
        sort_column, descending = model.sql_sort
        generation = model.generation

        def work(_progress: object) -> tuple[int, FilterSelection]:
            return request, read_filter_selection(
                factory,
                inventory_filter=inventory_filter,
                sort_column=sort_column,
                descending=descending,
                model_generation=generation,
                stopped=lambda: request != self._select_all_request,
            )

        runner.start("library_select_all", work)

    @Slot(bool)
    def _on_select_all_runner_busy(self, busy: bool) -> None:
        if busy or not self._select_all_restart:
            return
        self._select_all_restart = False
        self._start_select_all(self._select_all_request)

    @Slot(str, object)
    def _on_select_all_read(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 2:
            return
        request, selection = result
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
        self._set_select_all_pending(False)
        self._select_all = selection
        self._select_all_excluded = set()
        self._select_all_waiting = set(selection.waiting_in_review)
        self._select_all_not_ready = set(selection.not_fingerprinted)
        self._summary = None
        with self._selecting_rows():
            self._window.library_page.inventory_table.selectAll()
        self._window.status_label.setText(f"Selected {selection.count:,} filtered Library tracks")
        self.sync_inventory_header_checkbox()
        self.update_library_actions()
        self.update_audio_integrity_selection_status()

    @Slot(str, str)
    def _on_select_all_failed(self, _phase: str, message: str) -> None:
        if not self._window._inventory_select_all_pending:
            return
        self._set_select_all_pending(False)
        self._window.status_label.setText("Select all failed; the selection is unchanged")
        self._window.status_label.setToolTip(message)
        self.sync_inventory_header_checkbox()
        self.update_library_actions()

    def stop_select_all(self, *, clear: bool = False) -> None:
        """Stop a Select all still being read, and leave every-row selection (0.8.34).

        ``clear`` also clears the table's selection (the header unticked, Clear)."""

        was_pending = self._window._inventory_select_all_pending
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
            self._window.status_label.setText(SELECT_ALL_STOPPED_TEXT)
        self.sync_inventory_header_checkbox()
        self.update_library_actions()

    def _leave_select_all(self) -> None:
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
        stays). While every row of the filter is selected, rows deselected with Ctrl leave it
        and rows selected again with Ctrl rejoin it; any other change makes the table's own
        selection the selection again."""

        self._summary = None
        if self._selecting:
            return
        if self._window._inventory_select_all_pending:
            self.stop_select_all()
            return
        if self._select_all is None:
            return
        model = self._window.inventory_model
        rows = model.rowCount()
        control = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier)
        added = [row for row in selection_rows(selected) if row < rows]
        removed = [row for row in selection_rows(deselected) if row < rows]
        if control and removed and not added:
            self._select_all_excluded.update(model.record_at(row).id for row in removed)
            return
        if control and added and not removed:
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
        rows were deselected with Ctrl)."""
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
