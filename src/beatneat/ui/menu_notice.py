"""The box above "Collapse menu" that says a problem in words (0.9.13).

It repeats what Needs you says and never counts for itself: ``menu_notice`` reads the same rows
and the same summary as the Needs you buttons (``ui/needs_you.py``). In the narrow menu the same
answer is a sign on Home. A click opens Home at Configuration and health, where every need
stands with its own button; the box itself starts nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QFont,
    QFontMetrics,
    QPainter,
    QPaintEvent,
    QPen,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import QPushButton, QWidget

from beatneat.ui import review_messages as words
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.home_configuration_panel import check_name
from beatneat.ui.home_dashboard import StatusRow, ordered_needs
from beatneat.ui.menu_layout import MenuSizes
from beatneat.ui.menu_list import menu_font
from beatneat.ui.menu_marks import MenuState, draw_exclamation, draw_lock
from beatneat.ui.needs_you import NeedsSummary
from beatneat.ui.shell_banners import split_detail
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.window_banners import BACKUP_PROBLEM, WRITER_KEY

# The row and the notice that say this window can only read.
_WRITING: Final = "Writing"
_BACKUPS: Final = "backups"
_TIP_LINES: Final = 6
# The least room right of the words.
_RIGHT: Final = 5


@dataclass(frozen=True, slots=True)
class MenuNotice:
    """What the menu says about the program's state ("" says nothing)."""

    state: MenuState = ""
    count: int = 0
    title: str = ""
    detail: str = ""
    # What a screen reader says after "Home".
    spoken: str = ""
    tooltip: str = ""


def _only_reads(row: StatusRow) -> bool:
    return (row.label == _WRITING or row.banner == WRITER_KEY) and not row.failing


def _about_backups(row: StatusRow) -> bool:
    return row.destination == _BACKUPS or row.banner == BACKUP_PROBLEM


def menu_notice(
    rows: tuple[StatusRow, ...], summary: NeedsSummary, *, writer: str = "", last_copy: str = ""
) -> MenuNotice:
    """The menu's answer from the rows and the summary of Needs you.

    ``writer`` says who is writing while this window can only read, and ``last_copy`` how old
    the last database backup is ("Last copy 3 days old")."""

    needs = ordered_needs(rows)
    if not needs:
        return MenuNotice()
    heading = summary.heading
    titles = [row.need or check_name(row) for row in needs]
    lines = [f"• {title}" for title in titles[:_TIP_LINES]]
    if len(titles) > len(lines):
        lines.append(f"• {words.ALERTS_MORE(n=len(titles) - len(lines))}")
    tooltip = "\n".join((heading, *lines, words.NAV_NOTICE_TIP()))
    first = needs[0]
    if first.failing:
        if _about_backups(first) and last_copy:
            detail = last_copy
        elif len(needs) > 1:
            detail = heading
        else:
            detail = first.due or split_detail(first.why or first.detail)[0]
        return MenuNotice(
            "failed", summary.needs, titles[0], detail, f"{titles[0]}, {heading}", tooltip
        )
    if all(map(_only_reads, needs)):
        return MenuNotice(
            "read_only",
            summary.needs,
            words.HOME_READONLY(),
            writer,
            words.NAV_ONLY_READS(),
            "\n".join(filter(None, (words.HOME_READONLY_NEED(), writer, words.NAV_NOTICE_TIP()))),
        )
    detail = titles[0] if len(needs) == 1 else ", ".join(map(check_name, needs))
    return MenuNotice("attention", summary.needs, heading, detail, heading, tooltip)


def _lines(text: str, font: QFont, width: int, most: int) -> list[str]:
    """``text`` in at most ``most`` lines; what does not fit ends in an ellipsis."""

    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    found: list[str] = []
    layout.beginLayout()
    while len(found) < most:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(1, width))
        start, length = line.textStart(), line.textLength()
        if len(found) == most - 1 and start + length < len(text):
            rest = text[start:]
            found.append(QFontMetrics(font).elidedText(rest, Qt.TextElideMode.ElideRight, width))
            break
        found.append(text[start : start + length].strip())
    layout.endLayout()
    return found


class MenuNoticeBox(QPushButton):
    """The notice as a button of the wide menu."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("navigationNotice")
        self.setProperty("actionIcon", "none")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # The outline marks the keyboard's place, so a click with the mouse takes no focus.
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.notice = MenuNotice()
        self._sizes = MenuSizes.of(10.0, narrow=False)
        self._base = QFont(self.font())
        self._title: list[str] = []
        self._detail: list[str] = []
        self.short = False
        self.hide()

    def show_notice(self, notice: MenuNotice) -> bool:
        """Follow the notice; whether anything changed."""

        if notice == self.notice:
            return False
        self.notice = notice
        self.setAccessibleName(". ".join(filter(None, (notice.title, notice.detail))))
        self.setAccessibleDescription(words.NAV_NOTICE_TIP())
        self.setToolTip(notice.tooltip)
        self.update()
        return True

    def fit(self, base: QFont, sizes: MenuSizes, width: int, *, short: bool) -> int:
        """Break the words for a box ``width`` pixels wide; returns its height.

        ``short`` is the one line that stays where the window is too low for the whole box."""

        self._base = QFont(base)
        self._sizes = sizes
        self.short = short
        room = width - 2 - self._px(10) - self._px(15) - self._px(8) - self._px(_RIGHT)
        self._title = _lines(self.notice.title, self._title_font(), room, 1 if short else 3)
        self._detail = [] if short else _lines(self.notice.detail, self._detail_font(), room, 2)
        around = self._px(5) * 2 if short else self._px(7) + self._px(8)
        self.update()
        return 2 + around + self._px(18) * len(self._title) + self._px(16) * len(self._detail)

    @property
    def title_lines(self) -> tuple[str, ...]:
        """The title as the box shows it."""

        return tuple(self._title)

    def _px(self, value: float) -> int:
        return max(1, round(value * self._sizes.scale))

    def _title_font(self) -> QFont:
        return menu_font(self._base, strong=True)

    def _detail_font(self) -> QFont:
        return menu_font(self._base, 0.9)

    def sizeHint(self) -> QSize:
        return QSize(self.minimumWidth(), self.minimumHeight())

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 0)

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        colours = theme_tokens(self)
        quiet = self.notice.state == "read_only"
        tone = QColor(colours["text2" if quiet else "danger"])
        focused = self.hasFocus()
        line = 2 if focused or self.underMouse() else 1
        edge = colours["focus"] if focused else colours["line_strong" if quiet else "danger"]
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(edge), line))
            painter.setBrush(QColor(colours["raised" if quiet else "danger_bg"]))
            inset = line / 2
            radius = self._sizes.box_radius - inset
            painter.drawRoundedRect(
                QRectF(self.rect()).adjusted(inset, inset, -inset, -inset), radius, radius
            )
            left = 1 + self._px(10)
            top = 1 + self._px(5 if self.short else 7)
            side = self._px(15)
            icon = QRectF(left, top + self._px(18) - side - 2 * self._sizes.scale, side, side)
            if quiet:
                draw_lock(painter, icon, tone)
            else:
                unit = side / 24
                painter.setPen(QPen(tone, 2 * unit))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(
                    QPointF(icon.center().x(), icon.center().y()), 8.5 * unit, 8.5 * unit
                )
                small = icon.adjusted(4 * unit, 4 * unit, -4 * unit, -4 * unit)
                draw_exclamation(painter, small, tone, 3)
            left += side + self._px(8)
            width = self.width() - left - self._px(_RIGHT)
            for texts, font, ink, height in (
                (self._title, self._title_font(), "text", self._px(18)),
                (self._detail, self._detail_font(), "text2", self._px(16)),
            ):
                painter.setFont(font)
                painter.setPen(QColor(colours[ink]))
                for text in texts:
                    painter.drawText(
                        QRectF(left, top, width, height),
                        int(
                            Qt.AlignmentFlag.AlignLeft
                            | Qt.AlignmentFlag.AlignVCenter
                            | Qt.TextFlag.TextDontClip
                        ),
                        text,
                    )
                    top += height


__all__ = ["MenuNotice", "MenuNoticeBox", "menu_notice"]
