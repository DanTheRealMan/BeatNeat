"""Duplicates > More > Past removals to review (0.8.36 part DQ).

The reviewed list of the re-audit's swap proposals (``library.duplicates.reaudit.*``): the past
duplicate removals compared again with the corrected ranking and proof. All reads and writes run
off the GUI thread (a ``TaskRunner``):

* **Find swaps** re-audits every past removal and records each swap as a proposal
  (``library.duplicates.reaudit.propose``; the database only, Cancel ends between pages);
* the filter lists the proposals waiting for review, approved, rejected, carried out, or all
  (``.proposals``), each with the copies kept and removed and their quality;
* **Approve** / **Reject** decide the selected proposals (``.decide``; the database only);
* **Carry out approved…** previews the approved swaps
  (``.preview`` with ``approved``), asks once (the structured confirmation) and carries them out
  (``.execute``); Cancel ends between swaps.

0.8.61: Cancel (it asks first) instead of Stop. Each page is one complete step: Cancel ends
Find swaps at the next page, and a new Find swaps goes on with what is left.

0.8.62: carrying out swaps is a job of the window (``ui/dialog_write_job``, key
``duplicate_swaps``) with the shared Pause, Continue and Cancel and "X of Y swaps done · N%":

* **Pause** ends it after the current swap (every swap started is finished: its copy restored,
  fingerprinted, the copies it replaces removed and repaired); the swaps not started are kept on
  disk, so it stays paused when this list or BeatNeat closes;
* **Continue** opens this list, previews the swaps left again (those still waiting) and asks for
  the confirmation again (declining keeps it paused);
* **Cancel** (it asks first) ends it after the current swap and forgets the swaps not started;
  the swaps carried out stay carried out, with their Undo.

Closing the window hides nothing that runs: a running step goes on; the main window's close
ends Find swaps at its next page and pauses a carry-out after its current swap (``shutdown``).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, Final

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.duplicate_patterns import PAST_PATTERNS
from beatneat.application.job_checkpoints import JobCheckpoint
from beatneat.automation.duplicate_reaudit import (
    MAX_EXECUTE_ITEMS,
    MAX_LIMIT,
    SAMPLE_STATES,
    SAMPLE_VERDICTS,
)
from beatneat.messages import load_catalog, using_catalog, viewing_draft
from beatneat.ui import duplicate_swaps_flow as flow
from beatneat.ui import review_messages as msg
from beatneat.ui.dialog_write_job import DialogWriteJob, duplicate_swaps_job
from beatneat.ui.duplicate_patterns_view import pattern_text
from beatneat.ui.job_choices import confirm_cancel
from beatneat.ui.page_controls import PageControls
from beatneat.ui.playlist_file_confirmation import choose_playlist_removal
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_fit import TableFit
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    attach_empty_state,
    fit_table_contents,
)
from beatneat.ui.write_confirmation import confirm_write

PAGE: Final = 250
WAITING: Final = ("proposed", "approved", "failed")


class _ProposalCell(QTableWidgetItem):
    """Keep the same sort order for saved columns, selection and playback samples."""

    def __init__(self, text: str, key: str) -> None:
        super().__init__(text)
        self._key = QTableWidgetItem(key)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        return self._key < (other._key if isinstance(other, _ProposalCell) else other)


def _reason(identity: str, label: str) -> str:
    extra = {
        "repairable_bitrate": msg.DUP_SWAPS_REPAIRABLE,
        "unclassified": msg.DUP_SWAPS_UNCLASSIFIED,
        "different_recording": msg.DUP_SWAPS_DIFFERENT,
    }.get(identity)
    if extra is not None and label == extra.text:
        return extra()
    return pattern_text(identity, label, "")[0]


class DuplicateSwapsDialog(QDialog):
    """The reviewed list and its actions (see the module)."""

    pending_count_changed = Signal(int)

    def __init__(
        self, window: Any, parent: QWidget | None = None, *, embedded: bool = False
    ) -> None:
        super().__init__(parent if parent is not None else window)
        self._window = window
        self._embedded = embedded
        self._limit = PAGE
        self._offset = 0
        self._matching = 0
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.setObjectName("duplicateSwapsDialog")
        self.setWindowTitle(msg.DUP_SWAPS_TITLE())
        self.setAccessibleName(msg.DUP_SWAPS_TITLE())
        self.resize(1080, 600)
        self._proposals: list[dict[str, Any]] = []
        self._service: Any = None
        self._stop = threading.Event()
        self._closed = False
        # 0.8.62: carrying out swaps is the window's job (paused work kept on disk); a window
        # without the shell's (an embedder) gets one of its own.
        shell = getattr(window, "shell", None)
        writes = getattr(shell, "duplicate_swaps_job", None)
        self._writes: DialogWriteJob = (
            writes
            if isinstance(writes, DialogWriteJob)
            else duplicate_swaps_job(window, lambda saved: self.continue_swaps(saved))
        )
        self._continuing: JobCheckpoint | None = None
        self._pending_continue: JobCheckpoint | None = None
        # The running carry-out's copies to restore by swap, and those restored so far (its
        # progress counts the swaps whose copies are all back).
        self._restore_paths: dict[str, tuple[str, ...]] = {}
        self._restored: set[str] = set()
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        self._runner.busy_changed.connect(lambda _busy: self._update_buttons())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        heading = QLabel(msg.DUP_SWAPS_TITLE())
        heading.setObjectName("duplicateSwapsTitle")
        heading.setProperty("typeStyle", "title")
        if not embedded:
            layout.addWidget(heading)
        else:
            heading.hide()
        intro = QLabel(msg.DUP_SWAPS_INTRO() if embedded else msg.DUP_PAST_INTRO())
        intro.setObjectName("duplicateSwapsIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        filters = QHBoxLayout()
        label = QLabel(msg.DUP_SWAPS_SHOW())
        filters.addWidget(label)
        self.filter = QComboBox()
        self.filter.setObjectName("duplicateSwapsFilterComboBox")
        self.filter.setAccessibleName(msg.DUP_SWAPS_FILTER())
        for text, states in flow.filters():
            self.filter.addItem(text, list(states))
        label.setBuddy(self.filter)
        filters.addWidget(self.filter)
        self.verdict_filter = QComboBox()
        self.verdict_filter.setObjectName("duplicateSwapsVerdictFilter")
        self.verdict_filter.setAccessibleName(msg.DUP_SWAPS_VERDICT())
        self.verdict_filter.addItem(msg.DUP_SWAPS_ALL(), ())
        self.verdict_filter.addItem(msg.DUP_SWAPS_BETTER(), ("swap", "album_swap"))
        self.verdict_filter.addItem(msg.DUP_SWAPS_BOTH(), ("restore_keep_both",))
        self.verdict_filter.addItem(msg.DUP_SWAPS_RECORDING(), ("different_recording",))
        self.reason_filter = QComboBox()
        self.reason_filter.setObjectName("duplicateSwapsReasonFilter")
        self.reason_filter.setAccessibleName(msg.DUP_SWAPS_BY_REASON())
        self.reason_filter.addItem(msg.DUP_SWAPS_REASONS(), "")
        if embedded:
            self.filter.insertItem(0, msg.DUP_SWAPS_WAITING(), ["proposed", "approved", "failed"])
            self.filter.setCurrentIndex(0)
            filters.addWidget(self.verdict_filter)
            filters.addWidget(self.reason_filter)
        else:
            self.verdict_filter.hide()
            self.reason_filter.hide()
        filters.addStretch(1)
        layout.addLayout(filters)
        pattern_actions = QHBoxLayout()
        self.play_samples_button = self._button(
            msg.DUP_SWAPS_SAMPLES(),
            "duplicateSwapsPlaySamples",
            "quiet",
            msg.DUP_SWAPS_SAMPLES_TIP(),
        )
        self.stop_samples_button = self._button(
            msg.DUP_SWAPS_STOP(), "duplicateSwapsStopSamples", "quiet", msg.DUP_SWAPS_STOP_TIP()
        )
        self.play_samples_button.clicked.connect(self.play_samples)
        self.stop_samples_button.clicked.connect(lambda: self._window._desktop_playback().stop())
        self.play_samples_button.setVisible(embedded)
        self.stop_samples_button.setVisible(embedded)
        self.stop_samples_button.setEnabled(False)
        self._sample_status_hooked = False
        pattern_actions.addWidget(self.play_samples_button)
        pattern_actions.addWidget(self.stop_samples_button)
        self.pilot = QCheckBox()
        self.pilot.setObjectName("duplicateSwapsPilot")
        self.pilot.setChecked(True)
        self.pilot.toggled.connect(lambda _checked: self._update_buttons())
        self.pattern_apply_button = self._button(
            msg.DUP_SWAPS_PATTERN(),
            "duplicateSwapsPatternApply",
            "write",
            msg.DUP_SWAPS_PATTERN_TIP(),
        )
        self.pattern_apply_button.clicked.connect(self.carry_out_pattern)
        pattern_actions.addStretch(1)
        pattern_actions.addWidget(self.pilot)
        pattern_actions.addWidget(self.pattern_apply_button)
        layout.addLayout(pattern_actions)
        self.table = QTableWidget(0, len(flow.HEADERS))
        self.table.setObjectName("duplicateSwapsTable")
        self.table.setAccessibleName(msg.DUP_SWAPS_PROPOSALS())
        self.table.setHorizontalHeaderLabels(flow.headers())
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        factory = getattr(window, "_session_factory", None)
        self._layout_state = (
            PersistentTableBehavior(
                self.table,
                factory,
                table_id="duplicate-swap-proposals",
                default_widths=(140, 155, 185, 220, 200),
                default_sort_column=-1,
                stretch_last=not embedded,
                fit=TableFit(
                    elastic=dict.fromkeys(range(len(flow.HEADERS)), 1.0),
                    weights=dict.fromkeys(range(len(flow.HEADERS)), 1.0),
                )
                if embedded
                else None,
                remember_order=True,
                column_ids=("state", "swap", "keep", "remove", "why"),
                default_page_size=PAGE,
            )
            if factory is not None
            else None
        )
        self._limit = (self._layout_state.page_size if self._layout_state else None) or PAGE
        layout.addWidget(self.table, 1)
        self.pager = PageControls()
        self.pager.page_requested.connect(self._show_page)
        self.pager.page_size_changed.connect(self._change_page_size)
        layout.addWidget(self.pager)
        # 0.8.37 (part LE, design decision 5A): an empty list says so, centred in it, with the
        # next step; nothing is said while the first list is still being read.
        self._listed = False
        self.empty_state = attach_empty_state(
            self.table,
            self._empty_text,
            action_text=msg.DUP_SWAPS_FIND(),
            action=self.find_swaps,
        )
        self.status = QLabel(msg.DUP_SWAPS_READ())
        self.status.setObjectName("duplicateSwapsStatusLabel")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        # 0.8.62: carrying out's shared Pause, Continue and Cancel, and its progress line.
        self.swap_controls = self._writes.bar(self, "duplicateSwapsCarry")
        layout.addWidget(self.swap_controls)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.find_button = self._button(
            msg.DUP_SWAPS_FIND(),
            "duplicateSwapsFindButton",
            "quiet",
            msg.DUP_SWAPS_FIND_TIP(),
        )
        self.find_button.clicked.connect(self.find_swaps)
        buttons.addWidget(self.find_button)
        if embedded:
            self.find_button.setText(msg.DUP_SWAPS_COMPARE())
        buttons.addStretch(1)
        self.cancel_button = self._button(
            msg.DUP_SWAPS_CANCEL(),
            "duplicateSwapsCancelButton",
            "quiet",
            msg.DUP_SWAPS_CANCEL_TIP(),
        )
        self.cancel_button.clicked.connect(self._request_cancel)
        buttons.addWidget(self.cancel_button)
        self.reject_button = self._button(
            msg.DUP_SWAPS_REJECT(),
            "duplicateSwapsRejectButton",
            "quiet",
            msg.DUP_SWAPS_REJECT_TIP(),
        )
        self.reject_button.clicked.connect(lambda: self.decide("reject"))
        buttons.addWidget(self.reject_button)
        self.approve_button = self._button(
            msg.DUP_SWAPS_APPROVE(),
            "duplicateSwapsApproveButton",
            "primary",
            msg.DUP_SWAPS_APPROVE_TIP(),
        )
        self.approve_button.clicked.connect(lambda: self.decide("approve"))
        buttons.addWidget(self.approve_button)
        self.apply_button = self._button(
            msg.DUP_SWAPS_CARRY(),
            "duplicateSwapsApplyButton",
            "write",
            msg.DUP_SWAPS_CARRY_TIP(),
        )
        self.apply_button.clicked.connect(self.carry_out)
        buttons.addWidget(self.apply_button)
        close = self._button(
            msg.DUP_SWAPS_CLOSE(), "duplicateSwapsCloseButton", "quiet", msg.DUP_SWAPS_CLOSE_TIP()
        )
        if embedded:
            close.hide()
        else:
            close.clicked.connect(self.accept)
            buttons.addWidget(close)
        layout.addLayout(buttons)
        self.filter.currentIndexChanged.connect(self._reset_filter)
        self.verdict_filter.currentIndexChanged.connect(self._reset_filter)
        self.reason_filter.currentIndexChanged.connect(self._reset_filter)
        self._update_buttons()

    @staticmethod
    def _button(text: str, name: str, kind: str, tooltip: str) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setProperty("kind", kind)
        button.setToolTip(tooltip)
        button.setAccessibleName(text.rstrip("…"))
        return button

    # -- the service -----------------------------------------------------------------------------

    def _automation(self) -> Any:
        if self._service is None:
            self._service = self._window._create_ui_automation_service()
        return self._service

    def _close_service(self) -> None:
        service, self._service = self._service, None
        close = getattr(service, "close", None)
        if callable(close):
            close()

    def _start(self, phase: str, work: Callable[[Callable[..., None]], object]) -> bool:
        if self._closed:
            return False
        if self._runner.busy:
            self.status.setText(msg.DUP_SWAPS_WAIT())
            return False
        self._stop.clear()
        started = self._runner.start(phase, work)
        self._update_buttons()
        return started

    def _refused(self) -> bool:
        controller = getattr(self._window, "writer_lease_controller", None)
        return controller is not None and bool(
            controller.change_refused(self.status.setText, action="change past removals", ask=True)
        )

    # -- reading ---------------------------------------------------------------------------------

    def _reset_filter(self, _index: int) -> None:
        self._offset = 0
        self._matching = 0
        self.refresh()

    def _show_page(self, page: int) -> None:
        self._offset = page * self._limit
        self.refresh()

    def _change_page_size(self, size: int) -> None:
        self._limit = size
        if self._layout_state is not None:
            self._layout_state.set_page_size(size)
        self._show_page(0)

    def refresh(self) -> None:
        """List the proposals of the chosen filter."""

        states = list(self.filter.currentData() or [])
        verdicts = list(self.verdict_filter.currentData() or [])
        pattern = self.reason_filter.currentData() or None
        offset, limit = self._offset, self._limit
        service = self._automation()
        self.status.setText(msg.DUP_SWAPS_READ())
        self._start(
            "list",
            lambda _progress: service.duplicates_reaudit_proposals(
                states=states or None,
                verdicts=verdicts or None,
                pattern=pattern,
                limit=limit,
                offset=offset,
            ),
        )

    def _empty_text(self) -> str:
        return flow.empty_for_states(self.filter.currentData() or ()) if self._listed else ""

    def show_proposals(self, proposals: list[dict[str, Any]]) -> None:
        # The user's selection stays when its proposals are still listed; else none is selected.
        chosen = {str(item.get("key")) for item in self.selected_proposals()}
        self._proposals = proposals
        self._listed = True
        self.table.setSortingEnabled(False)
        self.table.clearSelection()
        self.table.setRowCount(len(proposals))
        one_step = self._one_confirmation()
        to_recovery = one_step and all(proposal.get("state") in WAITING for proposal in proposals)
        if (destination_header := self.table.horizontalHeaderItem(3)) is not None:
            destination_header.setText(
                msg.DUP_PAST_RECOVERY() if to_recovery else msg.DUP_PAST_REMOVE()
            )
        for row, proposal in enumerate(proposals):
            tooltip = flow.row_tooltip(
                proposal, recovery_folder=one_step and proposal.get("state") in WAITING
            )
            displayed = flow.row_words(proposal)
            if viewing_draft():
                with using_catalog(load_catalog("en")):
                    keys = flow.row_words(proposal)
            else:
                keys = displayed
            for column, text in enumerate(displayed):
                cell = (
                    _ProposalCell(text, keys[column]) if viewing_draft() else QTableWidgetItem(text)
                )
                cell.setToolTip(tooltip)
                cell.setData(Qt.ItemDataRole.UserRole, row)
                self.table.setItem(row, column, cell)
        if self._layout_state is not None:
            self.table.setSortingEnabled(True)
        if self._embedded and self._layout_state is None:
            self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        elif not self._embedded:
            fit_table_contents(self.table)
        selection = self.table.selectionModel()
        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        for row in range(len(proposals)):
            index = self.table.model().index(row, 0)
            source_row = index.data(Qt.ItemDataRole.UserRole)
            if str(proposals[source_row].get("key")) in chosen:
                selection.select(index, flags)
        # An empty list read again (or another filter's) changes no row: say it again.
        self.empty_state.refresh()
        self._update_buttons()

    def selected_proposals(self) -> list[dict[str, Any]]:
        rows = {
            index.data(Qt.ItemDataRole.UserRole)
            for index in self.table.selectionModel().selectedRows()
        }
        return [self._proposals[row] for row in sorted(rows) if 0 <= row < len(self._proposals)]

    def _sample_keys(self) -> list[str]:
        return [
            item["key"]
            for item in self._proposals
            if isinstance(item.get("key"), str)
            and item.get("state") in SAMPLE_STATES
            and item.get("verdict") in SAMPLE_VERDICTS
        ][:5]

    def play_samples(self) -> None:
        keys = self._sample_keys()
        if self._runner.busy:
            self.status.setText(msg.DUP_SWAPS_WAIT())
            return
        if not keys:
            self.status.setText(msg.DUP_SWAPS_SELECT())
            return
        player = self._window._desktop_playback()
        if not self._sample_status_hooked:
            player.status_changed.connect(self._sample_status)
            self._sample_status_hooked = True
        self._window._playback_surface = "past_removals"

        def play(key: str, preferred: bool, cancelled: Callable[[], bool]) -> None:
            if not cancelled():
                self._automation().play_duplicate_swap_sample(
                    key, preferred=preferred, is_cancelled=cancelled
                )

        player.play_swap_samples(keys, play)

    def _sample_status(self, message: str, active: bool) -> None:
        here = getattr(self._window, "_playback_surface", None) == "past_removals"
        self.stop_samples_button.setEnabled(active and here)
        if here and not self._runner.busy:
            self.status.setText(message)

    # -- the actions -----------------------------------------------------------------------------

    def find_swaps(self) -> None:
        if self._refused():
            return
        service = self._automation()
        stop = self._stop

        def work(progress: Callable[..., None]) -> object:
            return service.propose_duplicates_reaudit(
                is_cancelled=stop.is_set,
                progress=lambda done, total, text: progress(done, total, text),
            )

        self.status.setText(msg.DUP_SWAPS_COMPARING())
        self._start("propose", work)

    def decide(self, decision: str) -> None:
        keys = [str(item["key"]) for item in self.selected_proposals() if item.get("key")]
        if not keys or self._refused():
            if not keys:
                self.status.setText(msg.DUP_SWAPS_SELECT_FIRST())
            return
        service = self._automation()
        self._start(
            "decide",
            lambda _progress: service.decide_duplicates_reaudit(keys=keys, decision=decision),
        )

    def _one_confirmation(self) -> bool:
        return bool(self._embedded and self._window._user_settings.duplicate_reaudit_confirm_review)

    def _managed_recovery(self) -> bool:
        if self._window._user_settings.local_removal_destination == "managed_recovery":
            return True
        self.status.setText(msg.DUP_SWAPS_CHOOSE())
        return False

    def _pilot_size(self) -> int:
        return int(self._window._user_settings.duplicate_copies_pattern_pilot_groups)

    def _pattern_states(self) -> list[str]:
        shown = self.filter.currentData()
        return [state for state in WAITING if not shown or state in shown]

    def carry_out_pattern(self) -> None:
        from beatneat.ui.job_choices import guard_start

        if not guard_start(self, self._writes.job):
            return
        self._continuing = None
        pattern = self.reason_filter.currentData()
        states = self._pattern_states()
        if (
            not pattern
            or not states
            or not self._one_confirmation()
            or self._refused()
            or not self._managed_recovery()
        ):
            return
        verdicts = list(self.verdict_filter.currentData() or [])
        pilot = self.pilot.isChecked()
        limit = self._pilot_size() if pilot else MAX_EXECUTE_ITEMS
        # Render before dispatch. Worker threads do not inherit the viewer's catalog.
        batch_limit = msg.DUP_SWAPS_LIMIT(limit=limit)
        no_matches = msg.DUP_SWAPS_NO_WAITING()
        service = self._automation()

        stop = self._stop

        def work(progress: Callable[..., None]) -> object:
            listing = service.duplicates_reaudit_proposals(
                states=states,
                verdicts=verdicts or None,
                pattern=pattern,
                limit=limit,
                offset=0,
            )
            if not pilot and int(listing["total"]) > limit:
                raise ValueError(batch_limit)
            keys = [str(item["key"]) for item in listing["proposals"]]
            if not keys:
                raise ValueError(no_matches)
            return service.preview_duplicates_reaudit(
                group_keys=keys, progress=progress, is_cancelled=stop.is_set
            )

        self.status.setText(msg.DUP_SWAPS_CHECK_PATTERN())
        self._start("preview_confirmed", work)

    def carry_out(self) -> None:
        from beatneat.ui.job_choices import guard_start

        # 0.8.62: paused swaps ask first: Continue from where they paused, or Start over.
        if not guard_start(self, self._writes.job) or self._refused():
            return
        self._continuing = None
        service = self._automation()
        if self._one_confirmation():
            if not self._managed_recovery():
                return
            keys = [
                str(item["key"])
                for item in self.selected_proposals()
                if item.get("state") in WAITING
            ]
            if not keys:
                return
            self.status.setText(msg.DUP_SWAPS_CHECK_SELECTED())
            self._start(
                "preview_confirmed",
                lambda progress: service.preview_duplicates_reaudit(
                    group_keys=keys, progress=progress, is_cancelled=self._stop.is_set
                ),
            )
            return
        self.status.setText(msg.DUP_SWAPS_CHECK_APPROVED())
        self._start(
            "preview",
            lambda progress: service.preview_duplicates_reaudit(
                approved=True, progress=progress, is_cancelled=self._stop.is_set
            ),
        )

    def continue_swaps(self, saved: JobCheckpoint) -> bool:
        """0.8.62: Continue of paused swaps: the swaps not started that still wait are
        previewed again and the carry-out asks for the confirmation again (declining keeps it
        paused). False: nothing started yet (it starts once confirmed)."""

        if self._closed or self._refused():
            return False
        if self._runner.busy:
            # Opening the list reads it first; the swaps left are checked once it is read.
            self._pending_continue = saved
            return False
        review = bool(saved.details.get("confirm_review"))
        if review and not self._managed_recovery():
            return False
        wanted = list(saved.remaining)
        states = list(WAITING) if review else ["approved"]
        service = self._automation()
        stop = self._stop

        def work(progress: Callable[..., None]) -> object:
            waiting: set[str] = set()
            offset: int | None = 0
            while offset is not None:
                page = service.duplicates_reaudit_proposals(
                    states=states, limit=MAX_LIMIT, offset=offset
                )
                waiting.update(str(item.get("key")) for item in page.get("proposals") or [])
                following = page.get("next_offset")
                offset = following if isinstance(following, int) and following > offset else None
            keys = [key for key in wanted if key in waiting]
            if not keys:
                return {"group_keys": []}
            preview = service.preview_duplicates_reaudit(
                group_keys=keys,
                approved=not review,
                progress=progress,
                is_cancelled=stop.is_set,
            )
            return {**preview, "group_keys": preview.get("group_keys") or keys}

        self._continuing = saved
        self.status.setText(msg.DUP_SWAPS_CONTINUING(n=saved.left))
        if not self._start("preview_confirmed" if review else "preview", work):
            self._continuing = None
        return False

    def _hold_continuing(self, words: str) -> None:
        saved, self._continuing = self._continuing, None
        if saved is not None:
            self._writes.durable.hold(saved)
            self.status.setText(msg.DUP_SWAPS_HOLD(words=words, n=saved.left))

    def confirm_preview(
        self,
        preview: dict[str, Any],
        *,
        write_blocker: Callable[[], str | None] = lambda: None,
        confirm_review: bool = False,
    ) -> bool:
        if self._closed or self._runner.busy or self._refused():
            return False
        if reason := write_blocker():
            self.status.setText(reason)
            return False
        confirmation = preview.get("confirmation_id")
        keys = list(preview.get("group_keys") or [])
        if preview.get("playlist_choice_required") and keys:
            choice = choose_playlist_removal(self, preview.get("affected_playlist_paths", ()))
            if choice is None or self._closed or self._refused():
                return False
            service = self._automation()
            self.status.setText(msg.DUP_SWAPS_CHECKING())
            return self._start(
                "preview_confirmed" if confirm_review else "preview",
                lambda _progress: service.preview_duplicates_reaudit(
                    group_keys=keys, approved=not confirm_review, playlist_removal_choice=choice
                ),
            )
        if not confirmation or not keys:
            self.status.setText(msg.DUP_SWAPS_NONE())
            if self._continuing is not None:
                # 0.8.62: none of the swaps a Pause left still waits: nothing is left.
                self._continuing = None
                self._writes.durable.finished()
                self._writes.job.forget()
            return False
        if not confirm_write(self, flow.confirmation(preview, confirm_review=confirm_review)):
            self.status.setText(msg.DUP_SWAPS_CANCELLED())
            self._hold_continuing(msg.DUP_SWAPS_NOT_CONFIRMED())
            return False
        if self._refused():
            self._hold_continuing(msg.DUP_SWAPS_NOT_STARTED())
            return False
        if reason := write_blocker():
            self.status.setText(reason)
            self._hold_continuing(reason)
            return False
        service = self._automation()
        writes = self._writes
        carried = self._continuing is not None
        self._continuing = None
        scope = [str(key) for key in keys]

        def work(progress: Callable[..., None]) -> object:
            permission = preview.get("playlist_exception_confirmation_id")
            result = service.execute_duplicates_reaudit(
                confirmation_id=str(confirmation),
                group_keys=keys,
                approved=not confirm_review,
                playlist_removal_choice=preview.get("playlist_removal_choice"),
                **({"playlist_exception_confirmation_id": permission} if permission else {}),
                **({"confirm_review": True} if confirm_review else {}),
                is_cancelled=writes.stop.is_set,
                progress=lambda done, total, text: progress(done, total, text),
            )
            if self._closed and isinstance(result, dict):
                # 0.8.62: the window closed meanwhile (its close paused the swaps): the exact
                # swaps left replace what the close kept.
                writes.keep_from_worker(
                    _swaps_left(scope, result), cancelled=writes.job.cancel_requested
                )
            return result

        self.status.setText(msg.DUP_SWAPS_SWAPPING(n=len(keys)))
        self._restore_paths = {
            str(item.get("key")): tuple(
                str(copy.get("path")).casefold()
                for copy in item.get("keep") or []
                if copy.get("restored")
            )
            for item in preview.get("items") or []
        }
        self._restored = set()
        writes.begin(scope, carried=carried, details={"confirm_review": confirm_review})
        if not self._start("execute", work):
            writes.failed()
            return False
        return True

    def _request_cancel(self) -> None:
        """0.8.61: Cancel asks first, then ends at the next page. 0.8.62: carrying out swaps
        is cancelled with its shared controls (which ask first too)."""

        if self._runner.phase == "execute":
            self.swap_controls.cancel()
            return
        if not confirm_cancel(self, msg.DUP_SWAPS_FINDING(), unit=msg.DUP_SWAPS_PAGES()):
            return
        self._stop.set()
        self.status.setText(msg.DUP_SWAPS_CANCELLING())

    # -- outcomes --------------------------------------------------------------------------------

    def _on_progress(self, phase: str, done: int, total: int, text: str) -> None:
        self.status.setText(
            msg.DUP_SWAPS_PROGRESS(text=text, done=done, total=total) if total else text
        )
        # 0.8.62: the swaps whose copies are all restored so far, of the whole batch.
        if phase == "execute":
            self._restored.add(text.casefold())
            done_swaps = sum(
                1
                for paths in self._restore_paths.values()
                if paths and all(path in self._restored for path in paths)
            )
            self._writes.advance(done_swaps)

    def _on_failed(self, phase: str, message: str) -> None:
        if phase == "execute":
            self._writes.failed()
        elif phase in {"preview", "preview_confirmed"}:
            self._hold_continuing(msg.DUP_SWAPS_END())
        if self._closed:
            return
        words = {
            "list": msg.DUP_SWAPS_READ_ERROR(),
            "propose": msg.DUP_SWAPS_FIND_ERROR(),
            "decide": msg.DUP_SWAPS_SAVE_ERROR(),
            "preview_confirmed": msg.DUP_SWAPS_PREVIEW_ERROR(),
            "preview": msg.DUP_SWAPS_CHECK_ERROR(),
            "execute": msg.DUP_SWAPS_EXECUTE_ERROR(),
        }.get(phase, msg.DUP_SWAPS_ENDED())
        self.status.setText(msg.DUP_SWAPS_ERROR(words=words, detail=message[:300]))
        self._update_buttons()

    def _on_succeeded(self, phase: str, result: object) -> None:
        if self._closed:
            return
        value = result if isinstance(result, dict) else {}
        if phase == "list":
            paused_work, self._pending_continue = self._pending_continue, None
            if paused_work is not None:
                QTimer.singleShot(0, lambda saved=paused_work: self.continue_swaps(saved))
            self._matching = int(value.get("total") or 0)
            if self._offset and self._offset >= self._matching:
                self._show_page(max(0, (self._matching - 1) // self._limit))
                return
            self.show_proposals(list(value.get("proposals") or []))
            self.status.setText(flow.summary(value))
            if self._embedded:
                reason_counts = value.get("pattern_counts") or {}
                chosen_reason = self.reason_filter.currentData()
                with QSignalBlocker(self.reason_filter):
                    self.reason_filter.clear()
                    self.reason_filter.addItem(msg.DUP_SWAPS_REASONS(), "")
                    for item in PAST_PATTERNS:
                        count = int(reason_counts.get(item.id) or 0)
                        if count or item.id == chosen_reason:
                            self.reason_filter.addItem(
                                msg.DUP_SWAPS_REASON(
                                    label=_reason(item.id, item.label), count=count
                                ),
                                item.id,
                            )
                    self.reason_filter.setCurrentIndex(
                        max(0, self.reason_filter.findData(chosen_reason))
                    )
            counts = value.get("counts") or {}
            pending = sum(
                int(count)
                for state in ("proposed", "approved", "failed")
                for count in (counts.get(state) or {}).values()
            )
            self.pending_count_changed.emit(pending)
        elif phase == "propose":
            self.status.setText(flow.propose_outcome(value))
            self.refresh()
        elif phase == "decide":
            self.status.setText(flow.decide_outcome(value))
            self.refresh()
        elif phase in {"preview", "preview_confirmed"}:
            self.confirm_preview(value, confirm_review=phase == "preview_confirmed")
        elif phase == "execute":
            # 0.8.62: a Pause keeps the swaps not started on disk; a Cancel or the end forgets
            # them.
            left = _swaps_left(list(self._writes.scope), value)
            self._writes.ended(left)
            text = flow.execute_outcome(value)
            if self._writes.saved is not None:
                text += " · " + msg.DUP_SWAPS_PAUSED(n=len(left))
            self.status.setText(text)
            shell = getattr(self._window, "shell", None)
            if shell is not None:
                run_id = value.get("run_id")
                if self._embedded and isinstance(run_id, str):
                    controller = self._window.duplicates_controller
                    shell.announce(
                        msg.DUP_SWAPS_DONE(), text, undo=lambda: controller.restore(run_id)
                    )
                    self._window.tools_wiring.refresh_duplicates_menu()
                    controller.refresh_after_scan()
                else:
                    shell.announce(msg.DUP_SWAPS_DONE(), text)
            self.refresh()
        self._update_buttons()

    # -- state -----------------------------------------------------------------------------------

    def _update_buttons(self) -> None:
        busy = self._runner.busy
        phase = self._runner.phase
        selected = self.selected_proposals()
        states = {str(item.get("state")) for item in selected}
        self.find_button.setEnabled(not busy)
        self.filter.setEnabled(not busy)
        self.verdict_filter.setEnabled(not busy)
        self.reason_filter.setEnabled(not busy)
        self.play_samples_button.setEnabled(not busy and bool(self._sample_keys()))
        self.approve_button.setEnabled(
            not busy and bool(states & {"proposed", "rejected", "failed"})
        )
        self.reject_button.setEnabled(
            not busy and bool(states & {"proposed", "approved", "failed"})
        )
        one_step = self._one_confirmation()
        pattern_actions = bool(one_step and self.reason_filter.currentData())
        self.pilot.setVisible(pattern_actions)
        self.pattern_apply_button.setVisible(pattern_actions)
        self.pilot.setEnabled(not busy and bool(self._pattern_states()))
        size = self._pilot_size()
        self.pilot.setText(msg.DUP_SWAPS_PILOT(size=size))
        self.pattern_apply_button.setEnabled(
            pattern_actions and not busy and bool(self._matching and self._pattern_states())
        )
        pattern_text = (
            msg.DUP_SWAPS_PILOT_BUTTON() if self.pilot.isChecked() else msg.DUP_SWAPS_PATTERN()
        )
        self.pattern_apply_button.setText(pattern_text)
        self.pattern_apply_button.setAccessibleName(pattern_text.rstrip("…"))
        self.approve_button.setVisible(not one_step)
        self.apply_button.setEnabled(
            not busy and (not one_step or bool(states & {"proposed", "approved", "failed"}))
        )
        if one_step:
            first = sum(
                item.get("state") in {"proposed", "approved", "failed"} for item in selected
            )
            self.apply_button.setText(
                msg.DUP_SWAPS_PROPOSALS_BUTTON(n=first) if first else msg.DUP_SWAPS_SELECTED()
            )
        self.pager.set_state(self._offset // self._limit, self._limit, self._matching)
        self.pager.setEnabled(not busy)
        # 0.8.61: the checks before a swap read past renames first, and can be cancelled too.
        # 0.8.62: carrying out has its shared controls (Pause, Continue and Cancel).
        self.cancel_button.setVisible(busy and phase in {"propose", "preview", "preview_confirmed"})
        self.swap_controls.refresh()
        if selected:
            self.approve_button.setText(msg.DUP_SWAPS_APPROVE_BUTTON(n=len(selected)))
        else:
            self.approve_button.setText(msg.DUP_SWAPS_APPROVE())

    def shutdown(self) -> None:
        """The main window is closing: end the running step at its next page or swap; later
        results go nowhere."""

        self._closed = True
        self._stop.set()
        # 0.8.62: a carry-out pauses after its current swap and keeps the swaps not started.
        if self._runner.phase == "execute":
            self._writes.closing()
        self._runner.discard()
        self.hide()
        if not self._runner.busy:
            self._close_service()

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def done(self, result: int) -> None:
        if not self._runner.busy:
            self._close_service()
        super().done(result)


def _swaps_left(scope: list[str], result: dict[str, Any]) -> list[str]:
    """0.8.62: the swaps of ``scope`` a stopped carry-out did not start, in order (none when
    it was not stopped: a finished batch leaves nothing to continue)."""

    if result.get("status") != "stopped":
        return []
    started = {str(item.get("key")) for item in result.get("items") or []}
    left_out = {str(item.get("key")) for item in result.get("not_approved") or []}
    return [key for key in scope if key not in started and key not in left_out]


__all__ = ["DuplicateSwapsDialog"]
