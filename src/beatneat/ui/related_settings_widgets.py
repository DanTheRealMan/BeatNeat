"""Shared setting lists for the reading column and the narrow Help panel."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_model import SettingsLink
from beatneat.ui.documentation_rendering import navigation_icon
from beatneat.ui.focus_order import first_focus_widget, place_in_tab_order
from beatneat.ui.help_cards import current_value, setting_answer, value_words
from beatneat.ui.help_widgets import Chevron, HelpValueRow, LayoutButton, label, tile
from beatneat.ui.related_settings import (
    RelatedGroup,
    RelatedSetting,
    grouped_settings,
    preview_groups,
)
from beatneat.ui.settings_layout import GROUPS_BY_KEY


class _Rows(QWidget):
    """One Settings group. Each tier starts on its own line, even after an odd row."""

    def __init__(
        self, group: RelatedGroup, make_row: Callable[[RelatedSetting], HelpValueRow]
    ) -> None:
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(0)
        self._items: list[QWidget] = []
        advanced = False
        for item in group.rows:
            if not item.place.essential and not advanced:
                self._items.append(label(words.SETTINGS_ADVANCED(), "relatedSettingsAdvanced"))
                advanced = True
            self._items.append(make_row(item))
        self._columns = 0
        self._timer = deferred_layout_timer(self, self._arrange)
        self._arrange()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._timer.start()

    def _arrange(self) -> None:
        columns = 2 if self.width() >= 700 else 1
        if columns == self._columns:
            return
        self._columns = columns
        row = column = 0
        for item in self._items:
            self._grid.removeWidget(item)
            if isinstance(item, QLabel):
                row += column
                self._grid.addWidget(item, row, 0, 1, columns)
                row += 1
                column = 0
            else:
                self._grid.addWidget(item, row, column)
                column += 1
                if column == columns:
                    row += 1
                    column = 0
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, int(columns == 2))


class RelatedSettings(QWidget):
    """Build only the rows in view. Closed groups contain no hidden links or tab stops."""

    def __init__(
        self,
        topic: str,
        links: tuple[SettingsLink, ...],
        settings: UserSettings,
        activate: Callable[[RelatedSetting], None],
        *,
        direct: bool,
    ) -> None:
        super().__init__()
        self.setObjectName("relatedSettings")
        self._settings = settings
        self._activate = activate
        self._direct = direct
        self._groups = grouped_settings(topic, links)
        self._preview = preview_groups(self._groups)
        self._fold = len(links) > 20
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(6)
        self._list = self._build_list(self._preview, fold=False)
        self._column.addWidget(self._list)
        if self._preview != self._groups:
            self._all = f"Show all {len(links)} settings" + (", by group" if self._fold else "")
            self._more = LayoutButton("relatedSettingsMore", self._all)
            self._more.setProperty("actionIcon", NO_ACTION_ICON)
            self._more.setMinimumHeight(32)
            self._more.setCheckable(True)
            self._more.toggled.connect(self._expand)
            self._caption(False)
            self._column.addWidget(self._more, 0, Qt.AlignmentFlag.AlignLeft)

    def set_settings(self, settings: UserSettings) -> None:
        self._settings = settings
        for row in self._list.findChildren(HelpValueRow):
            field = row.property("fieldName")
            if field:
                self._update(row, field)

    def _caption(self, expanded: bool) -> None:
        caption = "Show fewer" if expanded else self._all
        self._more.setText(caption)
        self._more.setAccessibleName(caption)
        self._more.setToolTip(caption)
        self._more.setIcon(navigation_icon("chevron-up" if expanded else "chevron-down"))

    def _expand(self, expanded: bool) -> None:
        old = self._list
        self._list = self._build_list(
            self._groups if expanded else self._preview, fold=expanded and self._fold
        )
        self._column.insertWidget(0, self._list)
        place_in_tab_order(self._list, old, after_inside=True)
        self._column.removeWidget(old)
        old.hide()
        old.setParent(None)
        old.deleteLater()
        self._caption(expanded)
        if expanded and self._more.hasFocus():
            target = first_focus_widget(self._list)
            if target:
                target.setFocus(Qt.FocusReason.TabFocusReason)

    def _build_list(self, groups: tuple[RelatedGroup, ...], *, fold: bool) -> QFrame:
        frame = QFrame()
        frame.setObjectName("relatedSettingsList")
        column = QVBoxLayout(frame)
        column.setContentsMargins(1, 1, 1, 1)
        column.setSpacing(0)
        for group in groups:
            section = QWidget()
            layout = QVBoxLayout(section)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            count = len(group.rows)
            header: QWidget
            line = QHBoxLayout()
            line.setContentsMargins(12, 6, 12, 6)
            line.setSpacing(8)
            if fold and count > 2:
                button = LayoutButton("relatedSettingsFold", f"{group.label}, {count} settings")
                button.setProperty("groupKey", group.key)
                button.setCheckable(True)
                button.setToolTip(f"Show or hide {count} settings in {group.label}.")
                arrow = Chevron()
                line.addWidget(arrow)
                button.toggled.connect(partial(self._toggle_group, layout, group, button, arrow))
                header = button
            else:
                header = QFrame()
                header.setObjectName("relatedSettingsHeading")
            header.setMinimumHeight(32)
            header.setLayout(line)
            line.addWidget(tile(GROUPS_BY_KEY[group.key].icon, 16))
            line.addWidget(label(group.label, "relatedSettingsGroupName"), 1)
            if isinstance(header, LayoutButton):
                line.addWidget(label(f"{count} settings", "relatedSettingsCount", wrap=False))
            for child in header.findChildren(QWidget):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(header)
            if not isinstance(header, LayoutButton):
                layout.addWidget(_Rows(group, self._row))
            column.addWidget(section)
        return frame

    def _toggle_group(
        self,
        layout: QVBoxLayout,
        group: RelatedGroup,
        button: LayoutButton,
        arrow: Chevron,
        opened: bool,
    ) -> None:
        arrow.set_direction("down" if opened else "right")
        if opened:
            rows = _Rows(group, self._row)
            layout.addWidget(rows)
            place_in_tab_order(rows, button)
        else:
            item = layout.takeAt(1)
            if item is not None and (body := item.widget()) is not None:
                body.hide()
                body.setParent(None)
                body.deleteLater()

    def _row(self, item: RelatedSetting) -> HelpValueRow:
        direct = self._direct or item.reference is None
        row = HelpValueRow(item.name, "", direct=direct)
        group = GROUPS_BY_KEY[item.place.group].label
        destination = (
            f"Open {item.name} in Settings." if direct else f"Read about {item.name} in Help."
        )
        detail = setting_answer(item.reference) if item.reference else ""
        row.setAccessibleDescription(f"{group}. {detail} {destination}")
        if item.reference:
            row.setProperty("fieldName", item.reference.field)
            self._update(row, item.reference.field)
        else:
            row.setToolTip(destination)
        row.clicked.connect(lambda _checked=False: self._activate(item))
        return row

    def _update(self, row: HelpValueRow, field: str) -> None:
        from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD

        reference = SETTINGS_BY_FIELD[field]
        value = value_words(reference, current_value(self._settings, reference))
        row.update_value(value)
        row.setToolTip(f"{row.accessibleName()}\n{row.accessibleDescription()}")
