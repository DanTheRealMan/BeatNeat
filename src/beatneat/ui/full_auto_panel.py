"""Live, inspectable operator surface for Full Auto Processing."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.home_overview import plural
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.album_notes import full_auto_album_notes
from beatneat.ui.join_status import display_status, recording_progress
from beatneat.ui.song_artists import recorded_artist_plan, song_artist_note
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.window_text import folder_art_attention_notice

_FIELDS = (
    ("Title", "title"),
    ("Artist", "artist"),
    ("Album Artist", "album_artist"),
    ("Album", "album"),
    ("Album Date", "date"),
    ("Genre", "genre"),
    ("Composer", "composer"),
    ("Producer", "producer"),
    ("Publisher / Label", "publisher"),
    ("Artwork", "artwork"),
)


class FullAutoDecisionPanel(QFrame):
    """Proposal-like queue, decision detail, and recovery controls for Full Auto."""

    pause_requested = Signal()
    continue_requested = Signal()
    undo_requested = Signal(str)
    album_undo_requested = Signal(str)
    # 0.8.61: Cancel (asked by the controller) instead of Stop.
    cancel_requested = Signal()
    setup_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("fullAutoDecisionPanel")
        self.setAccessibleName("Auto Processing Studio")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._rows_by_path: dict[str, int] = {}
        self._events_by_path: dict[str, dict[str, Any]] = {}
        self._album_undo_by_path: dict[str, str] = {}
        self._controls_mode = "idle"
        self._setup_available = False
        self._build()
        self.hide()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        header = QHBoxLayout()
        icon = QLabel()
        set_action_icon(icon, "full auto", size=20)
        icon.setAccessibleName("Full Auto Process")
        header.addWidget(icon)
        title = QLabel("Auto Processing Studio")
        title.setObjectName("fullAutoStudioTitle")
        header.addWidget(title)
        self.state_badge = QLabel("Idle")
        self.state_badge.setObjectName("fullAutoStudioState")
        self.state_badge.setProperty("state", "idle")
        self.state_badge.setAccessibleName("Full Auto state")
        header.addWidget(self.state_badge)
        self.summary_label = QLabel("Choose exact Library tracks to begin.")
        self.summary_label.setObjectName("fullAutoStudioSummary")
        self.summary_label.setMinimumWidth(0)
        header.addWidget(self.summary_label, 1)
        self.progress = QProgressBar()
        self.progress.setObjectName("fullAutoStudioProgress")
        self.progress.setAccessibleName("Full Auto progress")
        self.progress.setTextVisible(True)
        self.progress.setFixedWidth(190)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        header.addWidget(self.progress)
        layout.addLayout(header)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.pause_button = self._button("Pause", "pause", "Pause before the next track begins.")
        self.pause_button.clicked.connect(self.pause_requested.emit)
        controls.addWidget(self.pause_button)
        self.rewind_button = self._button(
            "Rewind", "back", "Move to the previous completed automatic decision."
        )
        self.rewind_button.clicked.connect(self.rewind)
        controls.addWidget(self.rewind_button)
        self.undo_button = self._button(
            "Undo selected",
            "undo",
            "While paused, undo the selected track's verified automatic writes.",
        )
        # It writes files: the amber write button (only writes are amber).
        self.undo_button.setProperty("writeAction", True)
        self.undo_button.setProperty("kind", "write")
        self.undo_button.clicked.connect(self._request_selected_undo)
        controls.addWidget(self.undo_button)
        self.album_undo_button = self._button(
            "Undo album move", "undo", "Preview restoring all tracks in this completed album move."
        )
        self.album_undo_button.setObjectName("fullAutoAlbumUndoButton")
        self.album_undo_button.setProperty("writeAction", True)
        self.album_undo_button.setProperty("kind", "write")
        self.album_undo_button.clicked.connect(self._request_selected_album_undo)
        controls.addWidget(self.album_undo_button)
        self.continue_button = self._button(
            "Continue", "play", "Continue with the remaining tracks after a pause or undo."
        )
        self.continue_button.clicked.connect(self.continue_requested.emit)
        controls.addWidget(self.continue_button)
        # 0.8.61: Cancel (it asks first) replaces Stop, whose keep-the-rest is Pause's now.
        self.cancel_button = self._button(
            "Cancel…",
            "stop",
            "Finish the current track and forget the tracks not started; completed writes stay, "
            "with their Undo. It asks first.",
        )
        self.cancel_button.setObjectName("fullAutoCancelButton")
        self.cancel_button.clicked.connect(self.cancel_requested.emit)
        controls.addWidget(self.cancel_button)
        self.setup_button = self._button(
            "Open Library Settings",
            "settings",
            "Open the setting that enables Full Auto Processing.",
        )
        self.setup_button.clicked.connect(self.setup_requested.emit)
        controls.addWidget(self.setup_button)
        controls.addStretch(1)
        self.legend_label = QLabel("Amber · proposed   Green · approved/applied")
        self.legend_label.setObjectName("fullAutoStudioLegend")
        controls.addWidget(self.legend_label)
        layout.addLayout(controls)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("fullAutoStudioSplitter")
        splitter.setChildrenCollapsible(False)
        splitter.setFixedHeight(420)

        queue_frame = QFrame()
        queue_frame.setObjectName("fullAutoStudioQueue")
        queue_layout = QVBoxLayout(queue_frame)
        queue_layout.setContentsMargins(0, 0, 6, 0)
        queue_layout.setSpacing(4)
        queue_heading = QLabel("Automatic decision queue")
        queue_heading.setObjectName("fullAutoStudioSectionTitle")
        queue_layout.addWidget(queue_heading)
        self.queue_model = QStandardItemModel(0, 6, self)
        self.queue_model.setHorizontalHeaderLabels(
            ("#", "File", "Stage", "Decision", "Confidence", "State")
        )
        self.queue_table = QTableView()
        self.queue_table.setObjectName("fullAutoStudioQueueTable")
        self.queue_table.setAccessibleName("Full Auto decision queue")
        self.queue_table.setModel(self.queue_model)
        self.queue_table.setSortingEnabled(True)
        self.queue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_table.setAlternatingRowColors(True)
        self.queue_table.verticalHeader().setVisible(False)
        self.queue_table.verticalHeader().setDefaultSectionSize(28)
        queue_header = self.queue_table.horizontalHeader()
        explain_cut_titles(queue_header)
        queue_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        queue_header.setStretchLastSection(False)
        queue_header.setSortIndicatorShown(True)
        queue_header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        for column, width in enumerate((42, 210, 120, 190, 90, 92)):
            self.queue_table.setColumnWidth(column, width)
        self.queue_table.selectionModel().currentRowChanged.connect(self._show_current_row)
        queue_layout.addWidget(self.queue_table, 1)
        splitter.addWidget(queue_frame)

        detail_frame = QFrame()
        detail_frame.setObjectName("fullAutoStudioDetail")
        detail_layout = QVBoxLayout(detail_frame)
        detail_layout.setContentsMargins(8, 0, 0, 0)
        detail_layout.setSpacing(4)
        detail_header = QHBoxLayout()
        self.detail_title = QLabel("Decision details")
        self.detail_title.setObjectName("fullAutoStudioSectionTitle")
        self.detail_title.setMinimumWidth(0)
        detail_header.addWidget(self.detail_title)
        detail_header.addStretch(1)
        self.detail_evidence = QLabel("")
        self.detail_evidence.setObjectName("fullAutoStudioEvidence")
        self.detail_evidence.setWordWrap(True)
        self.detail_evidence.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_evidence.setAccessibleName("Full Auto decision evidence and review warnings")
        detail_layout.addLayout(detail_header)
        detail_layout.addWidget(self.detail_evidence)
        self.song_artists = QPlainTextEdit()
        self.song_artists.setReadOnly(True)
        self.song_artists.setTabChangesFocus(True)
        self.song_artists.setAccessibleName(words.FIELD_SONG_ARTISTS())
        self.song_artists.setMaximumHeight(90)
        self.song_artists.hide()
        detail_layout.addWidget(self.song_artists)
        detail_grid = QGridLayout()
        detail_grid.setContentsMargins(0, 0, 0, 0)
        detail_grid.setHorizontalSpacing(8)
        detail_grid.setVerticalSpacing(3)
        self._current_labels: dict[str, QLabel] = {}
        self._chosen_labels: dict[str, QLabel] = {}
        for row, (label, key) in enumerate(_FIELDS):
            name = QLabel(label)
            name.setObjectName("fullAutoStudioFieldName")
            detail_grid.addWidget(name, row, 0)
            current = QLabel("—")
            current.setObjectName("fullAutoStudioCurrent")
            current.setMinimumWidth(0)
            current.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            detail_grid.addWidget(current, row, 1)
            arrow = QLabel("→")
            arrow.setObjectName("fullAutoStudioArrow")
            detail_grid.addWidget(arrow, row, 2)
            chosen = QLabel("—")
            chosen.setObjectName("fullAutoStudioChosen")
            chosen.setProperty("decisionState", "idle")
            chosen.setMinimumWidth(0)
            chosen.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            detail_grid.addWidget(chosen, row, 3)
            self._current_labels[key] = current
            self._chosen_labels[key] = chosen
        detail_grid.setColumnStretch(1, 1)
        detail_grid.setColumnStretch(3, 1)
        detail_layout.addLayout(detail_grid)
        self.activity_feed = QListWidget()
        self.activity_feed.setObjectName("fullAutoStudioActivity")
        self.activity_feed.setAccessibleName("Full Auto activity feed")
        self.activity_feed.setMaximumHeight(70)
        detail_layout.addWidget(self.activity_feed)
        self.companion_paths = QPlainTextEdit()
        self.companion_paths.setReadOnly(True)
        self.companion_paths.setAccessibleName("Proposed song and companion paths")
        self.companion_paths.setTabChangesFocus(True)
        self.companion_paths.setMaximumHeight(90)
        self.companion_paths.hide()
        detail_layout.addWidget(self.companion_paths)
        splitter.addWidget(detail_frame)
        splitter.setSizes((600, 620))
        layout.addWidget(splitter)
        self._set_controls("idle")

    @staticmethod
    def _button(text: str, icon_key: str, tooltip: str) -> QPushButton:
        button = QPushButton(text)
        set_action_icon(button, icon_key, size=16)
        button.setToolTip(tooltip)
        button.setAccessibleName(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def begin(self, paths: tuple[Path, ...]) -> None:
        """Open immediately and snapshot the exact requested queue."""

        self._setup_available = False
        self._rows_by_path.clear()
        self._events_by_path.clear()
        self._album_undo_by_path.clear()
        self.queue_model.removeRows(0, self.queue_model.rowCount())
        self.activity_feed.clear()
        self.activity_feed.show()
        self.song_artists.clear()
        self.song_artists.hide()
        self.companion_paths.hide()
        for index, path in enumerate(paths, start=1):
            key = str(path.absolute())
            items = tuple(
                QStandardItem(value)
                for value in (str(index), path.name, "Queued", "Awaiting analysis", "—", "Waiting")
            )
            items[1].setToolTip(key)
            items[0].setData(key, Qt.ItemDataRole.UserRole)
            self.queue_model.appendRow(items)
            self._rows_by_path[key] = index - 1
            self._events_by_path[key] = {"path": key, "state": "waiting"}
        self.progress.setRange(0, max(1, len(paths)))
        self.progress.setValue(0)
        self.progress.setFormat(f"0 / {len(paths):,}")
        self._set_state("Preparing", "running")
        self.summary_label.setText(f"Preparing {plural(len(paths), 'exact selected track')}…")
        self._set_controls("running")
        self.show()
        if paths:
            self._select_row(0)

    def show_blocked(self, reason: str, *, setup_available: bool = False) -> None:
        self._setup_available = setup_available
        self._set_state("Setup Needed" if setup_available else "Unavailable", "blocked")
        self.summary_label.setText(reason)
        self._append_activity(f"Setup needed · {reason}")
        self._set_controls("blocked")
        self.show()

    def set_pausing(self) -> None:
        self._set_state("Pausing", "attention")
        self.summary_label.setText("Finishing the active track, then pausing at a safe boundary…")
        self._set_controls("pausing")

    def set_paused(self, *, waiting_on_server: bool = False) -> None:
        self._set_state("Paused", "attention")
        self.summary_label.setText(
            "Paused safely. Continue processes the remaining tracks. Cancel ends this run."
            if waiting_on_server
            else "Paused safely. Rewind, inspect, or undo before continuing."
        )
        self._append_activity("Paused at a safe per-track boundary.")
        self._set_controls("server_paused" if waiting_on_server else "paused")

    def show_paused_after_restart(
        self, left: tuple[Path, ...], *, done: int, total: int, on_server: bool = False
    ) -> None:
        """0.8.62: a batch an earlier session paused (its tracks left kept on disk): the queue
        lists the tracks left, and Continue asks you to confirm them again. Round 3
        (``on_server``): a run paused on the automation server, which Continue goes on with."""

        self.begin(left)
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(min(done, total))
        self.progress.setFormat(f"{done:,} / {total:,}")
        self._set_state("Paused", "attention")
        where = " on the background server" if on_server else ""
        self.summary_label.setText(
            f"Paused{where} · {done:,} of {total:,} tracks done. Continue asks you to confirm "
            f"the {len(left):,} tracks left. Cancel ends this run."
        )
        self._append_activity("Paused at a safe per-track boundary before BeatNeat closed.")
        self._set_controls("server_paused" if on_server else "paused")

    def set_running(self) -> None:
        self._set_state("Running", "running")
        self.summary_label.setText("Automatic decisions and verified writes are continuing…")
        self._append_activity("Continued with the remaining queue.")
        self._set_controls("running")

    def set_cancelling(self) -> None:
        self._set_state("Cancelling", "attention")
        self.summary_label.setText(
            "Cancelling after the active track; completed writes remain undoable."
        )
        self._set_controls("stopping")

    # Before 0.8.61 the batch's second control was Stop; its end is a Cancel now.
    set_stopping = set_cancelling

    def set_ending(self) -> None:
        self._set_state("Cancelling", "attention")
        self.summary_label.setText("Ending the paused run. Completed writes remain undoable.")
        self._set_controls("ending")

    def set_finished(self, result: dict[str, Any]) -> None:
        self._album_undo_by_path = {
            move["source"]: group["group_id"]
            for group in result.get("album_undo_groups", [])
            for move in group["moves"]
        }
        if message := result.get("album_undo_message"):
            self._append_activity(str(message))
        partial_plex = 0
        position_reviews: set[str] = set()
        applied_plex_reviews: set[str] = set()
        for item in result.get("items", []):
            if not isinstance(item, dict):
                continue
            # The final result also arrives when a server did not send a live event.
            if item.get("song_artists"):
                path = str(item.get("path", ""))
                if path in self._events_by_path:
                    self._events_by_path[path]["song_artists"] = item["song_artists"]
                    if self._rows_by_path[path] == self.queue_table.currentIndex().row():
                        self._render_detail(self._events_by_path[path])
            if item.get("release_position_review_required"):
                position_reviews.add(str(item.get("path", "")))
            if item.get("plex_review_required"):
                applied_plex_reviews.add(str(item.get("target_path") or item.get("path", "")))
            if (
                str(item.get("outcome", "")).startswith("no_changes")
                or item.get("release_position_review_required")
                or item.get("plex_review_required")
                or item.get("path_change_hold")
            ):
                # Per-track events precede the final Plex pass. Reconcile its final outcome
                # without emitting another completion or granting new write authority.
                self.apply_event({**item, "event": "track_completed"})
                partial_plex += item.get("outcome") == "no_changes_plex_partially_synchronized"
        count = int(result.get("count", 0))
        applied = int(result.get("applied_count", 0))
        failed = int(result.get("failed_count", 0))
        no_changes = int(result.get("no_change_count", 0))
        retry_queued = int(result.get("provider_retry_queued_count", 0))
        history = result.get("media_server_summary")
        companions = int(result.get("companion_review_count", 0))
        cues = int(result.get("cue_sheet_hold_count", 0))
        manual_review = int(result.get("manual_release_review_count", 0))
        unresolved = int(result.get("unresolved_count", 0))
        recovery_capacity = int(result.get("recovery_capacity_required_count", 0))
        kept_as_is = int(result.get("verified_as_is_count", 0)) + int(
            result.get("kept_source_version_count", 0)
        )
        # 0.7.19: album changed but the previous album's cover is still embedded.
        stale_covers = int(result.get("artwork_stale_count", 0))
        # 0.7.64: reviewed covers (artwork_choices, API/MCP/CLI) that were not embedded.
        choices_not_applied = int(result.get("artwork_choice_not_applied_count", 0) or 0)
        # 0.7.65: approved album changes that were not written (their cover failed).
        albums_deferred = int(result.get("album_change_deferred_count", 0) or 0)
        # 0.7.65 (C8): held tracks whose reviewed cover was embedded on its own.
        covers_on_hold = int(result.get("artwork_embedded_on_hold_count", 0) or 0)
        # 0.7.72: tracks held whole for a reviewer's cover (their best cover is a store graphic).
        store_graphic_held = int(result.get("store_graphic_cover_held_count", 0) or 0)
        # 0.7.20: tags written with real punctuation instead of filename-safe look-alikes.
        lookalike_repairs = int(result.get("lookalike_punctuation_repaired", 0))
        # 0.7.43: written tracks in mixed-album folders whose folder art Plex shows everywhere.
        folder_art_notice = folder_art_attention_notice(result.get("folder_art_attention"))
        cancelled = bool(result.get("cancelled", False))
        self.progress.setValue(min(count, self.progress.maximum()))
        self.progress.setFormat(f"{count:,} / {self.progress.maximum():,}")
        self._set_state(
            "Cancelled"
            if cancelled
            else "Attention"
            if partial_plex
            or position_reviews
            or applied_plex_reviews
            or stale_covers
            or choices_not_applied
            or albums_deferred
            or store_graphic_held
            or companions
            or cues
            or history
            else "Completed",
            "attention"
            if cancelled
            or partial_plex
            or position_reviews
            or applied_plex_reviews
            or stale_covers
            or choices_not_applied
            or albums_deferred
            or store_graphic_held
            or companions
            or cues
            or history
            else "ok",
        )
        self.summary_label.setText(
            f"{applied:,} applied · {no_changes:,} no changes · "
            f"{retry_queued:,} provider retries · {manual_review:,} manual release reviews · "
            f"{unresolved:,} unresolved · {recovery_capacity:,} recovery-capacity stops · "
            f"{failed:,} failed"
            + (f" · {history}" if history else "")
            + (f" · {companions:,} need companion confirmation" if companions else "")
            + (f" · {cues:,} paths held for cue sheets" if cues else "")
            + (f" · {kept_as_is:,} kept as is" if kept_as_is else "")
            + (f" · {partial_plex:,} partial Plex repairs need review" if partial_plex else "")
            + (f" · {len(position_reviews):,} numbering reviews needed" if position_reviews else "")
            + (
                f" · {len(applied_plex_reviews):,} applied tracks need Plex review"
                if applied_plex_reviews
                else ""
            )
            + (
                f" · {stale_covers:,} kept the previous album's cover (artwork retry)"
                if stale_covers
                else ""
            )
            + (
                f" · {plural(choices_not_applied, 'reviewed cover')} not embedded"
                if choices_not_applied
                else ""
            )
            + (
                f" · {plural(albums_deferred, 'album change')} deferred, "
                "cover unavailable (not written)"
                if albums_deferred
                else ""
            )
            + (
                f" · {plural(covers_on_hold, 'held track')} got "
                f"{'its' if covers_on_hold == 1 else 'their'} reviewed cover (cover only)"
                if covers_on_hold
                else ""
            )
            + (
                f" · {store_graphic_held:,} held whole for a cover (store graphic; nothing written)"
                if store_graphic_held
                else ""
            )
            + (
                f" · {lookalike_repairs:,} look-alike punctuation tags repaired"
                if lookalike_repairs
                else ""
            )
            + (f" · {folder_art_notice}" if folder_art_notice else "")
            + (" · remaining tracks unchanged" if cancelled else "")
        )
        self._append_activity(self.summary_label.text())
        for note in full_auto_album_notes(result):
            self._append_activity(note)
        self._set_controls("finished")

    def set_failed(self, message: str) -> None:
        self._set_state("Attention", "error")
        self.summary_label.setText(message)
        self._append_activity(f"Ended safely · {message}")
        self._set_controls("finished")

    def apply_event(self, event: object) -> None:
        if not isinstance(event, dict):
            return
        kind = str(event.get("event", ""))
        path = str(event.get("path", ""))
        if kind == "batch_paused":
            self.set_paused()
            return
        if kind == "batch_resumed":
            self.set_running()
            return
        if kind == "folder_art_attention":
            # 0.7.43: a notice only; nothing is quarantined automatically.
            self._append_activity(str(event.get("message", "")))
            return
        if kind == "plex_progress":
            if event.get("background") is True:
                # A background path-stable wave overlaps later writes; the track progress stays
                # in charge and the wave's start and finish events reach the activity log.
                return
            completed = event.get("completed")
            total = event.get("total")
            lane = str(event.get("plex_lane", "plex")).replace("_", " ").title()
            message = str(event.get("message", "Synchronizing exact Plex tracks"))
            self._set_state("Syncing Plex", "running")
            if isinstance(completed, int) and isinstance(total, int) and total > 0:
                self.progress.setRange(0, total)
                self.progress.setValue(completed)
                self.progress.setFormat(f"Plex · {lane} · {completed:,} / {total:,}")
            self.summary_label.setText(f"{lane} · {message}")
            self._append_activity(self.summary_label.text())
            return
        if path and path in self._rows_by_path:
            state = self._events_by_path.setdefault(path, {"path": path})
            state.update(cast(dict[str, Any], event))
            row = self._rows_by_path[path]
            stage, decision, status = self._queue_words(kind, event)
            if stage:
                self.queue_model.item(row, 2).setText(stage)
            if decision:
                self.queue_model.item(row, 3).setText(decision)
            confidence = event.get("confidence")
            if isinstance(confidence, (float, int)):
                self.queue_model.item(row, 4).setText(f"{float(confidence):.0%}")
            if status:
                self.queue_model.item(row, 5).setText(status)
                for column in range(self.queue_model.columnCount()):
                    self.queue_model.item(row, column).setData(
                        status.lower(), Qt.ItemDataRole.UserRole + 1
                    )
            if kind in {"track_started", "decision_proposed", "decision_approved"}:
                self._select_row(row)
            if self.queue_table.currentIndex().row() == row:
                self._render_detail(state)
        completed = event.get("completed")
        total = event.get("total")
        if isinstance(completed, int) and isinstance(total, int) and total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(completed)
            eta_seconds = event.get("eta_seconds")
            eta_suffix = (
                f" · ETA {_compact_duration(float(eta_seconds))}"
                if isinstance(eta_seconds, (int, float))
                and not isinstance(eta_seconds, bool)
                and eta_seconds > 0
                and completed < total
                else ""
            )
            self.progress.setFormat(f"{completed:,} / {total:,}{eta_suffix}")
        message_value = event.get("message")
        if isinstance(message_value, str) and message_value:
            shown = recording_progress(kind, completed, total, message_value)
            self.summary_label.setText(shown)
            self._append_activity(shown)

    def mark_undoing(self, path: str) -> None:
        row = self._rows_by_path.get(path)
        if row is None:
            return
        self.queue_model.item(row, 5).setText("Undoing")
        self.summary_label.setText(f"Undoing verified changes for {Path(path).name}…")
        self.undo_button.setEnabled(False)

    def mark_undone(self, path: str) -> None:
        state = self._events_by_path.get(path)
        if state is not None:
            state["state"] = "undone"
            state["metadata_operation_id"] = None
            state["filename_operation_id"] = None
            state["artwork_operation_ids"] = []
        row = self._rows_by_path.get(path)
        if row is not None:
            self.queue_model.item(row, 5).setText("Undone")
            self.queue_model.item(row, 3).setText("Restored previous file")
            self._select_row(row)
        self.summary_label.setText(
            f"Restored {Path(path).name}; the remaining queue is still paused."
        )
        self._append_activity(self.summary_label.text())
        self._set_controls(self._controls_mode)

    def selected_event(self) -> dict[str, Any] | None:
        index = self.queue_table.currentIndex()
        if not index.isValid():
            return None
        path = self.queue_model.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
        return self._events_by_path.get(str(path))

    def rewind(self) -> None:
        current = self.queue_table.currentIndex().row()
        for row in range(current - 1, -1, -1):
            state = self.queue_model.item(row, 5).text().lower()
            if state in {"applied", "completed", "attention", "undone"}:
                self._select_row(row)
                self._append_activity(f"Rewound to {self.queue_model.item(row, 1).text()}.")
                return

    def _request_selected_undo(self) -> None:
        event = self.selected_event()
        if event is None:
            return
        path = str(event.get("path", ""))
        if path:
            self.undo_requested.emit(path)

    def _request_selected_album_undo(self) -> None:
        event = self.selected_event() or {}
        group = self._album_undo_by_path.get(str(event.get("path", "")))
        if group is not None:
            self.album_undo_requested.emit(group)

    def album_undo_finished(self, group_id: str) -> None:
        self._album_undo_by_path = {
            path: group for path, group in self._album_undo_by_path.items() if group != group_id
        }
        self._set_controls(self._controls_mode)

    def _show_current_row(self, current: object, _previous: object) -> None:
        row = cast(Any, current).row()
        if row < 0:
            return
        path = self.queue_model.item(row, 0).data(Qt.ItemDataRole.UserRole)
        state = self._events_by_path.get(str(path))
        if state is not None:
            self._render_detail(state)
        self._set_controls(self._controls_mode)

    def _render_detail(self, state: dict[str, Any]) -> None:
        path = str(state.get("path", ""))
        self.detail_title.setText(Path(path).name if path else "Decision details")
        artists = "\n".join(
            song_artist_note(plan)
            for row in state.get("song_artists") or ()
            if (plan := recorded_artist_plan(row)) is not None
        )
        self.song_artists.setPlainText(artists)
        self.song_artists.setVisible(bool(artists))
        raw_current = state.get("current")
        raw_proposed = state.get("proposed")
        current: dict[str, Any] = raw_current if isinstance(raw_current, dict) else {}
        proposed: dict[str, Any] = raw_proposed if isinstance(raw_proposed, dict) else {}
        decision_state = str(state.get("decision_state", state.get("state", "proposed")))
        if decision_state in {"approved", "applied", "completed"}:
            visual_state = "approved"
        elif decision_state == "undone":
            visual_state = "undone"
        else:
            visual_state = "proposed"
        for _label, key in _FIELDS:
            current_value = current.get(key)
            proposed_value = proposed.get(key)
            self._current_labels[key].setText(self._display_value(current_value))
            self._chosen_labels[key].setText(self._display_value(proposed_value))
            self._chosen_labels[key].setProperty("decisionState", visual_state)
            style = self._chosen_labels[key].style()
            style.unpolish(self._chosen_labels[key])
            style.polish(self._chosen_labels[key])
        provider = str(state.get("provider", ""))
        reason = display_status(str(state.get("reason", "")))
        review = state.get("release_position_review")
        warning = str(review.get("message", "")) if isinstance(review, dict) else ""
        positions = review.get("positions") if isinstance(review, dict) else None
        short_warning = (
            "Numbering unverified: track "
            f"{positions.get('track_number') or '?'}/{positions.get('track_total') or '?'}, disc "
            f"{positions.get('disc_number') or '?'}/{positions.get('disc_total') or '?'}. "
            "Verify against the exact-release tracklist."
            if isinstance(positions, dict)
            else warning
        )
        evidence = " · ".join(value for value in (provider, reason) if value)
        plex_warning = str(state.get("plex_review_message", ""))
        visible_warnings = [short_warning] if short_warning else []
        # 0.7.65: an approved album change that was not written names what was kept.
        deferred_warning = (
            str(state.get("album_deferred_message") or "") if state.get("album_deferred") else ""
        )
        if deferred_warning:
            visible_warnings.insert(0, "Album change deferred · its cover could not be fetched.")
        # 0.7.72: the whole track waits for a reviewer's cover (its best cover is a store
        # graphic); nothing was written.
        store_graphic_warning = str(state.get("store_graphic_hold_message") or "")
        if store_graphic_warning:
            visible_warnings.insert(
                0, "Whole track held · its best cover is a store graphic; choose a cover."
            )
        if plex_warning:
            visible_warnings.append("File changes committed · verify remaining Plex differences.")
        if held := state.get("path_change_hold"):
            visible_warnings.insert(0, str(held))
        pending = state.get("companion_review")
        paths = ""
        if isinstance(pending, dict):
            paths = "\n".join(
                [
                    f"{path} → {pending['target_path']}",
                    *(
                        f"{'Copy' if move.get('copy') else 'Move'} "
                        f"{move['source']['path']} → {move['target_path']}"
                        for move in pending["companions"]
                    ),
                ]
            )
        self.companion_paths.setVisible(bool(paths))
        self.activity_feed.setVisible(not paths)
        if paths:
            self.companion_paths.setPlainText(paths)
        self.detail_evidence.setText("\n".join(visible_warnings) or evidence)
        self.detail_evidence.setToolTip(
            "\n".join(
                value
                for value in (
                    evidence,
                    str(held or ""),
                    paths,
                    warning,
                    plex_warning,
                    deferred_warning,
                    store_graphic_warning,
                )
                if value
            )
        )

    @staticmethod
    def _display_value(value: object) -> str:
        if value in (None, "", []):
            return "—"
        if isinstance(value, dict):
            dimensions = value.get("dimensions")
            label = value.get("label") or value.get("provider") or "Selected cover"
            return f"{label} · {dimensions}" if dimensions else str(label)
        return str(value)

    @staticmethod
    def _queue_words(kind: str, event: dict[str, Any]) -> tuple[str, str, str]:
        if kind == "preparation_progress":
            stage = str(event.get("pipeline_stage", "Preparing"))
            return stage, "Provider work remains active", "Running"
        if kind == "track_started":
            return "Researching", "Gathering evidence", "Running"
        if kind == "decision_proposed":
            return "Choosing", "Best candidate proposed", "Proposed"
        if kind == "provider_retry_started":
            return "Provider Retry", "Retrying temporary provider failure", "Running"
        if kind == "decision_approved":
            return "Approved", "Best candidate selected", "Approved"
        if kind == "artwork_selected":
            return "Artwork", "Best safe cover selected", "Approved"
        if kind in {"artwork_applied", "metadata_applied", "filename_applied"}:
            return "Applying", "Verified write committed", "Applied"
        if kind == "album_change_deferred":
            # 0.7.65: the approved album was not written because its cover failed.
            return "Album Deferred", "Album change not written · cover unavailable", "Attention"
        if kind == "artwork_embedded_on_hold":
            # 0.7.65 (C8): the track stays held; only its reviewed cover was written.
            return "Cover Only", "Reviewed cover embedded · tags kept, track held", ""
        if kind == "artwork_store_graphic":
            # 0.7.71/0.7.72: what the store-graphic setting did with a pre-1970 single's cover.
            return _STORE_GRAPHIC_WORDS.get(
                str(event.get("action", "")), ("Artwork", "Store graphic · not embedded", "")
            )
        if kind == "track_completed":
            if event.get("companion_review"):
                return "Path review", "Confirm new paths in Full Auto", "Attention"
            if event.get("cue_sheet_hold"):
                return "Path review", "Path kept for a cue sheet", "Attention"
            if event.get("album_deferred"):
                return "Album Deferred", "Album change not written · cover unavailable", "Attention"
            if event.get("plex_review_required"):
                return "Plex Review", "File changes committed · Plex needs review", "Attention"
            if event.get("release_position_review_required"):
                return "Numbering Review", "Album changed · verify retained numbering", "Attention"
            outcome = str(event.get("outcome", ""))
            return {
                "provider_retry_queued": (
                    "Provider Retry",
                    "Temporary provider failure retained for retry",
                    "Retry Queued",
                ),
                "manual_release_review": (
                    "Release Review",
                    "Identity retained; release needs review",
                    "Manual Review",
                ),
                "unresolved_after_complete_research": (
                    "Research Complete",
                    "No supported identity after all sources",
                    "Unresolved",
                ),
                "source_recovery_required": (
                    "Source Recovery",
                    "Unreadable source preserved for explicit recovery",
                    "Attention",
                ),
                "recovery_capacity_required": (
                    "Recovery Capacity",
                    "Write stopped before mutation; clear reviewed recovery files",
                    "Attention",
                ),
                "no_changes": ("Complete", "No managed media changes", "No Changes"),
                "no_changes_plex_synchronized": (
                    "Complete",
                    "No media changes · Plex synchronized",
                    "Completed",
                ),
                "no_changes_plex_partially_synchronized": (
                    "Plex Review",
                    "Plex partly synchronized · review remaining differences",
                    "Attention",
                ),
                _STORE_GRAPHIC_HELD: _STORE_GRAPHIC_WORDS["held"],
            }.get(outcome, ("Complete", "Automatic decision complete", "Completed"))
        if kind == "track_deferred":
            outcome = str(event.get("outcome", ""))
            return {
                "provider_retry_queued": (
                    "Provider Retry",
                    "Temporary provider failure retained for retry",
                    "Retry Queued",
                ),
                "manual_release_review": (
                    "Release Review",
                    "Identity retained; release needs review",
                    "Manual Review",
                ),
                "unresolved_after_complete_research": (
                    "Research Complete",
                    "No supported identity after all sources",
                    "Unresolved",
                ),
                "source_recovery_required": (
                    "Source Recovery",
                    "Unreadable source preserved for explicit recovery",
                    "Attention",
                ),
                "recovery_capacity_required": (
                    "Recovery Capacity",
                    "Write stopped before mutation; clear reviewed recovery files",
                    "Attention",
                ),
                # 0.7.56: the rehearsed tag write would be refused; nothing was written.
                "write_refused": (
                    "Write Refused",
                    "Rehearsal: the writer would refuse this write; file unchanged",
                    "Attention",
                ),
                # 0.7.72: the whole track waits for a reviewer's cover; nothing was written.
                _STORE_GRAPHIC_HELD: _STORE_GRAPHIC_WORDS["held"],
                "no_changes": ("Complete", "No managed media changes", "No Changes"),
            }.get(outcome, ("Complete", "No automatic write", "Completed"))
        if kind == "track_failed":
            return "Attention", str(event.get("error", "Failed safely")), "Attention"
        return "", "", ""

    def _set_controls(self, mode: str) -> None:
        self._controls_mode = mode
        active = mode in {"running", "pausing", "stopping"}
        paused = mode in {"paused", "server_paused"}
        selected = self.selected_event() or {}
        has_write = (
            bool(selected.get("metadata_operation_id"))
            or bool(selected.get("filename_operation_id"))
            or bool(selected.get("artwork_operation_ids"))
        )
        self.pause_button.setEnabled(mode == "running")
        self.rewind_button.setEnabled(paused and self.queue_table.currentIndex().row() > 0)
        self.undo_button.setEnabled(paused and has_write)
        self.album_undo_button.setVisible(mode == "finished" and bool(self._album_undo_by_path))
        self.album_undo_button.setEnabled(
            mode == "finished" and str(selected.get("path", "")) in self._album_undo_by_path
        )
        self.continue_button.setEnabled(paused)
        self.cancel_button.setEnabled(active or paused)
        cancel_detail = (
            "End the paused Full Auto run and forget the tracks left. Completed writes remain "
            "undoable. It asks first."
            if mode in {"server_paused", "paused"}
            else "Finish the current track and forget the tracks not started; completed writes "
            "stay, with their Undo. It asks first."
        )
        self.cancel_button.setToolTip(cancel_detail)
        self.cancel_button.setAccessibleName("Cancel: Full Auto")
        self.cancel_button.setAccessibleDescription(cancel_detail)
        self.setup_button.setVisible(mode == "blocked" and self._setup_available)

    def _set_state(self, text: str, state: str) -> None:
        self.state_badge.setText(text)
        self.state_badge.setProperty("state", state)
        self.state_badge.setAccessibleDescription(f"Full Auto Process is {text.lower()}.")
        style = self.state_badge.style()
        style.unpolish(self.state_badge)
        style.polish(self.state_badge)

    def _select_row(self, row: int) -> None:
        if row < 0 or row >= self.queue_model.rowCount():
            return
        index = self.queue_model.index(row, 0)
        self.queue_table.selectionModel().setCurrentIndex(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        self.queue_table.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)

    def _append_activity(self, message: str) -> None:
        clean = " ".join(message.split())
        if not clean:
            return
        self.activity_feed.addItem(clean)
        while self.activity_feed.count() > 60:
            self.activity_feed.takeItem(0)
        self.activity_feed.scrollToBottom()


# 0.7.72: the outcome of a track held whole for a reviewer's cover (a store graphic).
_STORE_GRAPHIC_HELD = "store_graphic_cover_held"
# 0.7.71/0.7.72: the queue words of each store-graphic action (event artwork_store_graphic).
_STORE_GRAPHIC_WORDS: dict[str, tuple[str, str, str]] = {
    "held": (
        "Cover Held",
        "Store graphic · whole track held for a reviewer's cover, nothing written",
        "Attention",
    ),
    "cover_held": ("Cover Held", "Store graphic · tags written, cover held for review", ""),
    "kept_current": ("Artwork", "Store graphic · current cover kept", ""),
    "kept_reviewed": ("Artwork", "Store graphic · the reviewer's cover kept", ""),
    "not_embedded": ("Artwork", "Store graphic · not embedded", ""),
}


def _compact_duration(seconds: float) -> str:
    bounded = max(0, round(seconds))
    hours, remainder = divmod(bounded, 3600)
    minutes, remaining_seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02}m"
    if minutes:
        return f"{minutes}m {remaining_seconds:02}s"
    return f"{remaining_seconds}s"
