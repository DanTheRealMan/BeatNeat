"""The Tools hub's read-only summary of completed tool audits.

0.8.58: when the newest accuracy report suggests refitting the confidence model, the grid's first
finding says so (``Confidence model``), with **Preview refit** opening the refit preview; it
leaves when a refit is applied or a later report keeps up with the target.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.home_overview import plural
from beatneat.application.library_checkup import CHECKUP_TOOLS, CheckupRunOverview
from beatneat.application.tool_states import ToolState, ago
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.design_system import StateBadge
from beatneat.ui.documentation_rendering import FlowLayout
from beatneat.ui.tool_catalog import TOOLS_BY_KEY

_MEASUREMENT_TOOLS = ("audio_leveling", "tempo_key", "mood")
Finding = tuple[str, ToolAuditRecord, bool]


def _check_name(key: str) -> str:
    return "Small covers" if key == "cover_only" else TOOLS_BY_KEY[key].name


def _label(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _action(text: str, parent: QWidget | None = None) -> QPushButton:
    button = QPushButton(text, parent)
    button.setProperty("actionIcon", "none")
    button.setMinimumHeight(26)
    return button


def _age(audit: ToolAuditRecord, now: datetime, stale: bool) -> str:
    when = ago(audit.at, now)
    return f"Stale · {when}" if stale else when


def _took(elapsed_seconds: int) -> str:
    if elapsed_seconds < 60:
        return "<1 s" if elapsed_seconds == 0 else f"{elapsed_seconds} s"
    if elapsed_seconds < 3600:
        return f"{elapsed_seconds // 60} min"
    return f"{elapsed_seconds // 3600} h {elapsed_seconds % 3600 // 60} min"


class _FindingCard(QFrame):
    """A known count, its age, and the tool that can review it."""

    def __init__(self, key: str, review: Callable[[str], None], parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName(f"toolsFinding_{key}")
        self.hide()
        self.setProperty("toolsFinding", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._name = _check_name(key)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        heading = QHBoxLayout()
        heading.setSpacing(4)
        name = _label(self._name, "toolsFindingName")
        name.setWordWrap(True)
        name.setMinimumWidth(0)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        heading.addWidget(name, 1, Qt.AlignmentFlag.AlignTop)
        self._checked = _label("", "toolsFindingChecked")
        heading.addWidget(self._checked, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(heading)
        self.count = _label("", "toolsFindingCount")
        layout.addWidget(self.count)
        self._detail = _label("", "toolsFindingDetail")
        self._detail.setWordWrap(True)
        self._detail.setMinimumHeight(30)
        layout.addWidget(self._detail, 1)
        self._review = _action("")
        self._review.setObjectName("toolsFindingReview")
        self._review.clicked.connect(lambda: review(key))
        layout.addWidget(self._review, 0, Qt.AlignmentFlag.AlignLeft)

    def show_audit(self, audit: ToolAuditRecord, now: datetime, *, stale: bool) -> None:
        checked = _age(audit, now, stale)
        self.count.setText(f"{audit.found:,}")
        self._detail.setText(audit.summary)
        self._checked.setText(checked)
        self._review.setText("Check now \u203a" if stale else f"Review {audit.found:,} \u203a")
        self._review.setAccessibleName(
            f"Check {self._name} now"
            if stale
            else f"Review {audit.found:,} findings in {self._name}"
        )
        self.setAccessibleName(f"{self._name}, {audit.found:,} findings, {checked}")
        self.setToolTip(f"Checked {ago(audit.at, now)}")


REFIT_FINDING = "confidence_refit"


class _RefitCard(QFrame):
    """The accuracy report's refit suggestion as a finding: its share, why, and Preview refit."""

    def __init__(self, open_refit: Callable[[], None], parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName(f"toolsFinding_{REFIT_FINDING}")
        self.setProperty("toolsFinding", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)
        heading = QHBoxLayout()
        heading.setSpacing(4)
        name = _label("Confidence model", "toolsFindingName")
        name.setWordWrap(True)
        name.setMinimumWidth(0)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        heading.addWidget(name, 1, Qt.AlignmentFlag.AlignTop)
        self._checked = _label("", "toolsFindingChecked")
        heading.addWidget(self._checked, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(heading)
        self.count = _label("", "toolsFindingCount")
        layout.addWidget(self.count)
        self.detail = _label("", "toolsFindingDetail")
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(30)
        layout.addWidget(self.detail, 1)
        self.button = _action("Preview refit \u203a")
        self.button.setObjectName("toolsFindingReview")
        self.button.setAccessibleName("Preview the confidence model refit")
        self.button.clicked.connect(open_refit)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)

    def show_suggestion(self, suggestion: Mapping[str, Any], now: datetime) -> None:
        accuracy = suggestion.get("accuracy")
        self.count.setText("Refit suggested" if accuracy is None else f"{accuracy * 100:.0f} %")
        self.detail.setText(
            str(suggestion.get("reason") or "The accuracy report suggests a refit.")
        )
        when = suggestion.get("created_at")
        moment = None
        if isinstance(when, str):
            try:
                moment = datetime.fromisoformat(when)
            except ValueError:
                moment = None
        self._checked.setText("" if moment is None else ago(moment, now))
        self.setAccessibleName("Confidence model, a refit is suggested")
        self.setToolTip("From the newest accuracy report in Analytics > Accuracy.")


class _CheckupRow(QWidget):
    """Shared wrapped row for overflow links or status badges."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setObjectName(name)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        heading = _label("", "toolsCheckupRowHeading")
        heading.setWordWrap(True)
        heading.setFixedWidth(132)
        self.heading = heading
        box.addWidget(heading, 0, Qt.AlignmentFlag.AlignTop)
        self.content = FlowLayout(fit_width=True)
        box.addLayout(self.content, 1)
        self.hide()

    def replace(self, title: str, widgets: Sequence[QWidget]) -> None:
        while self.content.count():
            item = self.content.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()
        self.heading.setText(title)
        for widget in widgets:
            self.content.addWidget(widget)
        self.setVisible(bool(widgets))


def _badge(text: str, *, clear: bool = False) -> StateBadge:
    badge = StateBadge("applied" if clear else "not_started")
    badge.setText(text)
    badge.setAccessibleName(text)
    return badge


class LibraryCheckup(QWidget):
    """Compact ranked findings and direct links to the existing audits."""

    def __init__(
        self,
        refresh: Callable[[], None],
        review: Callable[[str], None],
        *,
        job: CheckupJob | None = None,
        automatic: Callable[[], bool] = lambda: False,
        tool_enabled: Callable[[str], bool] = lambda _key: True,
        open_refit: Callable[[], None] | None = None,
        open_missing_covers: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("toolsCheckup")
        self._open_refit = open_refit
        self._refit: Mapping[str, Any] | None = None
        self.refit_card: _RefitCard | None = None
        self._review = review
        self._job = job
        self._automatic = automatic
        self._tool_enabled = tool_enabled
        self._reading = False
        self._deep_due: datetime | None = None
        self._cards: dict[str, _FindingCard] = {}
        self._findings: tuple[Finding, ...] = ()
        self._overflow: tuple[Finding, ...] = ()
        self._all_clear: tuple[str, ...] = ()
        self._outside: tuple[str, ...] = ()
        self._columns = 0
        self._width_timer = deferred_layout_timer(self, self._arrange)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        header = QFrame()
        header.setObjectName("toolsCheckupHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 12, 16, 12)
        header_layout.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(_label("Library check-up", "toolsGroupHeading"))
        self._status = _label("Reading saved tool results…", "toolsCheckupStatus")
        self._status.setWordWrap(True)
        words.addWidget(self._status)
        header_layout.addLayout(words, 1)
        self._changed = _label("", "toolsCheckupChanged")
        self._changed.hide()
        header_layout.addWidget(self._changed)
        self._refresh = _action("Refresh results" if job is None else "Check again")
        self._refresh.setObjectName("toolsRefreshResults")
        self._refresh.setProperty("kind", "primary")
        if job is None:
            self._refresh.setToolTip("Refresh saved findings and audit dates.")
            self._refresh.clicked.connect(refresh)
        else:
            self._refresh.setToolTip("Check saved library facts without reading or changing music.")
            self._refresh.clicked.connect(lambda: job.start_or_continue(self))
            job.changed.connect(self._show_job)
            job.start_refused.connect(self._status.setText)
        header_layout.addWidget(self._refresh)
        layout.addWidget(header)

        if job is not None:
            self._deep_due_note = QWidget()
            due_layout = QHBoxLayout(self._deep_due_note)
            due_layout.setContentsMargins(0, 0, 0, 0)
            due_layout.addWidget(_label("Deep check due", "toolsCheckupDetail"))
            self._deep_button = _action("Check now")
            self._deep_button.setObjectName("toolsDeepCheckNow")
            self._deep_button.setAccessibleName("Run the scheduled deep check-up now")
            self._deep_button.clicked.connect(self._start_due_check)
            due_layout.addWidget(self._deep_button)
            due_layout.addStretch(1)
            self._deep_due_note.hide()
            layout.addWidget(self._deep_due_note)

            activity = QHBoxLayout()
            activity.setContentsMargins(0, 0, 0, 0)
            self._job_line = _label("", "toolsCheckupProgress")
            self._job_line.setWordWrap(True)
            activity.addWidget(self._job_line, 1)
            self._job_buttons = []
            # 0.8.61: Pause, Continue and Cancel (it asks first); no Stop.
            for label, callback in (
                ("Pause", job.pause),
                ("Continue", job.resume),
                ("Cancel…", self._cancel_checkup),
            ):
                button = _action(label)
                button.setAccessibleName(f"{label.rstrip('…')} Library check-up")
                button.clicked.connect(callback)
                activity.addWidget(button)
                self._job_buttons.append(button)
            self._job_bar = QWidget()
            self._job_bar.setLayout(activity)
            layout.addWidget(self._job_bar)
            self._show_job()

        self._section = QWidget()
        heading = QHBoxLayout(self._section)
        heading.setContentsMargins(0, 0, 0, 0)
        self._heading = _label("Needs attention", "toolsCheckupHeading")
        heading.addWidget(self._heading)

        key = _label(
            "Largest first · Review opens the tool on its Review step", "toolsCheckupDetail"
        )
        key.setWordWrap(True)
        key.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        heading.addWidget(key, 1)
        self._section.hide()
        layout.addWidget(self._section)

        self._tiles = QWidget()
        self._grid = QGridLayout(self._tiles)
        self._grid.setObjectName("toolsFindingGrid")
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(8)
        self._tiles.hide()
        layout.addWidget(self._tiles)

        self._missing_row = QWidget()
        missing = QHBoxLayout(self._missing_row)
        missing.setContentsMargins(0, 0, 0, 0)
        self._missing = _label("", "toolsMissingCovers")
        self._missing.setWordWrap(True)
        missing.addWidget(self._missing, 1)
        self._show_missing = _action("Show tracks")
        self._show_missing.setObjectName("toolsShowMissingCovers")
        self._show_missing.setAccessibleName("Show tracks without a cover in Library")
        self._show_missing.setToolTip("Choose tracks in Library, then choose Write a cover.")
        self._show_missing.setEnabled(open_missing_covers is not None)
        if open_missing_covers is not None:
            self._show_missing.clicked.connect(open_missing_covers)
        missing.addWidget(self._show_missing)
        self._missing_row.hide()
        layout.addWidget(self._missing_row)

        self._empty = _label("", "toolsCheckupDetail")
        self._empty.setWordWrap(True)
        self._empty.hide()
        layout.addWidget(self._empty)
        self._overflow_row = _CheckupRow("toolsOverflow")
        self._clear_row = _CheckupRow("toolsClear")
        self._outside_row = _CheckupRow("toolsOutside")
        for row in (self._overflow_row, self._clear_row, self._outside_row):
            layout.addWidget(row)

    def set_deep_due(self, scheduled_for: datetime | None) -> None:
        self._deep_due = scheduled_for
        if self._job is not None:
            self._deep_due_note.setVisible(scheduled_for is not None)

    def _cancel_checkup(self) -> None:
        job = self._job
        if job is None:
            return
        from beatneat.ui.job_choices import confirm_run_cancel

        if confirm_run_cancel(self, "Library check-up", job.run, unit=job.job.unit):
            job.cancel()

    def _deep_check_blocker(self) -> str:
        job = self._job
        if job is None:
            return ""
        if job.can_continue and not job.active:
            return "Continue or cancel the paused Library check-up first."
        return job.start_blocker

    def _start_due_check(self) -> None:
        if report_blocker(self._deep_check_blocker(), self._status.setText):
            return
        if self._deep_due is not None and self._job is not None:
            self._job.start(deep_due=self._deep_due)

    def set_reading(self, reading: bool) -> None:
        self._reading = reading
        self._show_job()

    def read_failed(self) -> None:
        self._status.setText("Could not load saved tool results. Open Tools again to retry.")

    @Slot()
    def _show_job(self) -> None:
        job = self._job
        if job is None:
            self._refresh.setEnabled(not self._reading)
            return
        read_wait = waits_for("reading saved tool results") if self._reading else ""
        # Check again can resume a paused check-up.
        set_action_blocker(self._refresh, read_wait or job.start_blocker)
        set_action_blocker(self._deep_button, read_wait or self._deep_check_blocker())
        self._job_bar.setVisible(job.active or job.can_continue or bool(job.error))
        line = job.job.line() or "Counting checks…"
        if (job.run.get("arguments") or {}).get("deep") is True:
            detail = (job.run.get("progress") or {}).get("message")
            if detail:
                line = f"{detail} · {line}"
        self._job_line.setText(job.error or line)
        controls = job.run.get("controls") or {}
        for button, control in zip(self._job_buttons, ("pause", "resume", "cancel"), strict=True):
            button.setVisible(bool(controls.get(control)))
            button.setEnabled(not job.command_pending)

    def show_results(
        self,
        states: Mapping[str, ToolState],
        *,
        plex_enabled: bool,
        overview: CheckupRunOverview | None = None,
    ) -> None:
        now = datetime.now(UTC)
        allowed = {
            key: entry
            for key in CHECKUP_TOOLS
            if (entry := TOOLS_BY_KEY.get(key)) is not None
            and (plex_enabled or not entry.requires_plex)
            and self._tool_enabled(key)
        }
        audited = {
            key: (audit, state.audit_stale)
            for key, state in states.items()
            if key in allowed and (audit := state.audit) is not None
        }
        findings = tuple(
            sorted(
                (
                    (key, audit, stale)
                    for key, (audit, stale) in audited.items()
                    if audit.found or stale
                ),
                key=lambda item: (-item[1].found, allowed[item[0]].name.casefold()),
            )
        )
        for key in self._cards.keys() - {key for key, _, _ in findings}:
            card = self._cards.pop(key)
            self._grid.removeWidget(card)
            card.hide()
            card.deleteLater()
        for key, audit, stale in findings:
            if key not in self._cards:
                self._cards[key] = _FindingCard(key, self._review, self._tiles)
            self._cards[key].show_audit(audit, now, stale=stale)

        changed = findings != self._findings
        self._findings = findings
        self._show_heading()
        self._arrange(force=changed, now=now)

        # This is a track count from the same inventory read, not another audit or an
        # addition to the small-cover count. A track with unread tags is not a finding.
        covers = states.get("cover_only")
        missing = covers.missing_covers if covers else None
        unknown = covers.unknown_covers if covers else 0
        notes = []
        if missing:
            notes.append(f"Missing covers · {plural(missing, 'track')} without an embedded cover.")
        if unknown:
            notes.append(f"Cover status unknown for {plural(unknown, 'track')}.")
        self._missing.setText(" ".join(notes))
        self._show_missing.setVisible(bool(missing))
        self._missing_row.setVisible(bool(notes))
        clear = tuple(
            sorted(
                (
                    _check_name(key)
                    for key, (audit, stale) in audited.items()
                    if not audit.found and not stale
                ),
                key=str.casefold,
            )
        )
        if clear != self._all_clear:
            self._all_clear = clear
            self._clear_row.replace(
                f"All clear · {len(clear):,}", [_badge(name, clear=True) for name in clear]
            )
        outside = self._excluded_tools(audited, plex_enabled) if audited else ()
        if outside != self._outside:
            self._outside = outside
            note = _label(
                "They measure audio or are turned off: start them on their own.",
                "toolsCheckupDetail",
            )
            note.setWordWrap(True)
            self._outside_row.replace(
                "Not in the check-up",
                [*(_badge(name) for name in outside), note] if outside else [],
            )

        self._show_overview(len(audited), overview, states, now)
        empty = not findings and not audited
        self._empty.setVisible(empty)
        if empty:
            tracks = overview.scope_tracks if overview is not None else None
            if tracks == 0:
                self._empty.setText("Add a Library folder and scan it to check the tracks.")
            elif self._automatic():
                self._empty.setText("The first check-up runs in the background when Tools is idle.")
            else:
                self._empty.setText("Check again to count the saved library facts.")

    def _show_heading(self) -> None:
        found = len(self._findings) + int(self.refit_card is not None)
        self._heading.setText(f"Needs attention · {found:,}")
        self._section.setVisible(bool(found))
        self._tiles.setVisible(bool(found))

    def show_refit(self, suggestion: Mapping[str, Any] | None) -> None:
        """The accuracy report's standing refit suggestion (None: none), first in the grid."""

        if suggestion is not None and self._open_refit is None:
            suggestion = None
        if suggestion == self._refit and (suggestion is None) == (self.refit_card is None):
            return
        self._refit = None if suggestion is None else dict(suggestion)
        if suggestion is None:
            if self.refit_card is not None:
                self._grid.removeWidget(self.refit_card)
                self.refit_card.hide()
                self.refit_card.deleteLater()
                self.refit_card = None
        else:
            if self.refit_card is None and self._open_refit is not None:
                self.refit_card = _RefitCard(self._open_refit, self._tiles)
            if self.refit_card is not None:
                self.refit_card.show_suggestion(suggestion, datetime.now(UTC))
        self._show_heading()
        self._arrange(force=True)

    def _excluded_tools(self, audited: Mapping[str, object], plex_enabled: bool) -> tuple[str, ...]:
        names = []
        for key in dict.fromkeys((*CHECKUP_TOOLS, *_MEASUREMENT_TOOLS)):
            if key in audited or key not in TOOLS_BY_KEY:
                continue
            entry = TOOLS_BY_KEY[key]
            if (entry.requires_plex and not plex_enabled) or not self._tool_enabled(key):
                text = "turned off"
            elif key in (*_MEASUREMENT_TOOLS, "decode_verify"):
                text = "measures audio"
            else:
                text = "never run"
            names.append(f"{_check_name(key)} · {text}")
        return tuple(names)

    def _show_overview(
        self,
        audits: int,
        overview: CheckupRunOverview | None,
        states: Mapping[str, ToolState],
        now: datetime,
    ) -> None:
        if overview is not None and overview.finished_at is not None:
            when = ago(overview.finished_at, now)
            elapsed = _took(overview.elapsed_seconds)
            self._status.setText(
                f"The read-only audits of {overview.checks:,} tools on {overview.scope_tracks:,} "
                f"tracks · last run {when}, took {elapsed} · nothing was written"
            )
            changed = overview.files_changed
            self._changed.setText(
                f"Files changed since: {changed:,}"
                if changed is not None
                else "Files changed since: unknown"
            )
            self._changed.show()
        elif audits:
            saved = [state.audit.at for state in states.values() if state.audit is not None]
            self._status.setText(
                f"Saved results from {audits:,} {'tool' if audits == 1 else 'tools'} · "
                f"latest check {ago(max(saved), now)}"
            )
            self._changed.hide()
        else:
            self._status.setText("No saved audits yet.")
            self._changed.hide()

    def _arrange(self, *, force: bool = False, now: datetime | None = None) -> None:
        width = self.width()
        columns = min(6 if width >= 1400 else 5, max(1, width // 200))
        if self._columns == columns and not force:
            return
        self._columns = columns
        tiles = 12 if columns == 6 else 10
        # The refit suggestion goes first; it takes one of the tiles.
        first: list[QWidget] = [] if self.refit_card is None else [self.refit_card]
        tiles -= len(first)
        visible = {key for key, _, _ in self._findings[:tiles]} | {
            card.objectName().removeprefix("toolsFinding_") for card in first
        }
        while self._grid.count():
            item = self._grid.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.setVisible(widget.objectName().removeprefix("toolsFinding_") in visible)
        cards = [*first, *(self._cards[key] for key, _, _ in self._findings[:tiles])]
        for index, card in enumerate(cards):
            row, column = divmod(index, columns)
            self._grid.addWidget(card, row, column)
            card.show()
        for column in range(6):
            self._grid.setColumnStretch(column, int(column < columns))
        overflow = self._findings[tiles:]
        if overflow == self._overflow:
            return
        self._overflow = overflow
        buttons: list[QWidget] = []
        for key, audit, stale in overflow:
            name = _check_name(key)
            action = "Check now" if stale else f"Review {audit.found:,}"
            button = _action(f"{name} · {action} \u203a")
            button.setAccessibleName(f"{action} in {name}")
            button.setToolTip(_age(audit, now or datetime.now(UTC), stale))
            button.clicked.connect(lambda _checked=False, tool=key: self._review(tool))
            buttons.append(button)
        self._overflow_row.replace(f"Also found · {len(overflow):,}", buttons)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()
