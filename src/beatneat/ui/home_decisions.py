"""Home's Your decisions card (0.8.59, a pipeline funnel).

From top to bottom:

* the path a proposal takes, as three connected stages: **To review** (with the oldest
  proposal's age and Start review) → **Approved** (ready to write, the amber Apply…) →
  **Written** (in the trend period, every change can be undone, View in Activity). Approving
  writes nothing; Apply writes with backups;
* under it, the time the proposals to review take at your pace (both pace figures);
* **Also waiting for you**, indented under the path: duplicate groups with the past removals to
  review under them, damaged files, (0.8.63) the files an older version of the integrity audit
  checked ("N files were checked by an older version", with Check again; counted apart from
  damage, never red), intake and the check-up findings. A queue at 0 drops out;
* a quiet footer: your pace (one at a time, bulk), the last eight weeks of decisions as a small
  chart, and the calibrated model's accuracy.

Nothing waiting and nothing approved is the empty state. Before the first read every count
says it is reading, never a false 0. Under 640 px the path turns vertical. Amber marks only the
one stage that is waiting to write (Review's Apply bar's amber); red only the damaged files.

0.8.60: a count column is as wide as the widest count it shows, in the font the counts have now
(at least ``COUNT_COLUMN``), so a count such as 1,494 is never clipped at any Text size. The
queues' counts line up in one column, and so do the vertical path's.

0.8.62: the width counts all QLabel keeps around the text (``count_width``), and a count has no
indent and no padding: its ``tone`` also matched the chips' style rule, whose padding gave it a
frame, and a QLabel with a frame indents its text by half an "x". Right-aligned in a column as
wide as the text, a count such as 22,755 lost part of its first digit.

The card never reads or writes: the window hands it the counts (``HomeWorkspace``) and routes
its buttons to the existing places (Review's proposals, Review's Apply confirmation, Activity,
Duplicates, Past removals to review, the Full decode check, the intake inbox, Tools).
"""

from __future__ import annotations

import math
from collections.abc import Generator
from datetime import datetime
from typing import Final

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPaintEvent, QPen, QResizeEvent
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

from beatneat.application.home_status import DecisionWeek
from beatneat.application.review_pace import BulkReviewPace, ReviewPace
from beatneat.messages import viewing_draft
from beatneat.ui import messages_home
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON, set_action_icon
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.home_dashboard import freshness
from beatneat.ui.home_glyphs import HomeGlyph
from beatneat.ui.theme import SPACE
from beatneat.ui.widget_paint import widget_painter

# Under this card width the path turns vertical (the board's narrow layout).
COMPACT_WIDTH: Final = 640
# The narrowest the card gets (the vertical path fits it).
MINIMUM_WIDTH: Final = 280
# A count column at its narrowest: the queues' counts, and the stages' counts on the vertical
# path. A wider count widens its whole column.
COUNT_COLUMN: Final = 52
# A stage's side margins on the vertical path.
_COMPACT_STAGE_MARGIN: Final = 10
# The calibrated model's released cross-validation figure (the accuracy report).
ACCURACY_TEXT: Final = messages_home.ACCURACY.text
ACCURACY_DETAIL: Final = messages_home.ACCURACY_TIP.text


def single_pace_text(pace: ReviewPace) -> str:
    """'Approvals one at a time take you about 6 s each'."""

    return msg.HOME_SINGLE_PACE(seconds=_seconds(pace.seconds_per_decision))


def bulk_pace_text(pace: BulkReviewPace) -> str:
    """Estimated time to approve a typical batch."""
    return msg.HOME_BULK_PACE(
        seconds=_seconds(pace.seconds_per_batch), count=pace.decisions_per_batch
    )


def _seconds(value: float) -> int:
    return max(1, round(value))


def duration_text(seconds: float) -> str:
    """'about 21 min', 'about 1 h 20 min', 'under a minute'."""

    minutes = round(seconds / 60)
    if minutes < 1:
        return msg.HOME_UNDER_MINUTE()
    if minutes < 60:
        return msg.HOME_ABOUT_MINUTES(minutes=minutes)
    hours, rest = divmod(minutes, 60)
    return msg.HOME_ABOUT_HOURS(hours=hours) + (f" {rest} min" if rest else "")


def review_estimate(count: int, pace: ReviewPace | None, bulk: BulkReviewPace | None) -> str | None:
    """'214 at your pace: about 21 min one at a time, about 6 min in bulk', from the figures
    shown only; None without a figure or proposals."""

    if count <= 0 or (pace is None and bulk is None):
        return None
    parts: list[str] = []
    if pace is not None:
        parts.append(msg.HOME_SINGLE_TIME(time=duration_text(count * pace.seconds_per_decision)))
    if bulk is not None:
        batches = math.ceil(count / max(1, bulk.decisions_per_batch))
        parts.append(msg.HOME_BULK_TIME(time=duration_text(batches * bulk.seconds_per_batch)))
    return msg.HOME_ESTIMATE(count=count, duration=", ".join(parts))


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def text_indent(label: QLabel) -> int:
    """The room QLabel keeps on the aligned side of its text: its indent, or by default (-1),
    once the label has a frame (a style sheet's padding or border), half an "x" less its margin.
    Right-aligned text has that much less room on the right, and is clipped on the left."""

    indent = label.indent()
    if indent < 0:
        indent = label.fontMetrics().horizontalAdvance("x") // 2 - label.margin()
        indent = indent if label.frameWidth() else 0
    sides = label.alignment() & (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignRight)
    return max(0, indent) if sides != Qt.AlignmentFlag(0) else 0


def count_width(label: QLabel, text: str | None = None) -> int:
    """The width ``label`` needs to show ``text`` (its own text by default) whole: the text's
    advance in the label's font now, plus what QLabel keeps around it: its contents margins (a
    frame, a style sheet's padding), its margin and its indent."""

    shown = label.text() if text is None else text
    margins = label.contentsMargins()
    advance = math.ceil(QFontMetricsF(label.font()).horizontalAdvance(shown))
    extra = margins.left() + margins.right() + 2 * label.margin() + text_indent(label)
    return advance + extra


class _Count(QLabel):
    """A count that says when its font changes (the Text size, a theme, a sub row's smaller
    size), so the card can widen the count's column."""

    font_changed = Signal()

    def __init__(self, text: str, name: str) -> None:
        super().__init__(text)
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        # 0.8.62: never QLabel's own indent (half an "x" on the aligned side once a style rule
        # gives the label a frame): the column is as wide as the count, so it would cut off
        # part of the first digit (for example 22,755).
        self.setIndent(0)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.font_changed.emit()


def _label(text: str, name: str, *, wrap: bool = False, parent: QWidget | None = None) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


def _button(text: str, name: str, *, kind: str = "", icon: str = NO_ACTION_ICON) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    if kind:
        button.setProperty("kind", kind)
    if icon == NO_ACTION_ICON:
        button.setProperty("actionIcon", NO_ACTION_ICON)
    else:
        set_action_icon(button, icon, size=16)
    button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return button


class _Arrow(QWidget):
    """The dashed arrow between two stages: to the right, or down when the path is vertical."""

    def __init__(self, *, down: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._down = down
        self.setObjectName("homeDecisionArrow")
        self.setFixedSize(QSize(12, 18) if down else QSize(54, 12))

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            width = 1.75
            pen = QPen(QColor(theme_tokens(self)["line_strong"]), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            solid = QPen(pen)
            pen.setDashPattern([3 / width, 4 / width])
            painter.setPen(pen)
            if self._down:
                painter.drawLine(6, 2, 6, 14)
                painter.setPen(solid)
                painter.drawLine(2, 11, 6, 15)
                painter.drawLine(6, 15, 10, 11)
            else:
                painter.drawLine(3, 6, 49, 6)
                painter.setPen(solid)
                painter.drawLine(45, 2, 49, 6)
                painter.drawLine(49, 6, 45, 10)


class _Link(QWidget):
    """What turns one stage into the next: 'APPROVE' over the arrow, 'or keep as is' under it."""

    def __init__(self, word: str, note: str, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeDecisionLink")
        # Parented here: the arrangement not shown is out of the layout, and a widget without a
        # parent would outlive the window.
        self._word = _label(word.upper(), "homeDecisionLinkWord", parent=self)
        self._note = _label(note, "homeDecisionLinkNote", parent=self)
        self._short = _label(word.lower(), "homeDecisionLinkNote", parent=self)
        for label in (self._word, self._note):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._right = _Arrow(parent=self)
        self._down = _Arrow(down=True, parent=self)
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(2)
        self._compact = True
        self.set_compact(False)

    def set_compact(self, compact: bool) -> None:
        if compact == self._compact:
            return
        self._compact = compact
        for widget in (self._word, self._note, self._short, self._right, self._down):
            self._layout.removeWidget(widget)
            widget.hide()
        shown: tuple[QWidget, ...]
        if compact:
            self._layout.setContentsMargins(30, 3, 0, 3)
            self._layout.addWidget(self._down, 0, 0, Qt.AlignmentFlag.AlignVCenter)
            self._layout.addWidget(
                self._short, 0, 1, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
            )
            self._layout.setColumnStretch(1, 1)
            shown = (self._down, self._short)
        else:
            # Let the actual font, letter spacing and translation size the gap between cards.
            self._layout.setContentsMargins(SPACE[1], 0, SPACE[1], 0)
            self._layout.setColumnStretch(1, 0)
            self._layout.addWidget(self._word, 0, 0, Qt.AlignmentFlag.AlignHCenter)
            self._layout.addWidget(self._right, 1, 0, Qt.AlignmentFlag.AlignHCenter)
            self._layout.addWidget(self._note, 2, 0, Qt.AlignmentFlag.AlignHCenter)
            shown = (self._word, self._right, self._note)
        for widget in shown:
            widget.show()


class _Stage(QFrame):
    """One stage of the path: its icon and name, its count, what the count means, its action."""

    def __init__(
        self, key: str, name: str, shape: str, tone: str, button: QPushButton | None
    ) -> None:
        super().__init__()
        self.key = key
        self.tone = tone
        self.setObjectName("homeDecisionStage")
        self.setProperty("stage", key)
        self.setProperty("tone", tone)
        self.setProperty("idle", False)
        self.setAccessibleName(name)
        self.dot = HomeGlyph(shape, name="homeDecisionStageDot", side=28, tone=tone)
        self.name = _label(name.upper(), "homeDecisionStageName")
        self.number = _Count("—", "homeDecisionStageNumber")
        self.caption = _label(msg.HOME_READING(), "homeDecisionStageCaption", wrap=True)
        self.button = button
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(12, 12, 12, 12)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(6)
        self._head = QWidget()
        self._head.setObjectName("homeDecisionStageHead")
        head = QHBoxLayout(self._head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        head.addWidget(self.dot)
        head.addWidget(self.name, 1)
        self._compact = True
        self._stacked = False
        self.set_compact(False)

    def set_compact(self, compact: bool) -> None:
        if compact == self._compact:
            return
        self._compact = compact
        self._arrange()

    def set_stacked(self, stacked: bool) -> None:
        """On the vertical path, the action on a line of its own: the stage is too narrow for its
        count, its words and its action side by side."""

        if stacked == self._stacked:
            return
        self._stacked = stacked
        if self._compact:
            self._arrange()

    @property
    def stacked(self) -> bool:
        return self._stacked

    def one_line_width(self) -> int:
        """The width the stage needs on the vertical path with its count, its words and its
        action side by side."""

        frame = self.contentsMargins()
        spacing = self._grid.horizontalSpacing()
        words = max(self._head.minimumSizeHint().width(), self.caption.minimumSizeHint().width())
        width = frame.left() + frame.right() + 2 * _COMPACT_STAGE_MARGIN
        width += max(self.number.minimumWidth(), count_width(self.number)) + spacing + words
        if self.button is not None and not self.button.isHidden():
            width += spacing + self.button.sizeHint().width()
        return width

    def _arrange(self) -> None:
        compact = self._compact
        grid = self._grid
        parts: list[QWidget] = [self._head, self.number, self.caption]
        if self.button is not None:
            parts.append(self.button)
        for widget in parts:
            grid.removeWidget(widget)
        for column in range(3):
            grid.setColumnStretch(column, 0)
        for row in range(4):
            grid.setRowStretch(row, 0)
        self.dot.setVisible(not compact)
        if compact:
            # The panel gives the number its column's width (``DecisionsPanel._fit_counts``).
            margin = _COMPACT_STAGE_MARGIN
            grid.setContentsMargins(margin, 8, margin, 8)
            grid.addWidget(self.number, 0, 0, 2, 1, Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(self._head, 0, 1)
            grid.addWidget(self.caption, 1, 1)
            grid.setColumnStretch(1, 1)
            if self.button is not None and self._stacked:
                # Under the count and the words, so a wide count leaves it its width.
                grid.addWidget(self.button, 2, 0, 1, 2, Qt.AlignmentFlag.AlignLeft)
            elif self.button is not None:
                grid.addWidget(self.button, 0, 2, 2, 1, Qt.AlignmentFlag.AlignVCenter)
        else:
            grid.setContentsMargins(12, 12, 12, 12)
            grid.addWidget(self._head, 0, 0)
            grid.addWidget(self.number, 1, 0)
            grid.addWidget(self.caption, 2, 0)
            grid.setRowStretch(3, 1)
            grid.setColumnStretch(0, 1)
            if self.button is not None:
                grid.addWidget(self.button, 4, 0, Qt.AlignmentFlag.AlignLeft)

    def show_count(self, count: int | None, caption: str, *, idle: bool = False) -> None:
        self.number.setText("—" if count is None else msg.HOME_NUMBER(value=count))
        self.caption.setText(caption)
        if self.property("idle") != idle:
            self.setProperty("idle", idle)
            for widget in (self, self.number, self.name, self.caption):
                _repolish(widget)
            self.dot.set_tone("idle" if idle else self.tone)
        self.setAccessibleName(
            f"{self.name.text().capitalize()}: "
            + (msg.HOME_READING_NAME() if count is None else msg.HOME_NUMBER(value=count))
            + f". {' '.join(caption.split())}"
        )


class _Words(QLabel):
    """A queue's words: its name in bold, then a muted detail (theme colours, kept when the
    theme changes)."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("homeDecisionQueueWords")
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self._parts = ("", "")

    def set_parts(self, name: str, detail: str) -> None:
        self._parts = (name, detail)
        self._render()

    def plain(self) -> str:
        name, detail = self._parts
        return f"{name} · {detail}" if detail else name

    def _render(self) -> None:
        name, detail = (part.replace("&", "&amp;").replace("<", "&lt;") for part in self._parts)
        muted = theme_tokens(self)["muted"]
        strong = '<span style="font-weight:600">' + name + "</span>" if name else ""
        rest = f' <span style="color:{muted}">· {detail}</span>' if detail else ""
        self.setText(strong + rest)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.StyleChange, QEvent.Type.PaletteChange}:
            self._render()


class _QueueRow(QFrame):
    """One of the other queues: its icon, its count, what it is, and where to decide it."""

    def __init__(
        self,
        key: str,
        shape: str | None,
        tone: str,
        button: QPushButton,
        *,
        sub: bool = False,
    ) -> None:
        super().__init__()
        self.key = key
        self.setObjectName("homeDecisionQueue")
        self.setProperty("queue", key)
        self.setProperty("sub", sub)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0 if sub else 7, 0, 7)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(6)
        self._mark: QWidget
        if shape is None:
            self._mark = QWidget()
            self._mark.setObjectName("homeDecisionQueueSpacer")
            self._mark.setFixedSize(28, 1)
        else:
            self._mark = HomeGlyph(shape, name="homeDecisionQueueDot", side=28, tone=tone)
        layout.addWidget(self._mark, 0, 0)
        self.number = _Count("", "homeDecisionQueueNumber")
        self.number.setProperty("tone", tone)
        self.number.setProperty("sub", sub)
        # The panel gives every row's number the width of the widest count shown.
        self.number.setFixedWidth(COUNT_COLUMN)
        self.number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.number, 0, 1)
        self.words = _Words()
        layout.addWidget(self.words, 0, 2)
        layout.setColumnStretch(2, 1)
        self.button = button
        layout.addWidget(button, 0, 3, Qt.AlignmentFlag.AlignVCenter)
        self._layout = layout
        self._sub = sub
        self._stacked = False

    def set_stacked(self, stacked: bool) -> None:
        """The button on a line of its own: the card is too narrow for the row on one line."""

        if stacked == self._stacked:
            return
        self._stacked = stacked
        self._layout.removeWidget(self.button)
        if stacked:
            # Under the count and the words, so a wide count leaves it its width.
            self._layout.addWidget(self.button, 1, 1, 1, 2, Qt.AlignmentFlag.AlignLeft)
        else:
            self._layout.addWidget(self.button, 0, 3, Qt.AlignmentFlag.AlignVCenter)
        self.update()

    @property
    def stacked(self) -> bool:
        return self._stacked

    def one_line_width(self) -> int:
        """The width the row needs with its icon, count, words and button on one line."""

        margins = self._layout.contentsMargins()
        spacing = self._layout.horizontalSpacing()
        parts = (
            self._mark.minimumWidth(),
            self.number.minimumWidth(),
            self.words.minimumSizeHint().width(),
            self.button.sizeHint().width(),
        )
        return margins.left() + margins.right() + sum(parts) + spacing * (len(parts) - 1)

    def set_attached(self, attached: bool) -> None:
        """A sub row under its parent row (drawn with the elbow), or a row of its own when the
        parent row is not shown."""

        if attached == self._sub:
            return
        self._sub = attached
        self._layout.setContentsMargins(0, 0 if attached else 7, 0, 7)
        for widget in (self, self.number):
            widget.setProperty("sub", attached)
            _repolish(widget)
        self.update()

    def show_count(self, count: int, name: str, detail: str) -> None:
        self.number.setText(msg.HOME_NUMBER(value=count))
        self.words.set_parts(name, detail)
        self.setAccessibleName(f"{msg.HOME_NUMBER(value=count)} {self.words.plain()}")
        self.button.setAccessibleName(
            f"{self.button.text().rstrip('…')}: {msg.HOME_NUMBER(value=count)} {name}"
        )

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not self._sub:
            return
        # The elbow from the duplicate groups' icon to the past removals under them.
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QPen(QColor(theme_tokens(self)["line_strong"]), 1.5))
            # To the count's line (the first of two when the button sits under the words).
            middle = self.number.geometry().center().y() if self._stacked else self.height() / 2
            painter.drawLine(QPointF(14, 0), QPointF(14, middle - 7))
            painter.drawArc(QRectF(14, middle - 14, 14, 14), 180 * 16, 90 * 16)
            # It ends short of the count, also when the count fills its column.
            start = self.number.geometry().right() + 1 - count_width(self.number)
            painter.drawLine(QPointF(21, middle), QPointF(max(21, min(48, start - 6)), middle))


class _Spark(QWidget):
    """The last eight weeks of decisions, small: approved below, kept as is on top."""

    BAR = 7
    GAP = 3

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("homeDecisionsSpark")
        self._weeks: tuple[DecisionWeek, ...] = ()
        self.setFixedHeight(22)
        self.setFixedWidth(8 * self.BAR + 7 * self.GAP)

    def set_weeks(self, weeks: tuple[DecisionWeek, ...]) -> None:
        self._weeks = weeks
        count = max(1, len(weeks))
        self.setFixedWidth(count * self.BAR + (count - 1) * self.GAP)
        lines = [
            msg.HOME_WEEK_DETAIL(
                label=msg.HOME_DATE(date=week.monday)
                if viewing_draft()
                else week.monday.strftime("%d %b").lstrip("0"),
                approved=week.approved,
                count=week.kept,
            )
            for week in weeks
        ]
        self.setToolTip(msg.HOME_DECISIONS_WEEK() + "\n" + "\n".join(lines) if weeks else "")
        self.setAccessibleName(msg.HOME_DECISIONS_CHART() + " " + "; ".join(lines))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        weeks = self._weeks
        if not weeks:
            return
        tokens = theme_tokens(self)
        tallest = max((week.approved + week.kept for week in weeks), default=0)
        if tallest <= 0:
            return
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            height = self.height()
            for index, week in enumerate(weeks):
                left = index * (self.BAR + self.GAP)
                approved = height * week.approved / tallest
                kept = height * week.kept / tallest
                if week.approved:
                    approved = max(1.0, approved)
                if week.kept:
                    kept = max(1.0, kept)
                painter.setBrush(QColor(tokens["accent"]))
                painter.drawRect(QRectF(left, height - approved, self.BAR, approved))
                painter.setBrush(QColor(tokens["line_strong"]))
                painter.drawRoundedRect(
                    QRectF(left, height - approved - kept, self.BAR, kept), 1.5, 1.5
                )


class DecisionsPanel(QFrame):
    """Your decisions: the path To review → Approved → Written, the other queues, the footer."""

    analytics_requested = Signal()
    # "review", "duplicates", "past_removals", "intake", "checkup" and (0.8.63)
    # "integrity_recheck" (Home's destinations).
    destination_requested = Signal(str)
    # Review's Apply confirmation for the approved changes.
    apply_requested = Signal()
    activity_requested = Signal()
    decode_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, defer_build: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("homeDecisions")
        self.setAccessibleName(msg.HOME_DECISIONS())
        # Preferred: its height follows its width (the path wraps and turns), never a height
        # hint measured at another width.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        # Its own minimum, not its contents': the path turns vertical under ``COMPACT_WIDTH``
        # (``resizeEvent``), so the wide arrangement never holds the card wider than its column.
        self.setMinimumWidth(MINIMUM_WIDTH)
        self._to_review: int | None = None
        self._approved: int | None = None
        self._oldest: datetime | None = None
        self._written: int | None = None
        self._trend_days = 7
        self._queues: dict[str, int | None] = dict.fromkeys(
            (
                "duplicates",
                "past_removals",
                "damaged",
                "outdated",
                "measured_suggestions",
                "intake",
                "checkup",
            ),
            None,
        )
        self._undecodable = 0
        self._checkup_at: datetime | None = None
        self._checkup_largest = ""
        self._pace_value: ReviewPace | None = None
        self._bulk_value: BulkReviewPace | None = None
        self._apply_reason = ""
        self._apply_note = ""
        self._compact = False
        # The narrowest width the wide arrangement fits, measured while it is shown: the path
        # turns vertical below it (and never above ``COMPACT_WIDTH``), so the wide path is never
        # squeezed narrower than its contents.
        self._wide_minimum = COMPACT_WIDTH
        self._widgets_ready = False
        # Narrowing must move the buttons before Qt paints the smaller card. A change of
        # height while moving them must not start a second layout inside the first.
        self._fitting_width = False
        self._width_timer = QTimer(self)
        self._width_timer.setSingleShot(True)
        self._width_timer.setInterval(0)
        self._width_timer.timeout.connect(self._follow_width)

        if not defer_build:
            for _ in self.build_widgets():
                pass

    def build_widgets(self) -> Generator[None, None, None]:
        """Build the card's hidden widgets in parts before Home places it."""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())
        self._flow = self._build_flow()
        outer.addWidget(self._flow)
        yield
        self._estimate_row = QWidget()
        self._estimate_row.setObjectName("homeDecisionsEstimateRow")
        estimate = QHBoxLayout(self._estimate_row)
        estimate.setContentsMargins(18, 10, 18, 0)
        estimate.setSpacing(6)
        estimate.addWidget(HomeGlyph("stopwatch", name="homeDecisionsMark", side=14, share=0.93), 0)
        self.estimate = _label("", "homeDecisionsEstimate", wrap=True)
        estimate.addWidget(self.estimate, 1)
        self._estimate_row.hide()
        outer.addWidget(self._estimate_row)
        self._empty = self._build_empty()
        outer.addWidget(self._empty)
        self._queues_box = self._build_queues()
        outer.addWidget(self._queues_box)
        yield
        outer.addWidget(self._build_footer())
        self._widgets_ready = True
        self._render()

    # Building ----------------------------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("homeDecisionsHeader")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(10)
        title = _label(msg.HOME_DECISIONS(), "homePanelHeading")
        layout.addWidget(title)
        self._tagline = _label(msg.HOME_TAGLINE(), "homeDecisionsTagline")
        layout.addWidget(self._tagline, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)
        analytics = _button(
            msg.HOME_ANALYTICS(), "homeDecisionsAnalyticsButton", kind="quiet", icon="chart"
        )
        analytics.setAccessibleName(msg.HOME_OPEN_ANALYTICS())
        analytics.setToolTip(msg.HOME_DECISION_TIP())
        analytics.clicked.connect(self.analytics_requested)
        layout.addWidget(analytics)
        return header

    def _build_flow(self) -> QWidget:
        flow = QWidget()
        flow.setObjectName("homeDecisionsFlow")
        flow.setAccessibleName(msg.HOME_FLOW())
        self.review_button = _button(
            msg.HOME_START_REVIEW(), "homeDecisionsReviewButton", kind="primary"
        )
        self.review_button.setToolTip(msg.HOME_REVIEW_TIP())
        self.review_button.clicked.connect(lambda: self.destination_requested.emit("review"))
        self.apply_button = _button(msg.HOME_APPLY_OPEN(), "homeDecisionsApplyButton", kind="write")
        self.apply_button.setProperty("writeAction", True)
        self.apply_button.clicked.connect(self.apply_requested)
        self.activity_button = _button(
            msg.HOME_VIEW_ACTIVITY(), "homeDecisionsActivityButton", kind="quiet"
        )
        self.activity_button.setToolTip(msg.HOME_VIEW_TIP())
        self.activity_button.clicked.connect(self.activity_requested)
        self.review_stage = _Stage(
            "review", msg.HOME_TO_REVIEW(), "checklist", "accent", self.review_button
        )
        self.approved_stage = _Stage(
            "approved", msg.STATE_APPROVED(), "pencil", "write", self.apply_button
        )
        self.written_stage = _Stage(
            "written", msg.HOME_WRITTEN_LABEL(), "check_circle", "ok", self.activity_button
        )
        for stage in (self.review_stage, self.approved_stage, self.written_stage):
            stage.number.font_changed.connect(self._fit_counts)
        self._links = (
            _Link(msg.APPROVE(), msg.HOME_OR_KEEP() if viewing_draft() else "or keep\nas is"),
            _Link(msg.APPLY(), msg.HOME_BACKUPS() if viewing_draft() else "with\nbackups"),
        )
        self._flow_layout = QGridLayout(flow)
        self._flow_layout.setContentsMargins(18, 4, 18, 0)
        self._flow_layout.setSpacing(0)
        self._arrange_flow()
        return flow

    def _arrange_flow(self) -> None:
        grid = self._flow_layout
        parts: tuple[QWidget, ...] = (
            self.review_stage,
            self._links[0],
            self.approved_stage,
            self._links[1],
            self.written_stage,
        )
        for widget in parts:
            grid.removeWidget(widget)
        for index in range(5):
            grid.setColumnStretch(index, 0)
        for widget in parts:
            if isinstance(widget, _Stage | _Link):
                widget.set_compact(self._compact)
        if self._compact:
            for index, widget in enumerate(parts):
                grid.addWidget(widget, index, 0)
            grid.setColumnStretch(0, 1)
        else:
            for index, widget in enumerate(parts):
                grid.addWidget(widget, 0, index)
            for index in (0, 2, 4):
                grid.setColumnStretch(index, 1)

    def _build_empty(self) -> QWidget:
        empty = QWidget()
        empty.setObjectName("homeDecisionsEmpty")
        layout = QHBoxLayout(empty)
        layout.setContentsMargins(18, 4, 18, 14)
        layout.setSpacing(12)
        layout.addWidget(
            HomeGlyph("check_circle", name="homeDecisionQueueDot", side=36, tone="ok"),
            0,
            Qt.AlignmentFlag.AlignTop,
        )
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(_label(msg.HOME_NOTHING_WAITING(), "homeDecisionsEmptyTitle"))
        words.addWidget(_label(msg.HOME_NEW_PROPOSALS(), "homeDecisionsEmptyDetail", wrap=True))
        layout.addLayout(words, 1)
        empty.hide()
        return empty

    def _build_queues(self) -> QWidget:
        box = QWidget()
        box.setObjectName("homeDecisionsQueues")
        box.setAccessibleName(msg.HOME_ALSO_WAITING())
        layout = QVBoxLayout(box)
        layout.setContentsMargins(34, 14, 18, 12)
        layout.setSpacing(0)
        heading = _label(msg.HOME_ALSO_WAITING().upper(), "homeDecisionsQueuesLabel")
        heading.setContentsMargins(0, 0, 0, 6)
        layout.addWidget(heading)

        def open_button(
            text: str, name: str, destination: str, *, quiet: bool = False
        ) -> QPushButton:
            button = _button(text, name, kind="quiet" if quiet else "")
            if destination == "decode":
                button.clicked.connect(self.decode_requested)
            else:
                button.clicked.connect(
                    lambda _checked=False, where=destination: self.destination_requested.emit(where)
                )
            return button

        self._queue_rows: dict[str, _QueueRow] = {
            "duplicates": _QueueRow(
                "duplicates",
                "copies",
                "neutral",
                open_button(msg.HOME_DUPLICATES(), "homeDecisionsDuplicatesButton", "duplicates"),
            ),
            "past_removals": _QueueRow(
                "past_removals",
                None,
                "neutral",
                open_button(
                    msg.HOME_REVIEW_OPEN(),
                    "homeDecisionsPastRemovalsButton",
                    "past_removals",
                    quiet=True,
                ),
                sub=True,
            ),
            "damaged": _QueueRow(
                "damaged",
                "warning",
                "danger",
                open_button(msg.HOME_SHOW_FILES(), "homeDecisionsDamagedButton", "decode"),
            ),
            # 0.8.63: saved verdicts from an older version of the integrity audit.
            "outdated": _QueueRow(
                "outdated",
                "history",
                "neutral",
                open_button(
                    msg.HOME_CHECK_AGAIN(), "homeDecisionsOutdatedButton", "integrity_recheck"
                ),
            ),
            # 0.8.64: BPM and key suggestions the overnight measurement left to review.
            "measured_suggestions": _QueueRow(
                "measured_suggestions",
                "tag",
                "neutral",
                open_button(
                    msg.HOME_REVIEW_OPEN(),
                    "homeDecisionsMeasuredSuggestionsButton",
                    "overnight_suggestions",
                ),
            ),
            "intake": _QueueRow(
                "intake",
                "inbox",
                "neutral",
                open_button(msg.HOME_OPEN_INTAKE(), "homeDecisionsIntakeButton", "intake"),
            ),
            "checkup": _QueueRow(
                "checkup",
                "pulse",
                "neutral",
                open_button(msg.HOME_OPEN_CHECKUP(), "homeDecisionsCheckupButton", "checkup"),
            ),
        }
        for row in self._queue_rows.values():
            row.hide()
            row.number.font_changed.connect(self._fit_counts)
            layout.addWidget(row)
        box.hide()
        return box

    def _build_footer(self) -> QWidget:
        footer = QFrame()
        footer.setObjectName("homeDecisionsFooter")
        layout = QVBoxLayout(footer)
        layout.setContentsMargins(18, 10, 18, 12)
        layout.setSpacing(6)
        self._footer_top = QGridLayout()
        self._footer_top.setContentsMargins(0, 0, 0, 0)
        self._footer_top.setHorizontalSpacing(12)
        self._footer_top.setVerticalSpacing(6)
        self._pace_group = QWidget()
        self._pace_group.setObjectName("homeDecisionsPace")
        pace = QHBoxLayout(self._pace_group)
        pace.setContentsMargins(0, 0, 0, 0)
        pace.setSpacing(12)
        mark = QHBoxLayout()
        mark.setSpacing(6)
        mark.addWidget(HomeGlyph("stopwatch", name="homeDecisionsFooterMark", side=16, share=1.0))
        mark.addWidget(_label(msg.HOME_PACE(), "homeDecisionsFooterLabel"))
        pace.addLayout(mark)
        # 0.8.58: one figure for decisions made one at a time and one for bulk
        # actions, each shown once it has enough recent decisions.
        self._pace = QLabel()
        self._pace.setObjectName("homeApprovalPace")
        self._pace.setTextFormat(Qt.TextFormat.RichText)
        self._pace.setWordWrap(viewing_draft())
        self._pace.hide()
        pace.addWidget(self._pace)
        self._pace_dot = _label("·", "homeDecisionsFooterDot")
        self._pace_dot.hide()
        pace.addWidget(self._pace_dot)
        self._bulk_pace = QLabel()
        self._bulk_pace.setObjectName("homeBulkApprovalPace")
        self._bulk_pace.setTextFormat(Qt.TextFormat.RichText)
        self._bulk_pace.setWordWrap(viewing_draft())
        self._bulk_pace.hide()
        pace.addWidget(self._bulk_pace)
        self._pace_group.hide()
        self._weeks_group = QWidget()
        self._weeks_group.setObjectName("homeDecisionsWeeksGroup")
        weeks = QHBoxLayout(self._weeks_group)
        weeks.setContentsMargins(0, 0, 0, 0)
        weeks.setSpacing(10)
        self._spark = _Spark()
        weeks.addWidget(self._spark, 0, Qt.AlignmentFlag.AlignBottom)
        self._weeks_text = _label(msg.HOME_NONE_MANUAL(), "homeDecisionsWeeks", wrap=True)
        weeks.addWidget(self._weeks_text, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(self._footer_top)
        accuracy_row = QHBoxLayout()
        accuracy_row.setSpacing(5)
        accuracy_row.addWidget(
            HomeGlyph("target", name="homeDecisionsAccuracyMark", side=14, tone="ok", share=0.93),
            0,
            Qt.AlignmentFlag.AlignTop,
        )
        accuracy = _label(messages_home.ACCURACY(), "homeAccuracyRefit", wrap=True)
        accuracy.setToolTip(messages_home.ACCURACY_TIP())
        accuracy_row.addWidget(accuracy, 1)
        layout.addLayout(accuracy_row)
        self._arrange_footer()
        return footer

    def _arrange_footer(self) -> None:
        grid = self._footer_top
        for widget in (self._pace_group, self._weeks_group):
            grid.removeWidget(widget)
        grid.addWidget(self._pace_group, 0, 0, Qt.AlignmentFlag.AlignLeft)
        # One line beside the pace when wide; wrapped on a line of its own when narrow.
        self._wrap_weeks()
        if self._compact:
            grid.addWidget(self._weeks_group, 1, 0, Qt.AlignmentFlag.AlignLeft)
            grid.setColumnStretch(1, 0)
        else:
            grid.addWidget(self._weeks_group, 0, 2, Qt.AlignmentFlag.AlignRight)
            grid.setColumnStretch(1, 1)

    def _wrap_weeks(self) -> None:
        """Only the sentence of an empty footer wraps: "12 decided in 8 weeks" stays one line."""

        self._weeks_text.setWordWrap(self._compact and self._spark.isHidden())

    # Width ---------------------------------------------------------------------------------

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if (
            self._widgets_ready
            and self.width() < self._wide_minimum
            and event.oldSize().width() != self.width()
            and not self._fitting_width
        ):
            self._fitting_width = True
            try:
                self._follow_width()
                # Qt assigned the previous columns their smaller widths before this event.
                # Give the rows their new widths before the first paint at this size.
                self._flow_layout.activate()
                for stage in (self.review_stage, self.approved_stage, self.written_stage):
                    stage._grid.activate()
            finally:
                self._fitting_width = False
        self._width_timer.start()

    def event(self, event: QEvent) -> bool:
        # New contents can widen the wide arrangement: measure again once they're laid out.
        if event.type() == QEvent.Type.LayoutRequest:
            self._width_timer.start()
        return super().event(event)

    def _follow_width(self) -> None:
        if not self._widgets_ready:
            return
        if not self._compact:
            self._wide_minimum = max(COMPACT_WIDTH, self.minimumSizeHint().width())
        compact = self.width() < self._wide_minimum
        if compact != self._compact:
            self._compact = compact
            self._tagline.setVisible(not compact)
            self._arrange_flow()
            self._arrange_footer()
            self._fit_counts()
        else:
            self._place_buttons()

    @property
    def compact(self) -> bool:
        return self._compact

    # Facts ---------------------------------------------------------------------------------

    def set_pipeline(self, to_review: int, approved: int) -> None:
        self._to_review, self._approved = max(0, to_review), max(0, approved)
        self._render()

    def set_oldest_proposal(self, value: datetime | None) -> None:
        self._oldest = value
        self._render()

    def set_written(self, count: int | None, days: int) -> None:
        self._written, self._trend_days = count, days
        self._render()

    def set_queue(self, key: str, count: int | None) -> None:
        """A queue's count (``duplicates``, ``past_removals``, ``intake``); None is unknown."""

        self._queues[key] = count
        self._render()

    def set_damaged(self, damaged: int | None, undecodable: int = 0) -> None:
        """Files that failed the full decode check, and how many of them can't be decoded."""

        self._queues["damaged"] = damaged
        self._undecodable = undecodable
        self._render()

    def set_checkup(
        self, findings: int | None, checked_at: datetime | None, largest: str = ""
    ) -> None:
        self._queues["checkup"] = findings
        self._checkup_at = checked_at
        self._checkup_largest = largest
        self._render()

    def set_apply_state(self, reason: str = "", note: str = "") -> None:
        """Why Apply can't write now (Safe Mode, a running write: disabled, with the reason in
        its tooltip), or what it will do (a read-only window)."""

        self._apply_reason, self._apply_note = reason, note
        self._render()

    def set_pace(self, pace: ReviewPace | None, bulk: BulkReviewPace | None = None) -> None:
        self._pace_value, self._bulk_value = pace, bulk
        self._pace.setVisible(pace is not None)
        if pace is not None:
            time = msg.HOME_SECONDS(seconds=_seconds(pace.seconds_per_decision))
            label = single_pace_text(pace)
            self._pace.setText(msg.HOME_ONE_TIME(time=f"<b>{time}</b>"))
            self._pace.setAccessibleName(label)
            self._pace.setToolTip(msg.HOME_SINGLE_TIP(pace=label, count=pace.qualifying_decisions))
        self._bulk_pace.setVisible(bulk is not None)
        if bulk is not None:
            time = msg.HOME_SECONDS(seconds=_seconds(bulk.seconds_per_batch))
            label = bulk_pace_text(bulk)
            self._bulk_pace.setText(
                msg.HOME_BATCH_TIME(time=f"<b>{time}</b>", count=bulk.decisions_per_batch)
            )
            self._bulk_pace.setAccessibleName(label)
            self._bulk_pace.setToolTip(
                msg.HOME_BULK_TIP(
                    pace=label, count=bulk.qualifying_batches, size=bulk.decisions_per_batch
                )
            )
        self._pace_dot.setVisible(pace is not None and bulk is not None)
        self._pace_group.setVisible(pace is not None or bulk is not None)
        self._render()

    def set_weeks(self, weeks: tuple[DecisionWeek, ...]) -> None:
        self._spark.set_weeks(weeks)
        approved = sum(week.approved for week in weeks)
        kept = sum(week.kept for week in weeks)
        total = approved + kept
        self._spark.setVisible(total > 0)
        self._weeks_text.setText(
            msg.HOME_DECIDED(total=total, n=len(weeks)) if total else msg.HOME_NONE_MANUAL()
        )
        self._wrap_weeks()
        self._weeks_text.setToolTip(
            msg.HOME_DECIDED_TIP(approved=approved, count=kept) if total else ""
        )

    # Showing ---------------------------------------------------------------------------------

    @property
    def reading(self) -> bool:
        return self._to_review is None

    def _render(self) -> None:
        to_review, approved = self._to_review, self._approved
        reading = to_review is None or approved is None
        # Review: the count, the oldest proposal's age, Start review; "All reviewed" at 0.
        if to_review is None:
            self.review_stage.show_count(None, msg.HOME_READING_PROPOSALS())
            self.review_button.hide()
        elif to_review == 0:
            self.review_stage.show_count(
                0, f"{msg.HOME_ALL_REVIEWED()}\n{msg.HOME_AFTER_RESEARCH()}"
            )
            self.review_stage.dot.set_shape("check")
            self.review_button.hide()
        else:
            self.review_stage.dot.set_shape("checklist")
            oldest = (
                msg.HOME_OLDEST(age=_age(self._oldest))
                if self._oldest is not None
                else msg.HOME_WAITING()
            )
            noun = msg.HOME_PROPOSALS(n=to_review)
            self.review_stage.show_count(to_review, f"{noun}\n{oldest}")
            self.review_button.show()
        # Approved: ready to write, the amber Apply; greyed at 0.
        if approved is None:
            self.approved_stage.show_count(None, msg.HOME_READING_APPROVALS())
            self.apply_button.hide()
        elif approved == 0:
            self.approved_stage.show_count(0, msg.HOME_QUEUE_HINT(), idle=True)
            self.apply_button.hide()
        else:
            batch = approved
            noun = msg.HOME_READY(n=approved)
            self.approved_stage.show_count(approved, f"{noun}\n{msg.HOME_NOT_WRITTEN()}")
            self.apply_button.setText(msg.HOME_APPLY_COUNT(count=batch))
            self.apply_button.setAccessibleName(msg.HOME_APPLY_NAME(n=batch))
            self.apply_button.setEnabled(not self._apply_reason)
            self.apply_button.setToolTip(
                self._apply_reason or self._apply_note or msg.HOME_APPLY_TIP()
            )
            self.apply_button.show()
        # Written counts songs with changes still in place during the trend period.
        days = self._trend_days
        if self._written is None:
            self.written_stage.show_count(
                None, f"{msg.HOME_LAST_PERIOD(days=days).lower()}\n{msg.HOME_READING_LOWER()}"
            )
        else:
            self.written_stage.show_count(
                self._written, f"{msg.HOME_LAST_PERIOD(days=days).lower()}\n{msg.HOME_EACH_UNDO()}"
            )
        # The other queues; one at 0 drops out.
        shown = 0
        self._queue_rows["past_removals"].set_attached(bool(self._queues.get("duplicates")))
        for key, row in self._queue_rows.items():
            count = self._queues.get(key)
            row.setVisible(bool(count))
            if not count:
                continue
            shown += 1
            row.show_count(count, *self._queue_words(key, count))
        self._queues_box.setVisible(bool(shown))
        nothing = (
            not reading
            and to_review == 0
            and approved == 0
            and not shown
            and not any(self._queues.values())
        )
        self._empty.setVisible(nothing)
        self._flow.setVisible(not nothing)
        estimate = (
            None
            if reading or to_review is None
            else review_estimate(to_review, self._pace_value, self._bulk_value)
        )
        self._estimate_row.setVisible(estimate is not None and not nothing)
        self.estimate.setText(estimate or "")
        self._fit_counts()

    def _fit_counts(self) -> None:
        """Give each count column the width of its widest count shown, in the fonts the counts
        have now: every queue row's number, and on the vertical path the stages' numbers (side
        by side, each stage's number takes its own width)."""

        rows = getattr(self, "_queue_rows", None)
        if rows is None:  # Still building.
            return
        shown = [row.number for row in rows.values() if not row.isHidden()]
        width = max([COUNT_COLUMN, *(count_width(number) for number in shown)])
        for row in rows.values():
            if row.number.minimumWidth() != width or row.number.maximumWidth() != width:
                row.number.setFixedWidth(width)
                row.update()
        stages = (self.review_stage, self.approved_stage, self.written_stage)
        widest = max([COUNT_COLUMN, *(count_width(stage.number) for stage in stages)])
        minimum = widest if self._compact else 0
        for stage in stages:
            if stage.number.minimumWidth() != minimum:
                stage.number.setMinimumWidth(minimum)
        self._place_buttons()

    def _place_buttons(self) -> None:
        """Each queue row, and each stage on the vertical path, puts its button on a line of
        its own when the card is too narrow for it beside the count and the words (wide counts,
        Large text, the narrowest card). Use the card's new width even when Qt has yet to
        move the individual rows."""

        box = getattr(self, "_queues_box", None)
        layout = box.layout() if isinstance(box, QWidget) else None
        if layout is None:  # Still building.
            return
        queues = layout.contentsMargins()
        flow = self._flow_layout.contentsMargins()
        row_width = self.width() - queues.left() - queues.right()
        for row in self._queue_rows.values():
            row.set_stacked(row.one_line_width() > row_width)
        stage_width = self.width() - flow.left() - flow.right()
        for stage in (self.review_stage, self.approved_stage, self.written_stage):
            stage.set_stacked(self._compact and stage.one_line_width() > stage_width)

    def _queue_words(self, key: str, count: int) -> tuple[str, str]:
        if key == "duplicates":
            return (
                msg.HOME_DUPLICATE_GROUP(n=count),
                msg.HOME_CHOOSE_COPY(),
            )
        if key == "past_removals":
            return (
                msg.HOME_PAST_REMOVAL(n=count),
                msg.HOME_COMPARED(),
            )
        if key == "damaged":
            detail = msg.HOME_DECODE_FAILED()
            if self._undecodable:
                detail += ", " + msg.HOME_UNDECODABLE(n=self._undecodable)
            return (msg.HOME_DAMAGED(n=count), detail)
        if key == "outdated":
            return (
                msg.HOME_OUTDATED(n=count),
                msg.HOME_INTEGRITY(),
            )
        if key == "measured_suggestions":
            return (
                msg.HOME_SUGGESTIONS(n=count),
                msg.HOME_MEASURED(),
            )
        if key == "intake":
            return (msg.HOME_IN_INTAKE(), msg.HOME_INTAKE_DETAIL())
        detail = (
            msg.HOME_CHECKED(age=_age(self._checkup_at)) if self._checkup_at is not None else ""
        )
        if self._checkup_largest:
            if self._checkup_at is not None:
                detail += " · "
            detail += msg.HOME_LARGEST(label=self._checkup_largest)
        return (msg.HOME_FINDING(n=count), detail)

    # Tests and the tour -------------------------------------------------------------------

    def queue_rows(self) -> dict[str, QWidget]:
        return dict(self._queue_rows)

    @property
    def empty_shown(self) -> bool:
        return not self._empty.isHidden()


def _age(moment: datetime | None) -> str:
    """'9 days ago', '7 h ago', lower case (Home's ``freshness``)."""

    return "" if moment is None else freshness(moment).lower()


__all__ = [
    "ACCURACY_TEXT",
    "COMPACT_WIDTH",
    "DecisionsPanel",
    "bulk_pace_text",
    "duration_text",
    "review_estimate",
    "single_pace_text",
]
