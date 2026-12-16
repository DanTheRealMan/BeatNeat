"""The journal's times in the user's own date and time format (0.8.37, part RD2: V-13).

Activity says "9:39 AM" and Home "today 9:39 AM", in the Windows short formats of the user's
locale; the journal (Activity > All journal entries) said "2026-11-21 09:39". A journal table now
shows the Windows short date and short time, in local time ("11/21/2026 9:39 AM" in US English),
with the exact moment (seconds included) in the cell's tool tip.

A localized date does not sort as text ("11/21/2026" after "11/3/2026" in some locales, before it in
others), so the cell (``JournalTimeItem``) sorts by the moment itself: a table that sorts its own
rows (``QStandardItemModel.sort`` calls ``QStandardItem.__lt__``) keeps them in time order, and the
tables whose database read sorts them are unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime

from PySide6.QtCore import QDate, QLocale, Qt, QTime
from PySide6.QtGui import QStandardItem

from beatneat.ui.window_text import local_stamp


def short_time_text(moment: datetime) -> str:
    """A moment's local time of day in the user's Windows short time format ("2:35 PM" in US
    English, "14:35" where the user chose a 24-hour clock); a naive value is UTC (0.8.59: Home's
    Running and next and Configuration and health, like the rest of Home)."""

    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    local = aware.astimezone()
    return QLocale.system().toString(
        QTime(local.hour, local.minute, local.second), QLocale.FormatType.ShortFormat
    )


def journal_time_text(moment: datetime) -> str:
    """A stored moment as the user's short date and short time, local time ("11/21/2026 9:39
    AM"); a naive value is UTC (SQLite returns the stored text without its offset)."""

    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    local = aware.astimezone()
    locale = QLocale.system()
    day = locale.toString(QDate(local.year, local.month, local.day), QLocale.FormatType.ShortFormat)
    time = locale.toString(
        QTime(local.hour, local.minute, local.second), QLocale.FormatType.ShortFormat
    )
    return f"{day} {time}"


class JournalTimeItem(QStandardItem):
    """A journal row's time: shown in the user's format, sorted by the moment."""

    def __init__(self, moment: datetime) -> None:
        super().__init__(journal_time_text(moment))
        aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
        self.moment = aware
        self.setData(local_stamp(moment, seconds=True), Qt.ItemDataRole.ToolTipRole)

    def __lt__(self, other: QStandardItem) -> bool:
        if isinstance(other, JournalTimeItem):
            return self.moment < other.moment
        return bool(super().__lt__(other))


__all__ = ["JournalTimeItem", "journal_time_text"]
