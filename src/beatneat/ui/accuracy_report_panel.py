"""Analytics > Accuracy: the monthly accuracy report and its history.

How often the proposals the evidence confidence called confident were right in your latest
decisions (``application/accuracy_report``): the confident band's share with its 95 % interval
and count, a small table by field (title, artist, album, date, genre) and by evidence kind, and a
sparkline of the confident band across the stored reports, against the target. A band of fewer
than the saved decision minimum says "Too few to judge".

When the newest report suggests a refit, the panel says why and offers **Preview refit…**,
which opens the refit preview (``ui/refit_dialog``); a refit is never applied from here. **Run
report now** makes a report at once, through the automation server in a read-only window, with
Pause, Continue and Cancel (0.8.61: no Stop; Cancel asks first and discards the run's saved
position, and Run report now on a paused report asks Continue or Start over). The reports are
read from the database off the GUI thread; nothing here changes a file.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Slot
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.charts import SortItem, prepare_table
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import fit_table_contents, remember_table_layout

if TYPE_CHECKING:
    from beatneat.db.engine import SessionFactory
    from beatneat.ui.operation_run_job import OperationRunJob

ACCURACY_TAB: Final = "accuracy"
ACCURACY_TITLE: Final = "Accuracy"
ACCURACY_DESCRIPTION: Final = (
    "How often confident proposals were right in your latest decisions, and the model's history."
)
SCOPE_NOTE: Final = "The filters do not apply here: the report measures your decisions in Review."
# The status chips' tones (the shared state colours; nothing here is amber).
_TONES: Final[dict[str, str]] = {
    "on_target": "ok",
    "near": "accent",
    "behind": "danger",
    "too_few": "neutral",
}
_COLUMNS: Final = ("Right", "95 % interval", "Decisions", "Verdict")

type AccuracyRead = Callable[[], dict[str, Any]]


def read_accuracy(session_factory: SessionFactory, *, limit: int = 24) -> dict[str, Any]:
    """The newest report and the history the panel shows (read-only)."""

    from beatneat.application.accuracy_report import history, latest_report

    return {
        "latest": latest_report(session_factory),
        "history": history(session_factory, limit=limit),
    }


def percent(value: object) -> str:
    if value is None:
        return "No value"
    return f"{float(str(value)) * 100:.0f} %"


def interval_text(measure: Mapping[str, Any]) -> str:
    low, high = measure.get("low"), measure.get("high")
    if low is None or high is None:
        return "No value"
    return f"{float(low) * 100:.0f} to {float(high) * 100:.0f} %"


def _label(text: str, name: str, *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


def status_chip(status: str, text: str) -> QLabel:
    chip = QLabel(text)
    chip.setObjectName("accuracyStatus")
    chip.setProperty("tone", _TONES.get(status, "neutral"))
    chip.setProperty("emphasis", "outline")
    chip.setAccessibleName(text)
    chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return chip


def _when(value: object) -> str:
    try:
        moment = datetime.fromisoformat(str(value)).astimezone()
    except (TypeError, ValueError):
        return str(value or "")
    return f"{moment.day} {moment:%b %Y}"


class Sparkline(QWidget):
    """The confident band's share across reports, oldest left, with the target as a dashed
    line; a report with too few decisions to judge is a hollow point. Painted from the theme
    tokens (``chart_1``, ``line_strong``, ``muted``)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("accuracySparkline")
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._points: list[tuple[str, float | None, bool]] = []
        self._target: float | None = None

    def sizeHint(self) -> QSize:
        return QSize(320, 72)

    def set_points(
        self, points: Sequence[tuple[str, float | None, bool]], target: float | None
    ) -> None:
        self._points = list(points)
        self._target = target
        judged = [f"{label} {percent(value)}" for label, value, too_few in points if not too_few]
        self.setAccessibleName("Confident proposals right, by report")
        self.setAccessibleDescription(
            "; ".join(judged) if judged else "No report with enough decisions yet."
        )
        self.update()

    def points(self) -> list[tuple[str, float | None, bool]]:
        return list(self._points)

    def _scale(self, values: Sequence[float]) -> tuple[float, float]:
        low = min([*values, *([self._target] if self._target is not None else [])])
        high = max([*values, *([self._target] if self._target is not None else [])])
        low, high = max(0.0, low - 0.05), min(1.0, high + 0.02)
        if high - low < 0.1:
            low = max(0.0, high - 0.1)
        return low, high

    def paintEvent(self, _event: QPaintEvent) -> None:
        tokens = theme_tokens(self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(6, 6, -6, -6)
        values = [value for _label, value, _few in self._points if value is not None]
        if not values:
            painter.setPen(QColor(tokens["muted"]))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "No reports yet")
            painter.end()
            return
        low, high = self._scale(values)

        def y_of(value: float) -> float:
            return area.bottom() - (value - low) / (high - low) * area.height()

        count = len(self._points)
        step = area.width() / max(1, count - 1)

        def x_of(index: int) -> float:
            return area.center().x() if count == 1 else area.left() + index * step

        if self._target is not None:
            pen = QPen(QColor(tokens["line_strong"]), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            y = y_of(self._target)
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        line = QColor(tokens["chart_1"])
        path = QPainterPath()
        started = False
        for index, (_label, value, _few) in enumerate(self._points):
            if value is None:
                continue
            point = QPointF(x_of(index), y_of(value))
            if started:
                path.lineTo(point)
            else:
                path.moveTo(point)
                started = True
        painter.setPen(QPen(line, 2))
        painter.drawPath(path)
        for index, (_label, value, too_few) in enumerate(self._points):
            if value is None:
                continue
            point = QPointF(x_of(index), y_of(value))
            painter.setPen(QPen(line, 2))
            painter.setBrush(QColor(tokens["surface"]) if too_few else line)
            painter.drawEllipse(point, 3.5, 3.5)
        painter.end()


def _table(name: str, first: str, list_id: str) -> QTableWidget:
    table = QTableWidget(0, 1 + len(_COLUMNS))
    table.setObjectName("chartTable")
    table.setProperty("accuracyTable", name)
    table.setProperty("listLayoutId", list_id)
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels([first, *_COLUMNS])
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    prepare_table(table)
    return table


def _fill(table: QTableWidget, rows: Sequence[tuple[str, Mapping[str, Any]]]) -> None:
    table.setSortingEnabled(False)
    table.setRowCount(len(rows))
    for index, (name, measure) in enumerate(rows):
        count = int(measure.get("count") or 0)
        accuracy = measure.get("accuracy")
        cells = (
            SortItem(name, row=index),
            SortItem(percent(accuracy), -1.0 if accuracy is None else float(accuracy)),
            SortItem(interval_text(measure), float(measure.get("low") or -1.0)),
            SortItem(f"{count:,}", count),
            SortItem(str(measure.get("status_text") or "")),
        )
        for column, cell in enumerate(cells):
            if 1 <= column <= 3:
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(index, column, cell)
    table.setSortingEnabled(True)
    fit_table_contents(table)
    if not table.property("listLayoutBound"):
        factory = getattr(table.window(), "_session_factory", None)
        if factory is not None:
            remember_table_layout(table, factory, table.property("listLayoutId"))
            table.setProperty("listLayoutBound", True)
    height = table.horizontalHeader().height() + 2 * table.frameWidth()
    height += sum(table.rowHeight(row) for row in range(table.rowCount()))
    table.setFixedHeight(max(height, table.horizontalHeader().height() + 8))


def _card(title: str, subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("chartCard")
    card.setAccessibleName(title)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 14, 16, 12)
    layout.setSpacing(8)
    layout.addWidget(_label(title, "chartCardTitle", wrap=True))
    if subtitle:
        layout.addWidget(_label(subtitle, "chartCardSubtitle", wrap=True))
    return card, layout


class AccuracyReportPanel(QScrollArea):
    """The Accuracy tab of Analytics (see the module)."""

    def __init__(
        self,
        read: AccuracyRead,
        *,
        job: OperationRunJob | None = None,
        open_refit: Callable[[str], None] | None = None,
        schedule_text: Callable[[], str] = lambda: "",
        background: Callable[[], bool] = lambda: True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("analyticsScroll")
        self.setAccessibleName("Accuracy report")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._read = read
        self._job = job
        self._open_refit = open_refit
        self._schedule_text = schedule_text
        self._background = background
        self._stale = True
        self._closed = False
        self._wanted = False
        self.document: dict[str, Any] | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_read)
        self._runner.failed.connect(self._on_failed)

        content = QWidget()
        content.setObjectName("analyticsTabContent")
        self.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 4, 4, 12)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = _label("Accuracy of confident proposals", "chartCardTitle", wrap=True)
        words.addWidget(self.title)
        self.status = _label("Reading the reports…", "chartCardSubtitle", wrap=True)
        words.addWidget(self.status)
        header.addLayout(words, 1)
        self.run_button = QPushButton("Run report now")
        self.run_button.setObjectName("accuracyRunButton")
        self.run_button.setProperty("actionIcon", "none")
        self.run_button.setAccessibleName("Run the accuracy report now")
        self.run_button.setToolTip(
            "Measure your latest decisions now. It reads the database only and changes no file."
        )
        self.run_button.clicked.connect(self.run_report)
        if job is None:
            # Hidden while it has no parent yet (showing a parentless widget opens a window).
            self.run_button.hide()
        header.addWidget(self.run_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        self.job_bar = QWidget()
        bar = QHBoxLayout(self.job_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        self.job_line = _label("", "chartCardNote", wrap=True)
        bar.addWidget(self.job_line, 1)
        self._job_buttons: list[tuple[QPushButton, str]] = []
        if job is not None:
            for text, control, callback in (
                ("Pause", "pause", job.pause),
                ("Continue", "resume", job.resume),
                ("Cancel…", "cancel", self._cancel_report),
            ):
                button = QPushButton(text)
                button.setProperty("actionIcon", "none")
                button.setAccessibleName(f"{text.rstrip('…')} the accuracy report")
                button.clicked.connect(callback)
                bar.addWidget(button)
                self._job_buttons.append((button, control))
            job.changed.connect(self._show_job)
            job.finished.connect(lambda _run: self.mark_stale(reload=True))
        self.job_bar.hide()
        layout.addWidget(self.job_bar)

        self.refit_banner = QFrame()
        self.refit_banner.setObjectName("chartCard")
        self.refit_banner.setAccessibleName("Refit suggestion")
        banner = QHBoxLayout(self.refit_banner)
        banner.setContentsMargins(16, 12, 16, 12)
        self.refit_text = _label("", "chartCardNote", wrap=True)
        banner.addWidget(self.refit_text, 1)
        self.refit_button = QPushButton("Preview refit…")
        self.refit_button.setObjectName("accuracyRefitButton")
        self.refit_button.setProperty("kind", "primary")
        self.refit_button.setProperty("actionIcon", "none")
        self.refit_button.clicked.connect(self._refit_clicked)
        banner.addWidget(self.refit_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.refit_banner.hide()
        layout.addWidget(self.refit_banner)
        self._refit_mode = "preview"

        self.empty = _label("", "chartCardNote", wrap=True)
        self.empty.hide()
        layout.addWidget(self.empty)

        self.headline_card, headline = _card("Confident proposals right")
        row = QHBoxLayout()
        row.setSpacing(12)
        self.headline_value = _label("No value", "statTileValue")
        row.addWidget(self.headline_value, 0, Qt.AlignmentFlag.AlignBaseline)
        self.headline_detail = _label("", "chartCardSubtitle", wrap=True)
        row.addWidget(self.headline_detail, 1, Qt.AlignmentFlag.AlignBaseline)
        self.headline_status = status_chip("too_few", "Too few to judge")
        row.addWidget(self.headline_status, 0, Qt.AlignmentFlag.AlignVCenter)
        headline.addLayout(row)
        self.headline_note = _label("", "chartCardNote", wrap=True)
        headline.addWidget(self.headline_note)
        self.sparkline = Sparkline()
        headline.addWidget(self.sparkline)
        self.sparkline_note = _label("", "chartCardNote", wrap=True)
        headline.addWidget(self.sparkline_note)
        layout.addWidget(self.headline_card)

        self.fields_card, fields = _card(
            "By field",
            "Title and artist take the song's confidence; the genre the whole proposal's.",
        )
        self.fields_table = _table("Accuracy by field", "Field", "accuracy-fields")
        fields.addWidget(self.fields_table)
        self.not_measured = _label("", "chartCardNote", wrap=True)
        fields.addWidget(self.not_measured)
        layout.addWidget(self.fields_card)

        self.kinds_card, kinds = _card(
            "By evidence kind",
            "Confident proposals each kind of evidence supported, right as a whole.",
        )
        self.kinds_table = _table("Accuracy by evidence kind", "Evidence", "accuracy-evidence")
        kinds.addWidget(self.kinds_table)
        layout.addWidget(self.kinds_card)
        layout.addStretch(1)
        for card in (self.headline_card, self.fields_card, self.kinds_card):
            card.hide()

    # -- reading -------------------------------------------------------------------------------

    def shown(self) -> None:
        """The tab was opened: read the reports when they changed since."""

        if self._stale:
            self.refresh()

    def mark_stale(self, *, reload: bool = False) -> None:
        self._stale = True
        if reload or self.isVisible():
            self.refresh()

    def refresh(self) -> None:
        if self._closed:
            return
        if not self._background():
            try:
                document = self._read()
            except Exception as exc:  # shown in words, never a completion message
                self._show_error(str(exc) or type(exc).__name__)
                return
            self._stale = False
            self.show_document(document)
            return
        if self._runner.busy:
            self._wanted = True
            return
        self._wanted = False
        self._runner.start("accuracy", lambda _progress: self._read())

    @Slot(str, object)
    def _on_read(self, _phase: str, result: object) -> None:
        if self._closed:
            return
        if isinstance(result, dict):
            self._stale = False
            self.show_document(result)
        if self._wanted:
            self.refresh()

    @Slot(str, str)
    def _on_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self._show_error(message)

    def _show_error(self, message: str) -> None:
        self.status.setText(f"Could not read the accuracy reports: {message[:200]}.")

    # -- showing -------------------------------------------------------------------------------

    def show_document(self, document: Mapping[str, Any]) -> None:
        """Show ``read_accuracy``'s document: the newest report and the history."""

        self.document = dict(document)
        latest = document.get("latest") or {}
        report = latest.get("report")
        history = list((document.get("history") or {}).get("items") or [])
        schedule = self._schedule_text()
        self._show_refit(latest)
        if not isinstance(report, Mapping):
            self.status.setText(
                "No report yet. "
                + (
                    f"The automation server makes one {schedule.lower()}; "
                    if schedule and schedule != "Off"
                    else ""
                )
                + "Run report now measures your latest decisions."
            )
            self.empty.setText(
                "The report measures how often the proposals the evidence confidence called "
                "confident were accepted as right in Review, kept as they were or corrected."
            )
            self.empty.show()
            for card in (self.headline_card, self.fields_card, self.kinds_card):
                card.hide()
            return
        self.empty.hide()
        decisions = report.get("decisions") or {}
        self.status.setText(
            f"Latest report {_when(report.get('created_at'))} · the last "
            f"{int(report.get('window_days') or 0):,} days · "
            f"{int(decisions.get('judged') or 0):,} decisions judged"
            + (f" · next: {schedule}" if schedule and schedule != "Off" else "")
        )
        confident = report.get("confident") or {}
        target = report.get("target")
        self.headline_value.setText(percent(confident.get("accuracy")))
        self.headline_detail.setText(
            f"{interval_text(confident)} (95 % interval) · "
            f"{int(confident.get('count') or 0):,} confident proposals · target {percent(target)}"
        )
        status = str(confident.get("status") or "too_few")
        self.headline_status.setText(str(confident.get("status_text") or ""))
        self.headline_status.setAccessibleName(self.headline_status.text())
        self.headline_status.setProperty("tone", _TONES.get(status, "neutral"))
        self.headline_status.style().unpolish(self.headline_status)
        self.headline_status.style().polish(self.headline_status)
        other = report.get("not_confident") or {}
        self.headline_note.setText(
            f"Accepted {int(decisions.get('accepted') or 0):,}, kept as they were "
            f"{int(decisions.get('kept') or 0):,}, corrected "
            f"{int(decisions.get('corrected') or 0):,}. Proposals not called confident: "
            f"{percent(other.get('accuracy'))} right of {int(other.get('count') or 0):,}."
        )
        points = [
            (
                _when(item.get("created_at")),
                item.get("accuracy"),
                bool(item.get("too_few")),
            )
            for item in reversed(history)
        ]
        self.sparkline.set_points(points, None if target is None else float(target))
        self.sparkline_note.setText(
            f"{len(points):,} {'report' if len(points) == 1 else 'reports'}, oldest first · "
            "the dashed line is the target · a hollow point had too few decisions to judge"
        )
        self.headline_card.show()
        _fill(
            self.fields_table,
            [
                (str(item.get("label") or item.get("field")), item.get("confident") or {})
                for item in report.get("fields") or []
            ],
        )
        self.not_measured.setText(
            " ".join(str(item.get("reason") or "") for item in report.get("not_measured") or [])
        )
        self.fields_card.show()
        kinds = [
            (str(item.get("label") or item.get("kind")), item.get("confident") or {})
            for item in report.get("kinds") or []
        ]
        _fill(self.kinds_table, kinds)
        self.kinds_card.setVisible(bool(kinds))

    def _show_refit(self, latest: Mapping[str, Any]) -> None:
        suggestion = latest.get("refit")
        applied = latest.get("last_refit") or {}
        if isinstance(suggestion, Mapping):
            self._refit_mode = "preview"
            self.refit_text.setText(str(suggestion.get("reason") or "A refit is suggested."))
            self.refit_button.setText("Preview refit…")
            self.refit_button.setAccessibleName("Preview the suggested refit")
        elif applied.get("status") == "active":
            self._refit_mode = "undo"
            when = _when(applied.get("applied_at"))
            self.refit_text.setText(f"The confidence model was refitted on your decisions {when}.")
            self.refit_button.setText("Undo refit…")
            self.refit_button.setAccessibleName("Undo the refit")
        else:
            self.refit_banner.hide()
            return
        self.refit_button.setVisible(self._open_refit is not None)
        self.refit_banner.show()

    def _refit_clicked(self) -> None:
        if self._open_refit is not None:
            self._open_refit(self._refit_mode)

    # -- the report run ------------------------------------------------------------------------

    def run_report(self) -> None:
        # 0.8.61: on a paused report this asks Continue or Start over.
        if self._job is not None and not self._job.active:
            self._job.start_or_continue(self, {})
            self._show_job()

    def _cancel_report(self) -> None:
        """0.8.61: Cancel asks first, then discards the report run's saved position."""

        job = self._job
        if job is None:
            return
        from beatneat.ui.job_choices import confirm_job_cancel

        if confirm_job_cancel(self, job.job):
            job.cancel()

    @Slot()
    def _show_job(self) -> None:
        job = self._job
        if job is None:
            return
        busy = job.active or job.can_continue
        self.run_button.setEnabled(not job.active)
        self.job_bar.setVisible(busy or bool(job.error))
        self.job_line.setText(job.line())
        controls = job.run.get("controls") or {}
        for button, control in self._job_buttons:
            button.setVisible(bool(controls.get(control)))
            button.setEnabled(not job.command_pending)

    def shutdown(self) -> None:
        self._closed = True
        self._runner.discard()


__all__ = [
    "ACCURACY_DESCRIPTION",
    "ACCURACY_TAB",
    "ACCURACY_TITLE",
    "SCOPE_NOTE",
    "AccuracyReportPanel",
    "Sparkline",
    "interval_text",
    "percent",
    "read_accuracy",
    "status_chip",
]
