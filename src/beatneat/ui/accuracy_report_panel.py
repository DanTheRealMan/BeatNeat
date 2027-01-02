"""Analytics > Quality > Accuracy: the monthly accuracy report and its history.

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
from datetime import UTC, datetime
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

from beatneat.messages import Message, display_date, display_number, load_catalog, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.charts import SortItem, prepare_table
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import fit_table_contents, remember_table_layout
from beatneat.ui.widget_paint import widget_painter

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory
    from beatneat.ui.operation_run_job import OperationRunJob

ACCURACY_TAB: Final = "accuracy"
ACCURACY_TITLE: Final = "Accuracy"
ACCURACY_DESCRIPTION: Final = words.ANALYTICS_ACCURACY_DESCRIPTION.text
SCOPE_NOTE: Final = words.ANALYTICS_ACCURACY_SCOPE.text
# The status chips' tones (the shared state colours; nothing here is amber).
_TONES: Final[dict[str, str]] = {
    "on_target": "ok",
    "near": "accent",
    "behind": "danger",
    "too_few": "neutral",
}
_COLUMNS: Final = (
    words.ACCURACY_RIGHT,
    words.ACCURACY_INTERVAL,
    words.ACCURACY_DECISIONS,
    words.ACCURACY_VERDICT,
)
_VERDICTS = {
    "on_target": words.ACCURACY_ON_TARGET,
    "near": words.ACCURACY_NEAR,
    "behind": words.ACCURACY_BEHIND,
    "too_few": words.ACCURACY_TOO_FEW,
}
_FIELDS = {
    "title": words.ANALYTICS_LABEL_TITLE,
    "artist": words.ANALYTICS_LABEL_ARTIST,
    "album": words.ANALYTICS_LABEL_ALBUM,
    "date": words.ANALYTICS_LABEL_DATE,
    "genre": words.ANALYTICS_LABEL_GENRE,
}
_EVIDENCE = {
    "file": words.WHY_PROOF_KIND_FILE,
    "fingerprint": words.WHY_PROOF_KIND_FINGERPRINT,
    "musicbrainz": words.WHY_PROOF_KIND_MUSICBRAINZ,
    "discogs": words.WHY_PROOF_KIND_DISCOGS,
    "store": words.WHY_PROOF_KIND_STORE,
    "wikidata": words.WHY_PROOF_KIND_WIKIDATA,
    "length": words.WHY_PROOF_KIND_LENGTH,
    "lyrics": words.WHY_PROOF_KIND_LYRICS,
    "archive": words.WHY_PROOF_KIND_ARCHIVE,
    "backup": words.WHY_PROOF_KIND_BACKUP,
    "sequence": words.WHY_PROOF_KIND_SEQUENCE,
    "decisions": words.WHY_PROOF_KIND_DECISIONS,
}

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
        return words.ANALYTICS_CHART_NO_VALUE()
    return f"{float(str(value)) * 100:.0f} %"


def interval_text(measure: Mapping[str, Any]) -> str:
    low, high = measure.get("low"), measure.get("high")
    if low is None or high is None:
        return words.ANALYTICS_CHART_NO_VALUE()
    return words.ACCURACY_RANGE(low=f"{float(low) * 100:.0f}", high=f"{float(high) * 100:.0f}")


def report_schedule_text(settings: UserSettings) -> str:
    """Present the configured schedule. Only its ID signifies that it is off."""

    from beatneat.application.accuracy_report import describe_schedule, month_day, report_schedule

    schedule = report_schedule(settings)
    if schedule.schedule == "off":
        return ""
    if not viewing_draft():
        return describe_schedule(settings)
    return words.ACCURACY_SCHEDULE(day=str(month_day(schedule)), time=schedule.time)


def _original(text: str, default: Message | None) -> str:
    return default() if default is not None and text == default.text else text


def _verdict(measure: Mapping[str, Any]) -> str:
    return _original(
        str(measure.get("status_text") or ""), _VERDICTS.get(str(measure.get("status")))
    )


def _refit_reason(suggestion: Mapping[str, Any]) -> str:
    """Only translate a complete, known explanation that agrees with the saved figures."""

    reason = str(suggestion.get("reason") or "")
    if not reason:
        return words.ACCURACY_SUGGESTED()
    if not viewing_draft() or type(suggestion.get("count")) is not int:
        return reason
    keys = ("accuracy", "low", "high", "target")
    if not all(type(suggestion.get(key)) in (float, int) for key in keys):
        return reason
    fields: dict[str, object] = {key: percent(suggestion[key]) for key in keys}
    fields["count"] = suggestion["count"]
    if load_catalog("en").render(words.ACCURACY_BELOW_TARGET, **fields) == reason:
        return words.ACCURACY_BELOW_TARGET(**fields)
    return reason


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
        moment = datetime.fromisoformat(str(value))
        if viewing_draft():
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            return display_date(moment.astimezone().date())
        moment = moment.astimezone()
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
        self.setAccessibleName(words.ACCURACY_GRAPH())
        self.setAccessibleDescription("; ".join(judged) if judged else words.ACCURACY_GRAPH_EMPTY())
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
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            area = QRectF(self.rect()).adjusted(6, 6, -6, -6)
            values = [value for _label, value, _few in self._points if value is not None]
            if not values:
                painter.setPen(QColor(tokens["muted"]))
                painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "No reports yet")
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


def _table(name: Message, first: Message, list_id: str) -> QTableWidget:
    table = QTableWidget(0, 1 + len(_COLUMNS))
    table.setObjectName("chartTable")
    table.setProperty("accuracyTable", name.text)
    table.setProperty("listLayoutId", list_id)
    table.setAccessibleName(name())
    table.setProperty("accuracyColumns", [first.text, *(label.text for label in _COLUMNS)])
    table.setHorizontalHeaderLabels([first(), *(label() for label in _COLUMNS)])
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
            SortItem(display_number(count), count),
            SortItem(_verdict(measure)),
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
            remember_table_layout(
                table,
                factory,
                table.property("listLayoutId"),
                column_ids=table.property("accuracyColumns"),
            )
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
        self.setAccessibleName(words.ACCURACY_REPORT())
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
        heading = QVBoxLayout()
        heading.setSpacing(3)
        self.title = _label(words.ACCURACY_TITLE(), "chartCardTitle", wrap=True)
        heading.addWidget(self.title)
        self.status = _label(words.ACCURACY_READING(), "chartCardSubtitle", wrap=True)
        heading.addWidget(self.status)
        header.addLayout(heading, 1)
        self.run_button = QPushButton(words.ACCURACY_RUN())
        self.run_button.setObjectName("accuracyRunButton")
        self.run_button.setProperty("actionIcon", "none")
        self.run_button.setAccessibleName(words.ACCURACY_RUN_ACCESS())
        self.run_button.setToolTip(words.ACCURACY_RUN_TIP())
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
            for text, spoken, control, callback in (
                (words.ACCURACY_PAUSE, words.ACCURACY_PAUSE_ACCESS, "pause", job.pause),
                (words.ACCURACY_RESUME, words.ACCURACY_RESUME_ACCESS, "resume", job.resume),
                (
                    words.ACCURACY_CANCEL,
                    words.ACCURACY_CANCEL_ACCESS,
                    "cancel",
                    self._cancel_report,
                ),
            ):
                button = QPushButton(text())
                button.setProperty("actionIcon", "none")
                button.setAccessibleName(spoken())
                button.clicked.connect(callback)
                bar.addWidget(button)
                self._job_buttons.append((button, control))
            job.changed.connect(self._show_job)
            job.finished.connect(lambda _run: self.mark_stale(reload=True))
        self.job_bar.hide()
        layout.addWidget(self.job_bar)

        self.refit_banner = QFrame()
        self.refit_banner.setObjectName("chartCard")
        self.refit_banner.setAccessibleName(words.ACCURACY_SUGGESTION())
        banner = QHBoxLayout(self.refit_banner)
        banner.setContentsMargins(16, 12, 16, 12)
        self.refit_text = _label("", "chartCardNote", wrap=True)
        banner.addWidget(self.refit_text, 1)
        self.refit_button = QPushButton(words.ACCURACY_PREVIEW())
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

        self.headline_card, headline = _card(words.ACCURACY_HEADLINE())
        row = QHBoxLayout()
        row.setSpacing(12)
        self.headline_value = _label(words.ANALYTICS_CHART_NO_VALUE(), "statTileValue")
        row.addWidget(self.headline_value, 0, Qt.AlignmentFlag.AlignBaseline)
        self.headline_detail = _label("", "chartCardSubtitle", wrap=True)
        row.addWidget(self.headline_detail, 1, Qt.AlignmentFlag.AlignBaseline)
        self.headline_status = status_chip("too_few", words.ACCURACY_TOO_FEW())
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
            words.ACCURACY_FIELDS(),
            words.ACCURACY_FIELDS_DETAIL(),
        )
        self.fields_table = _table(
            words.ACCURACY_FIELDS_NAME, words.ACCURACY_FIELD, "accuracy-fields"
        )
        fields.addWidget(self.fields_table)
        self.not_measured = _label("", "chartCardNote", wrap=True)
        fields.addWidget(self.not_measured)
        layout.addWidget(self.fields_card)

        self.kinds_card, kinds = _card(
            words.ACCURACY_KINDS(),
            words.ACCURACY_KINDS_DETAIL(),
        )
        self.kinds_table = _table(
            words.ACCURACY_KINDS_NAME, words.ACCURACY_EVIDENCE, "accuracy-evidence"
        )
        kinds.addWidget(self.kinds_table)
        layout.addWidget(self.kinds_card)
        layout.addStretch(1)
        for card in (self.headline_card, self.fields_card, self.kinds_card):
            card.hide()

    # -- reading -------------------------------------------------------------------------------

    @property
    def reading(self) -> bool:
        return self._runner.busy

    def shown(self) -> None:
        """The tab was opened: read the reports when they changed since."""

        if self._stale and not self.reading:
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
        self.status.setText(words.ACCURACY_ERROR(error=message[:200]))

    # -- showing -------------------------------------------------------------------------------

    def show_document(self, document: Mapping[str, Any]) -> None:
        """Show ``read_accuracy``'s document: the newest report and the history."""

        self.document = dict(document)
        latest = document.get("latest") or {}
        report = latest.get("report")
        history = list((document.get("history") or {}).get("items") or [])
        schedule = self._schedule_text()
        if schedule == "Off":
            schedule = ""
        self._show_refit(latest)
        if not isinstance(report, Mapping):
            self.status.setText(
                words.ACCURACY_NO_REPORT_SCHEDULE(
                    schedule=schedule if viewing_draft() else schedule.lower()
                )
                if schedule
                else words.ACCURACY_NO_REPORT()
            )
            self.empty.setText(words.ACCURACY_EMPTY())
            self.empty.show()
            for card in (self.headline_card, self.fields_card, self.kinds_card):
                card.hide()
            return
        self.empty.hide()
        decisions = report.get("decisions") or {}
        self.status.setText(
            words.ACCURACY_LATEST(
                when=_when(report.get("created_at")),
                days=display_number(int(report.get("window_days") or 0)),
                count=int(decisions.get("judged") or 0),
            )
            + (words.ACCURACY_NEXT(schedule=schedule) if schedule else "")
        )
        confident = report.get("confident") or {}
        target = report.get("target")
        self.headline_value.setText(percent(confident.get("accuracy")))
        self.headline_detail.setText(
            words.ACCURACY_DETAIL(
                interval=interval_text(confident),
                count=int(confident.get("count") or 0),
                target=percent(target),
            )
        )
        status = str(confident.get("status") or "too_few")
        self.headline_status.setText(_verdict(confident))
        self.headline_status.setAccessibleName(self.headline_status.text())
        self.headline_status.setProperty("tone", _TONES.get(status, "neutral"))
        self.headline_status.style().unpolish(self.headline_status)
        self.headline_status.style().polish(self.headline_status)
        other = report.get("not_confident") or {}
        self.headline_note.setText(
            words.ACCURACY_NOTE(
                accepted=display_number(int(decisions.get("accepted") or 0)),
                kept=display_number(int(decisions.get("kept") or 0)),
                corrected=display_number(int(decisions.get("corrected") or 0)),
                accuracy=percent(other.get("accuracy")),
                total=int(other.get("count") or 0),
            )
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
        self.sparkline_note.setText(words.ACCURACY_HISTORY(n=len(points)))
        self.headline_card.show()
        _fill(
            self.fields_table,
            [
                (
                    _original(
                        str(item.get("label") or item.get("field")),
                        _FIELDS.get(str(item.get("field"))),
                    ),
                    item.get("confident") or {},
                )
                for item in report.get("fields") or []
            ],
        )
        self.not_measured.setText(
            " ".join(
                _original(
                    str(item.get("reason") or ""),
                    words.ACCURACY_COVERS if item.get("field") == "cover" else None,
                )
                for item in report.get("not_measured") or []
            )
        )
        self.fields_card.show()
        kinds = [
            (
                _original(
                    str(item.get("label") or item.get("kind")), _EVIDENCE.get(str(item.get("kind")))
                ),
                item.get("confident") or {},
            )
            for item in report.get("kinds") or []
        ]
        _fill(self.kinds_table, kinds)
        self.kinds_card.setVisible(bool(kinds))

    def _show_refit(self, latest: Mapping[str, Any]) -> None:
        suggestion = latest.get("refit")
        applied = latest.get("last_refit") or {}
        if isinstance(suggestion, Mapping):
            self._refit_mode = "preview"
            self.refit_text.setText(_refit_reason(suggestion))
            self.refit_button.setText(words.ACCURACY_PREVIEW())
            self.refit_button.setAccessibleName(words.ACCURACY_PREVIEW_ACCESS())
        elif applied.get("status") == "active":
            self._refit_mode = "undo"
            when = _when(applied.get("applied_at"))
            self.refit_text.setText(words.ACCURACY_REFITTED(when=when))
            self.refit_button.setText(words.ACCURACY_UNDO())
            self.refit_button.setAccessibleName(words.ACCURACY_UNDO_ACCESS())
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
    "report_schedule_text",
    "status_chip",
]
