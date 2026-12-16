"""The pattern selector, actions and filters for the Duplicates queue."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.action_icons import NO_ACTION_ICON, install_menu_painting
from beatneat.ui.overflow_toolbar import KEEP, OverflowToolbar

_PATTERN_ID = Qt.ItemDataRole.UserRole
_PATTERN_RULE = int(_PATTERN_ID) + 1
_PATTERN_REMOVABLE = _PATTERN_RULE + 1
_PATTERN_COUNT = _PATTERN_REMOVABLE + 1


class DuplicatePatternsView(QFrame):
    pattern_selected = Signal(str)
    remove_requested = Signal(bool)
    step_requested = Signal()
    samples_requested = Signal()
    filters_changed = Signal()
    plex_refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("duplicatePatternPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.rail = QListWidget(self)
        self.rail.setObjectName("duplicatePatternRail")
        self.rail.setAccessibleName("Duplicate patterns")
        self.rail.setUniformItemSizes(True)
        self.rail.hide()
        self.rule = QLabel(self)
        self.rule.setObjectName("duplicatePatternRule")
        self.rule.setWordWrap(True)
        self.rule.setProperty("typeStyle", "caption")
        # 0.8.64: the actions and the saved comparison's
        # filters share one row above the groups (they took two rows, three at 1366 px). What
        # does not fit goes into the row's More actions, the least-used first: the Plex facts,
        # then Play samples, then the filter chips; Step through, the search and Remove stay.
        # "More actions" (words and accessible name) is not taken for the title row's More (the
        # duplicate tools); it carries that button's icon, in the same style.
        bar = self.action_bar = OverflowToolbar(
            object_name="duplicatePatternActions",
            accessible_name="Group actions and filters",
            more_text="More actions",
            more_accessible_name="More actions",
            more_icon="duplicate",
        )
        self.pattern_button = QPushButton("By what decides", bar)
        self.pattern_button.setObjectName("duplicatePatternButton")
        self.pattern_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.pattern_button.setProperty("menuButton", True)
        self.pattern_button.setMinimumHeight(24)
        self.pattern_menu = QMenu(self.pattern_button)
        self.pattern_menu.setToolTipsVisible(True)
        install_menu_painting(self.pattern_menu)
        self.pattern_menu.aboutToShow.connect(self._fill_pattern_menu)
        self.pattern_button.setMenu(self.pattern_menu)
        bar.add(self.pattern_button, KEEP)
        self.samples = QPushButton("Play 5 samples", bar)
        self.samples.setObjectName("duplicatePatternSamples")
        self.samples.clicked.connect(self.samples_requested)
        self.step = QPushButton("Step through", bar)
        self.step.setObjectName("duplicatePatternStep")
        self.step.clicked.connect(self.step_requested)
        self.subset_buttons: dict[str, QPushButton] = {}
        for key, label, name, priority in (
            ("plex", "In playlists or rated", "Plex", 34),
            ("lossless", "Lossless involved", "Lossless", 32),
            ("many_copies", "6 or more copies", "ManyCopies", 30),
            ("skipped", "Skipped", "Skipped", 36),
        ):
            chip = QPushButton(label, bar)
            chip.setObjectName(f"duplicateFilter{name}")
            chip.setCheckable(True)
            chip.setMinimumHeight(24)
            chip.setProperty("actionIcon", "none")
            chip.toggled.connect(self._filter_changed)
            bar.add(chip, priority)
            self.subset_buttons[key] = chip
        bar.add(self.samples, 20)
        bar.add(self.step, KEEP)
        self.search = QLineEdit(bar)
        self.search.setObjectName("duplicateSongArtistSearch")
        self.search.setAccessibleName("Find a song or artist")
        self.search.setPlaceholderText("Find a song or artist")
        self.search.setMaxLength(160)
        self.search.setMinimumSize(210, 24)
        self.search.textChanged.connect(self._filter_changed)
        bar.add(self.search, KEEP)
        # The count and Clear all show while a filter is on (the status line counts the rest).
        self.result_count = QLabel(bar)
        self.result_count.setObjectName("duplicateFilteredCount")
        bar.add(self.result_count, 50, group="filtered")
        self.clear_all = QPushButton("Clear all", bar)
        self.clear_all.setObjectName("duplicateClearFilters")
        self.clear_all.setAccessibleName("Clear all duplicate group filters")
        self.clear_all.setMinimumHeight(24)
        self.clear_all.setProperty("kind", "quiet")
        self.clear_all.clicked.connect(self.clear_filters)
        bar.add(self.clear_all, 50, group="filtered")
        self.plex_facts_age = QLabel(bar)
        self.plex_facts_age.setProperty("typeStyle", "caption")
        self.plex_facts_age.setObjectName("duplicatePlexFactsAge")
        bar.add(self.plex_facts_age, 10, group="plex")
        self.plex_refresh = QPushButton("Read Plex ratings, plays and playlists", bar)
        self.plex_refresh.setMinimumHeight(24)
        self.plex_refresh.setObjectName("duplicatePlexFactsRefresh")
        self.plex_refresh.clicked.connect(self.plex_refresh_requested)
        bar.add(self.plex_refresh, 10, group="plex")
        bar.add_stretch()
        self.pilot = QCheckBox("Start with a pilot", bar)
        self.pilot.setObjectName("duplicatePatternPilot")
        self.pilot.setChecked(True)
        self.pilot.setMinimumHeight(24)
        self.pilot.toggled.connect(self._update_removal)
        bar.add(self.pilot, 70)
        self.remove = QPushButton("Remove groups", bar)
        self.remove.setObjectName("duplicatePatternRemove")
        self.remove.setProperty("kind", "remove")
        self.remove.setMinimumHeight(24)
        self.remove.clicked.connect(lambda: self.remove_requested.emit(self.pilot.isChecked()))
        bar.add(self.remove, KEEP)
        layout.addWidget(bar)
        layout.addWidget(self.rule)
        self._filters_shown = False
        self._plex_configured = False
        self.set_plex_facts(False, None)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(180)
        self._filter_timer.timeout.connect(self.filters_changed)
        self._matching = 0
        self._pilot_count = 50
        self._stale = True
        self._busy = False
        self.rail.currentItemChanged.connect(self._selected)
        self._update_removal()

    def selected_filters(self) -> tuple[str, tuple[str, ...]]:
        return self.search.text().strip(), tuple(
            key for key, chip in self.subset_buttons.items() if chip.isChecked()
        )

    def has_filters(self) -> bool:
        search, subsets = self.selected_filters()
        return bool(search or subsets)

    def _filter_changed(self) -> None:
        self._update_removal()
        self._filter_timer.start()

    def clear_filters(self) -> None:
        self.search.clear()
        for chip in self.subset_buttons.values():
            chip.setChecked(False)

    def set_filter_results(self, visible: bool, count: int) -> None:
        """``visible``: a saved comparison is listed, so its filters are offered."""

        self._matching = count
        self.result_count.setText(f"{count:,} group" if count == 1 else f"{count:,} groups")
        self._filters_shown = visible
        self._update_removal()

    def set_plex_facts(self, configured: bool, observed: str | None) -> None:
        self._plex_configured = configured
        when = datetime.fromisoformat(observed).astimezone() if observed else None
        if when is None:
            self.plex_facts_age.setText("No Plex facts saved")
        else:
            date = (
                "today"
                if when.date() == datetime.now().astimezone().date()
                else when.strftime("%d %b")
            )
            self.plex_facts_age.setText(
                f"Plex facts from {date} {when:%H:%M}. Smart playlists aren't counted"
            )
        self.subset_buttons["plex"].setEnabled(when is not None)
        self.subset_buttons["plex"].setToolTip(
            (
                "Keep groups with a saved Plex rating or static playlist entry. "
                if when is not None
                else "Read Plex ratings, plays and playlists before filtering. "
            )
            + "Smart playlists aren't counted"
        )
        self.plex_refresh.setText(
            "Refresh" if when is not None else "Read Plex ratings, plays and playlists"
        )
        self.plex_refresh.setToolTip(
            "Read Plex ratings, plays and playlists for the saved comparison."
            if configured
            else "Set up Plex in Settings to read this comparison's Plex facts."
        )
        self.set_plex_busy(False)

    def set_plex_busy(self, busy: bool) -> None:
        self.plex_refresh.setEnabled(self._plex_configured and not busy)

    def set_skipped_count(self, count: int) -> None:
        skipped = self.subset_buttons["skipped"]
        skipped.setText(f"Skipped ({count:,})" if count else "Skipped")

    def set_counts(
        self,
        counts: Sequence[Mapping[str, Any]],
        selected: str | None,
        *,
        pilot_count: int,
        stale: bool,
    ) -> None:
        self._pilot_count = pilot_count
        self._stale = stale
        self.pilot.setText(f"Start with a pilot of {pilot_count:,} groups")
        total = sum(int(entry.get("groups") or 0) for entry in counts)
        with QSignalBlocker(self.rail):
            self.rail.clear()
            self._add("All waiting", total, "", "")
            target = 0
            for entry in counts:
                count = int(entry.get("groups") or 0)
                identity = str(entry["id"])
                if count == 0 and identity != selected:
                    continue
                self._add(
                    str(entry["label"]),
                    count,
                    identity,
                    str(entry["rule"]),
                    removable=int(entry.get("removable_groups") or 0),
                )
                if identity == selected:
                    target = self.rail.count() - 1
            self.rail.setCurrentRow(target)
        current = self.rail.currentItem()
        self._show_rule(current)
        self._update_removal()

    def _add(self, label: str, count: int, identity: str, rule: str, *, removable: int = 0) -> None:
        item = QListWidgetItem(f"{label}   {count:,}", self.rail)
        item.setData(_PATTERN_ID, identity)
        item.setData(_PATTERN_RULE, rule)
        item.setData(_PATTERN_REMOVABLE, removable)
        item.setData(_PATTERN_COUNT, count)
        item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{label}, {count:,} groups")
        item.setToolTip(rule or "Every group that has a duplicate decision.")

    def _fill_pattern_menu(self) -> None:
        self.pattern_menu.clear()
        for row in range(self.rail.count()):
            item = self.rail.item(row)
            action = self.pattern_menu.addAction(item.text().replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(row == self.rail.currentRow())
            action.setToolTip(item.toolTip())
            action.triggered.connect(lambda _checked=False, row=row: self.rail.setCurrentRow(row))

    def _show_rule(self, current: QListWidgetItem | None) -> None:
        rule = "" if current is None else str(current.data(_PATTERN_RULE) or "")
        title = "By what decides"
        selection = current.data(Qt.ItemDataRole.AccessibleTextRole) if current else ""
        self.pattern_button.setText(f"{title}: {current.text()}" if current else title)
        self.pattern_button.setAccessibleName(f"{title}: {selection}" if selection else title)
        self.pattern_button.setToolTip(
            selection or "Filter groups by what decides which copy to keep."
        )
        self.rule.setText(rule)
        self.rule.setVisible(bool(rule))

    def _selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        self._show_rule(current)
        self.pilot.setChecked(True)
        self._update_removal()
        if current is not None:
            self.pattern_selected.emit(str(current.data(_PATTERN_ID) or ""))

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_removal()

    def _update_removal(self, _checked: bool = False) -> None:
        item = self.rail.currentItem()
        count = int(item.data(_PATTERN_REMOVABLE) or 0) if item is not None else 0
        groups = int(item.data(_PATTERN_COUNT) or 0) if item is not None else 0
        # The actions: while the pattern has groups (and not while a job runs).
        acting = groups > 0
        ready = acting and not self._busy
        self.samples.setVisible(acting)
        self.step.setVisible(acting)
        self.pilot.setVisible(count > 0)
        self.remove.setVisible(count > 0)
        filtered = self.has_filters()
        # The filters: while a saved comparison is listed; its count and Clear all while one is on.
        shown = self._filters_shown
        for widget in (
            *self.subset_buttons.values(),
            self.search,
            self.plex_facts_age,
            self.plex_refresh,
        ):
            widget.setVisible(shown)
        self.result_count.setVisible(shown and filtered)
        self.clear_all.setVisible(shown and filtered)
        self.clear_all.setEnabled(filtered)
        self.action_bar.setVisible(acting or shown)
        self.pilot.setEnabled(ready)
        self.remove.setEnabled(ready and count > 0 and not self._stale and not filtered)
        self.remove.setToolTip(
            "Clear all filters before previewing removal for the whole pattern." if filtered else ""
        )
        visible = self._matching if filtered else groups
        self.samples.setEnabled(ready and visible > 0)
        self.step.setEnabled(ready and visible > 0)
        self.samples.setText(f"Play {min(5, visible):,} samples" if visible > 1 else "Play sample")
        if self.pilot.isChecked():
            self.remove.setText(f"Remove pilot ({min(count, self._pilot_count):,})\u2026")
        else:
            self.remove.setText(f"Remove {count:,} groups\u2026")
