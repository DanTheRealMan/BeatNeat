"""File cards for the one duplicate removal confirmation."""

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from beatneat.messages import display_number
from beatneat.ui import messages_duplicates as text
from beatneat.ui import review_messages as msg


@dataclass(frozen=True)
class RemovalCards:
    count: int
    groups: int
    size: str
    files: tuple[tuple[str, str, str, str], ...]
    stays: str
    follows: str


def _card(title: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("duplicateApprovalCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 10, 16, 10)
    layout.setSpacing(6)
    heading = QLabel(title)
    heading.setProperty("typeStyle", "heading")
    layout.addWidget(heading)
    return card, layout


def _words(value: str) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setText(value)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def show_cards(outer: QVBoxLayout, data: RemovalCards) -> None:
    card, layout = _card(text.DUP_ASK_GO())
    if len(data.files) < data.count:
        layout.addWidget(_words(text.DUP_ASK_RANGE(count=len(data.files), total=data.count)))
    for path, location, quality, size in data.files:
        line = QHBoxLayout()
        action = _words(msg.DUP_CARD_DROP())
        action.setObjectName("duplicateGoing")
        action.setMinimumWidth(78)
        line.addWidget(action)
        name = _words(location)
        name.setToolTip(path)
        name.setAccessibleName(path)
        name.setMinimumHeight(26)
        line.addWidget(name, 1)
        for value in (quality, size):
            label = _words(value)
            label.setProperty("typeStyle", "caption")
            label.setMinimumWidth(86)
            line.addWidget(label)
        layout.addLayout(line)
    outer.addWidget(card)
    if data.stays or data.follows:
        below = QHBoxLayout()
        below.setSpacing(12)
        for heading, value in (
            (text.DUP_TICK_LIST(), data.stays),
            (text.DUP_TICK_FOLLOWS(), data.follows),
        ):
            if value:
                card, layout = _card(heading)
                layout.addWidget(_words(value))
                layout.addStretch()
                below.addWidget(card, 1)
        outer.addLayout(below)


def add_figures(band: QHBoxLayout, data: RemovalCards) -> None:
    numbers = [
        (
            display_number(data.count),
            text.DUP_ASK_ONE() if data.count == 1 else text.DUP_ASK_SEVERAL(),
        )
    ]
    if data.groups > 1:
        numbers.append((display_number(data.groups), text.DUP_ASK_GROUPS()))
    numbers.append((data.size, text.DUP_ASK_FREED()))
    for value, caption in numbers:
        box = QVBoxLayout()
        box.setSpacing(0)
        number = QLabel(value)
        number.setObjectName("writeConfirmationFigureValue")
        label = QLabel(caption)
        label.setProperty("typeStyle", "caption")
        box.addWidget(number)
        box.addWidget(label)
        band.addLayout(box)
