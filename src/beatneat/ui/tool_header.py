"""A tool page's header: Back, the tool's name and description, and Help.

0.9.9: moved out of ``tool_run.py``. ``ToolHeader`` is the redesigned pages' header: one line
with Back, the name and the chips that say what the tool touches (``TouchChips``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Final, Literal

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as labels
from beatneat.ui.page_parts import show_with_page
from beatneat.ui.wrapping_row import WrappingRowLayout

# 0.8.36 (V-12): running text on the page stays near 65 characters wide.
TEXT_WIDTH: Final = 640

# What a tool touches. ``files``, ``plex`` and ``server`` are changes outside BeatNeat (amber);
# ``records`` is BeatNeat's own; ``undo`` keeps file backups, ``can_undo`` is any other Undo.
# The last five say how a change is taken back: "undo" and "can_undo" on the page and in Activity,
# "undo_here" only on the page (no tool since 0.9.9: tests/ui/test_v099_undo_stays.py),
# "some_undo" only a part of what is listed.
Touch = Literal[
    "reads",
    "records",
    "files",
    "plex",
    "server",
    "undo",
    "can_undo",
    "undo_here",
    "no_undo",
    "some_undo",
]
OUTSIDE: Final = frozenset({"files", "plex", "server"})
UNDO_KINDS: Final = frozenset({"undo", "can_undo", "undo_here", "no_undo", "some_undo"})


# The fixed chips on standalone pages also describe those pages in Help. Adapters
# and pages whose guarantees vary by selection keep their own declarations.
PAGE_TOUCHES: Final[dict[str, tuple[Touch, ...]]] = {
    "plex_sync": ("plex", "no_undo"),
    "plex_sidecars": ("files", "undo"),
    "audio_trim": ("files", "undo"),
    "look_alikes": ("files", "undo"),
    "split_album": ("files", "undo"),
    "genres": ("files", "undo"),
    "decode_verify": ("files", "undo"),
    "playlists": ("plex", "files", "can_undo"),
}
MEASUREMENT_TOUCHES: Final[tuple[Touch, ...]] = ("files", "undo")


class ToolRunHeader(QVBoxLayout):
    """The five-step page's header (the page connects the buttons)."""

    def __init__(self) -> None:
        super().__init__()
        self.setSpacing(4)
        self.back_button = QPushButton(labels.TOOL_RUN_BACK())
        self.back_button.setObjectName("toolRunBackButton")
        self.back_button.setProperty("kind", "quiet")
        self.back_button.setProperty("actionIcon", "none")
        self.back_button.setAccessibleName(labels.TOOL_RUN_BACK())
        self.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.title_label = QLabel()
        self.title_label.setObjectName("toolRunTitle")
        self.title_row = QHBoxLayout()
        self.title_row.addWidget(self.title_label, 1)
        self.addLayout(self.title_row)
        self.description_row = QHBoxLayout()
        self.description_label = QLabel()
        self.description_label.setObjectName("toolRunDescription")
        self.description_label.setWordWrap(True)
        self.description_label.setMaximumWidth(TEXT_WIDTH)
        # 0.8.36 (part RD, V-04): its whole height, always (a short window squeezed it).
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.description_label.setSizePolicy(policy)
        self.description_row.addWidget(self.description_label, 1)
        self.help_button = QPushButton(labels.TOOL_RUN_HELP())
        self.help_button.setObjectName("toolRunHelpButton")
        self.help_button.setProperty("kind", "quiet")
        self.help_button.setProperty("actionIcon", "none")
        self.description_row.addWidget(self.help_button, 0, Qt.AlignmentFlag.AlignTop)
        self.full_tool_button = QPushButton(labels.TOOL_RUN_FULL())
        self.full_tool_button.setObjectName("toolRunFullToolButton")
        self.full_tool_button.setProperty("kind", "quiet")
        self.full_tool_button.setProperty("actionIcon", "none")
        self.full_tool_button.setToolTip(labels.TOOL_RUN_FULL_TIP())
        self.description_row.addWidget(self.full_tool_button, 0, Qt.AlignmentFlag.AlignTop)
        self.addLayout(self.description_row)
        # 0.8.34 (part SB): another tool asked for while this one runs or stops opens when it
        # ends; this line says so (before, Tools showed the busy tool without a word).
        self.waiting_label = QLabel()
        self.waiting_label.setObjectName("toolRunWaiting")
        self.waiting_label.setProperty("typeStyle", "caption")
        self.waiting_label.setWordWrap(True)
        self.waiting_label.hide()
        self.addWidget(self.waiting_label)

    def set_picture_mode(self, picture: bool) -> None:
        """A picture tool has Help beside its name and no description row."""

        self.description_row.removeWidget(self.help_button)
        self.title_row.removeWidget(self.help_button)
        if picture:
            self.title_row.addWidget(self.help_button, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            self.description_row.insertWidget(1, self.help_button, 0, Qt.AlignmentFlag.AlignTop)


class TouchChips(QWidget):
    """What a tool touches, in words: "Changes files", "Undo keeps backups", "Reads only"."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageTouches")
        self.setAccessibleName(labels.TOOL_PAGE_TOUCHES())
        self.touches: tuple[Touch, ...] = ()
        self.chips: list[QLabel] = []
        # The touches and the server that the chips were made for.
        self._made_for: tuple[tuple[Touch, ...], str] | None = None
        self._row = WrappingRowLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(6)

    def set_touches(self, touches: Sequence[Touch], *, server: str = "") -> None:
        """Show ``touches`` in this order; ``server`` names the program of "server"."""

        made_for = tuple(touches), server
        if made_for == self._made_for:
            # A page says it with each of its steps. New chips cost a millisecond each.
            show_with_page(self, bool(self.chips))
            return
        self._made_for = made_for
        while (item := self._row.takeAt(0)) is not None:
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.touches = tuple(touches)
        self.chips = []
        for touch in self.touches:
            text, tip = touch_words(touch, server=server)
            chip = QLabel(text)
            chip.setObjectName("toolPageTouch")
            chip.setProperty("touch", touch)
            chip.setToolTip(tip)
            chip.setAccessibleDescription(tip)
            self.chips.append(chip)
            self._row.addWidget(chip)
        show_with_page(self, bool(self.chips))

    def set_tip(self, touch: Touch, tip: str) -> None:
        """What ``touch`` means for this tool, where the usual explanation would not be true."""

        self._made_for = None  # ``set_touches`` brings the usual one back.
        for chip in self.chips:
            if chip.property("touch") == touch:
                chip.setToolTip(tip)
                chip.setAccessibleDescription(tip)


def touch_words(touch: Touch, *, server: str = "") -> tuple[str, str]:
    """A chip's words and its explanation."""

    if touch == "server":
        return labels.TOOL_PAGE_SERVER(server=server), labels.TOOL_PAGE_SERVER_TIP(server=server)
    text, tip = {
        "reads": (labels.TOOL_PAGE_READS, labels.TOOL_PAGE_READS_TIP),
        "records": (labels.TOOL_PAGE_RECORDS, labels.TOOL_PAGE_RECORDS_TIP),
        "files": (labels.TOOL_PAGE_FILES, labels.TOOL_PAGE_FILES_TIP),
        "plex": (labels.TOOL_PAGE_PLEX, labels.TOOL_PAGE_PLEX_TIP),
        "undo": (labels.TOOL_PAGE_UNDO, labels.TOOL_PAGE_UNDO_TIP),
        "can_undo": (labels.TOOL_PAGE_CAN_UNDO, labels.TOOL_PAGE_CAN_UNDO_TIP),
        "undo_here": (labels.TOOL_PAGE_CAN_UNDO, labels.TOOL_PAGE_UNDO_HERE),
        "some_undo": (labels.TOOL_PAGE_SOME_UNDO, labels.TOOL_PAGE_SOME_UNDO_TIP),
        "no_undo": (labels.TOOL_PAGE_NO_UNDO, labels.TOOL_PAGE_NO_UNDO_TIP),
    }[touch]
    return text(), tip()


class _SettingsList(QComboBox):
    """A tool's settings with their values. Picking one opens it.

    The arrow keys and the wheel only show the next one, so nobody leaves the page by
    scrolling past the list. Enter opens the one that shows."""

    picked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._passing = False
        self.activated.connect(self._activated)

    def _activated(self, _index: int) -> None:
        if not self._passing:
            self.picked.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.picked.emit()
            return
        self._passing = True
        super().keyPressEvent(event)
        self._passing = False

    def wheelEvent(self, event: QWheelEvent) -> None:
        self._passing = True
        super().wheelEvent(event)
        self._passing = False


class ToolHeader(QWidget):
    """A redesigned tool page's header (the page connects the buttons)."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageHeader")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        line = WrappingRowLayout()
        line.setSpacing(10)
        self.back_button = _quiet_button("toolPageBackButton", labels.TOOL_RUN_BACK())
        line.addWidget(self.back_button)
        self.title_label = QLabel()
        self.title_label.setObjectName("toolPageTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        line.addWidget(self.title_label)
        self.touches = TouchChips()
        line.addWidget(self.touches)
        line.addStretch()
        self.full_tool_button = _quiet_button("toolPageFullToolButton", labels.TOOL_RUN_FULL())
        self.full_tool_button.hide()
        line.addWidget(self.full_tool_button)
        self.help_button = _quiet_button("toolPageHelpButton", labels.TOOL_PAGE_HELP())
        self.help_button.setToolTip(labels.TOOL_RUN_HELP())
        line.addWidget(self.help_button)
        column.addLayout(line)
        self.description_label = QLabel()
        self.description_label.setObjectName("toolPageDescription")
        self.description_label.setTextFormat(Qt.TextFormat.PlainText)
        self.description_label.setWordWrap(True)
        column.addWidget(self.description_label)
        from beatneat.ui import messages_settings as defaults

        self.control_bar = QWidget()
        self.control_bar.hide()
        controls = WrappingRowLayout(self.control_bar)
        controls.setContentsMargins(0, 0, 0, 0)
        self.control_link = _quiet_button("toolSettingsLink", defaults.TOOL_LINK())
        self.control_list = _SettingsList()
        self.control_list.setObjectName("toolSettingsValues")
        self.control_list.setAccessibleName(defaults.TOOL_DEFAULT())
        self.control_list.setAccessibleDescription(defaults.TOOL_LINK())
        self.control_list.picked.connect(self._follow_control)
        self._open_control: Callable[[str], None] | None = None
        self.control_link.clicked.connect(self._follow_control)
        self.effective = QLabel()
        self.effective.setObjectName("toolEffectiveChoice")
        self.effective.setWordWrap(True)
        self.effective.setTextFormat(Qt.TextFormat.PlainText)
        self._current: Callable[[str], object] | None = None
        self.control_list.currentIndexChanged.connect(self.refresh_effective)
        self.control_list.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.control_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        controls.addWidget(self.control_link)
        controls.addWidget(self.control_list)
        controls.addWidget(self.effective)
        controls.let_shrink(self.effective)
        column.addWidget(self.control_bar)
        self.waiting_label = QLabel()
        self.waiting_label.setObjectName("toolPageWaiting")
        self.waiting_label.setProperty("typeStyle", "caption")
        self.waiting_label.setWordWrap(True)
        self.waiting_label.hide()
        column.addWidget(self.waiting_label)

    def set_settings(
        self,
        fields: tuple[str, ...],
        settings: Any,
        open_field: Callable[[str], None],
        *,
        current: Callable[[str], object] | None = None,
    ) -> None:
        from beatneat.ui.messages_settings import TOOL_DEFAULT
        from beatneat.ui.tool_preferences import preference_label

        self._current = current
        self._open_control = open_field
        kept = self.control_list.currentData()
        self.control_list.clear()
        for field in fields:
            text = TOOL_DEFAULT() + " · " + preference_label(settings, field)
            self.control_list.addItem(text, field)
            self.control_list.setItemData(
                self.control_list.count() - 1, text, Qt.ItemDataRole.ToolTipRole
            )
        self.control_list.setCurrentIndex(max(0, self.control_list.findData(kept)))
        show_with_page(self.control_bar, bool(fields))
        self.refresh_effective()

    def refresh_effective(self) -> None:
        from beatneat.ui.messages_settings import TOOL_RUN
        from beatneat.ui.tool_preferences import preference_value

        field = self.control_list.currentData()
        value = self._current(field) if self._current and field else None
        shown = preference_value(field, value) if value is not None else ""
        self.effective.setText(TOOL_RUN() + " · " + shown if shown else "")
        show_with_page(self.effective, bool(shown))
        self.control_list.setToolTip(self.control_list.currentText())

    def _follow_control(self) -> None:
        field = self.control_list.currentData()
        if field and self._open_control:
            self._open_control(str(field))

    def set_tool(
        self, title: str, description: str, touches: Sequence[Touch], *, server: str = ""
    ) -> None:
        self.set_title(title, description)
        self.touches.set_touches(touches, server=server)

    def set_title(self, title: str, description: str) -> None:
        self.title_label.setText(title)
        self.title_label.setAccessibleName(labels.TOOL_RUN_TOOL(name=title))
        self.description_label.setText(description)
        self.description_label.setVisible(bool(description))

    def set_back(self, text: str) -> None:
        self.back_button.setText(text)
        self.back_button.setAccessibleName(text)


def _quiet_button(name: str, text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("kind", "quiet")
    button.setProperty("actionIcon", "none")
    button.setAccessibleName(text)
    return button


__all__ = [
    "OUTSIDE",
    "TEXT_WIDTH",
    "ToolHeader",
    "ToolRunHeader",
    "Touch",
    "TouchChips",
    "touch_words",
]
