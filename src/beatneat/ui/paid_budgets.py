"""The draft caps alongside recorded usage. The worker never touches a widget."""

from collections.abc import Callable
from queue import Empty, SimpleQueue
from threading import Thread
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.ai_evidence_runs import spend_summary
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.ui import messages_pages as words


def _money(amount: float | None) -> str:
    if amount is None:
        return words.PAID_OFF()
    # A prepaid lookup can be a fraction of a cent. Never round the balance up.
    whole, fraction = f"{amount:.6f}".split(".")
    return f"${whole}.{fraction.rstrip('0').ljust(2, '0')}"


def compare_budgets(
    parent: QWidget, sessions: SessionFactory, settings: UserSettings, open_audd: Callable[[], None]
) -> None:
    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(words.PAID_COMPARE())
    dialog.setAccessibleName(dialog.windowTitle())
    layout = QVBoxLayout(dialog)
    note = QLabel(words.PAID_INFO())
    note.setWordWrap(True)
    layout.addWidget(note)
    status = QLabel(words.PAID_CHECK())
    status.setWordWrap(True)
    layout.addWidget(status)
    from beatneat.ui.table_fit import explain_cut_titles

    table = QTableWidget(4, 4)
    explain_cut_titles(table.horizontalHeader())
    table.setObjectName("paidBudgetComparison")
    table.setAccessibleName(dialog.windowTitle())
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setVerticalHeaderLabels(
        [words.PAID_REPORT(), words.PAID_COVER(), "AudD", words.PAID_ALL()]
    )
    table.setHorizontalHeaderLabels(
        [words.PAID_CHARGES(), words.PAID_CAP(), words.PAID_LEFT(), words.PAID_RESET()]
    )
    table.verticalHeader().setMinimumSectionSize(28)
    layout.addWidget(table)
    link = QPushButton(words.PAID_LINK())
    link.setAccessibleName(link.text())
    link.setMinimumHeight(28)
    link.setAutoDefault(False)
    link.clicked.connect(dialog.accept)
    dialog.accepted.connect(open_audd)
    layout.addWidget(link, alignment=Qt.AlignmentFlag.AlignLeft)
    replies: SimpleQueue[dict[str, Any] | None] = SimpleQueue()
    timer = QTimer(dialog)

    def read() -> None:
        try:
            replies.put(spend_summary(sessions, settings))
        except Exception:
            replies.put(None)

    def receive() -> None:
        try:
            summary = replies.get_nowait()
        except Empty:
            return
        timer.stop()
        if summary is None:
            status.setText(words.PAID_ERROR())
            return
        status.setText(summary["month"] + " · " + words.PAID_HINT())
        features = summary["features"]
        audd = summary["audd"]
        for row, budget in enumerate(
            (
                features["research_report"]["budget"],
                features["cover_reading"]["budget"],
                {
                    "month_spent_usd": audd["held_usd"],
                    "month_usd": audd["limit_usd"],
                    "month_left_usd": audd["left_usd"],
                },
                summary["combined"],
            )
        ):
            values = (
                _money(budget["month_spent_usd"]),
                _money(budget["month_usd"]),
                _money(budget["month_left_usd"]),
                words.PAID_NEVER() if row == 2 else words.PAID_MONTHLY(),
            )
            for col, value in enumerate(values):
                table.setItem(row, col, QTableWidgetItem(value))
        table.resizeColumnsToContents()

    timer.timeout.connect(receive)
    dialog.finished.connect(timer.stop)
    dialog.resize(740, 350)
    dialog.open()
    timer.start(40)
    Thread(target=read, daemon=True, name="paid-costs").start()
