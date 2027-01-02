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

from beatneat.messages import display_date, display_number, display_time, viewing_draft
from beatneat.ui import messages_duplicates as words
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON, install_menu_painting, set_action_icon
from beatneat.ui.overflow_toolbar import KEEP, OverflowToolbar
from beatneat.ui.search_clear import enable_search_clear

_PATTERNS = {
    "identical_files": (msg.DUP_PATTERN_IDENTICAL_FILES, msg.DUP_PATTERN_IDENTICAL_FILES_RULE),
    "bitrate": (msg.DUP_PATTERN_BITRATE, msg.DUP_PATTERN_BITRATE_RULE),
    "decoder_errors": (msg.DUP_PATTERN_DECODER_ERRORS, msg.DUP_PATTERN_DECODER_ERRORS_RULE),
    "complete_audio": (msg.DUP_PATTERN_COMPLETE_AUDIO, msg.DUP_PATTERN_COMPLETE_AUDIO_RULE),
    "not_transcode": (msg.DUP_PATTERN_NOT_TRANSCODE, msg.DUP_PATTERN_NOT_TRANSCODE_RULE),
    "encoding": (msg.DUP_PATTERN_ENCODING, msg.DUP_PATTERN_ENCODING_RULE),
    "location": (msg.DUP_PATTERN_LOCATION, msg.DUP_PATTERN_LOCATION_RULE),
    "folder_fit": (msg.DUP_PATTERN_FOLDER_FIT, msg.DUP_PATTERN_FOLDER_FIT_RULE),
    "tag_name_path": (msg.DUP_PATTERN_TAG_NAME_PATH, msg.DUP_PATTERN_TAG_NAME_PATH_RULE),
    "whole_albums": (msg.DUP_PATTERN_WHOLE_ALBUMS, msg.DUP_PATTERN_WHOLE_ALBUMS_RULE),
    "different_albums": (msg.DUP_PATTERN_DIFFERENT_ALBUMS, msg.DUP_PATTERN_DIFFERENT_ALBUMS_RULE),
    "format_classes": (msg.DUP_PATTERN_FORMAT_CLASSES, msg.DUP_PATTERN_FORMAT_CLASSES_RULE),
    "own_copies": (msg.DUP_PATTERN_OWN_COPIES, msg.DUP_PATTERN_OWN_COPIES_RULE),
    "other_audio": (msg.DUP_PATTERN_OTHER_AUDIO, msg.DUP_PATTERN_OTHER_AUDIO_RULE),
}


def pattern_text(identity: str, label: str, rule: str) -> tuple[str, str]:
    pair = _PATTERNS.get(identity)
    if pair is None:
        return label, rule
    name, description = pair
    return (
        name() if label == name.text else label,
        description() if rule == description.text else rule,
    )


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
        self.rail.setAccessibleName(msg.DUP_FILTER_PATTERNS())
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
            accessible_name=msg.DUP_FILTER_ACTIONS(),
            more_text=msg.DUP_FILTER_MORE(),
            more_accessible_name=msg.DUP_FILTER_MORE(),
            more_icon="duplicate",
        )
        self.pattern_button = QPushButton(msg.DUP_FILTER_CRITERIA(), bar)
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
        self.samples = QPushButton(msg.DUP_FILTER_SAMPLES(count=5), bar)
        self.samples.setObjectName("duplicatePatternSamples")
        self.samples.clicked.connect(self.samples_requested)
        self.step = QPushButton(msg.DUP_FILTER_STEP(), bar)
        self.step.setObjectName("duplicatePatternStep")
        set_action_icon(self.step, "panels", size=16)
        self.step.clicked.connect(self.step_requested)
        self.subset_buttons: dict[str, QPushButton] = {}
        for key, label, name, priority in (
            ("kept", msg.DUP_KEPT_FILTER(), "Kept", 45),
            ("plex", msg.DUP_FILTER_PLEX(), "Plex", 34),
            ("lossless", msg.DUP_FILTER_LOSSLESS(), "Lossless", 32),
            ("many_copies", msg.DUP_FILTER_MANY(), "ManyCopies", 30),
            ("skipped", msg.DUP_FILTER_SKIPPED(), "Skipped", 36),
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
        self.search.setAccessibleName(msg.DUP_FILTER_SEARCH())
        self.search.setPlaceholderText(msg.DUP_FILTER_SEARCH())
        self.search.setMaxLength(160)
        enable_search_clear(self.search)
        self.search.setMinimumSize(210, 24)
        self.search.textChanged.connect(self._filter_changed)
        bar.add(self.search, KEEP)
        # The count and Clear all show while a filter is on (the status line counts the rest).
        self.result_count = QLabel(bar)
        self.result_count.setObjectName("duplicateFilteredCount")
        bar.add(self.result_count, 50, group="filtered")
        self.clear_all = QPushButton(msg.DUP_FILTER_CLEAR(), bar)
        self.clear_all.setObjectName("duplicateClearFilters")
        self.clear_all.setAccessibleName(msg.DUP_FILTER_CLEAR_TIP())
        self.clear_all.setMinimumHeight(24)
        self.clear_all.setProperty("kind", "quiet")
        self.clear_all.clicked.connect(self.clear_filters)
        bar.add(self.clear_all, 50, group="filtered")
        self.plex_facts_age = QLabel(bar)
        self.plex_facts_age.setProperty("typeStyle", "caption")
        self.plex_facts_age.setObjectName("duplicatePlexFactsAge")
        bar.add(self.plex_facts_age, 10, group="plex")
        self.plex_refresh = QPushButton(msg.DUP_FILTER_READ(), bar)
        self.plex_refresh.setMinimumHeight(24)
        self.plex_refresh.setObjectName("duplicatePlexFactsRefresh")
        self.plex_refresh.clicked.connect(self.plex_refresh_requested)
        bar.add(self.plex_refresh, 10, group="plex")
        bar.add_stretch()
        self.pilot = QCheckBox(msg.DUP_FILTER_PILOT(), bar)
        self.pilot.setObjectName("duplicatePatternPilot")
        self.pilot.setChecked(True)
        self.pilot.setMinimumHeight(24)
        self.pilot.toggled.connect(self._update_removal)
        bar.add(self.pilot, 70)
        self.remove = QPushButton(msg.DUP_FILTER_REMOVE(), bar)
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
        self.result_count.setText(msg.DUP_FILTER_GROUPS(n=count))
        self._filters_shown = visible
        self._update_removal()

    def set_plex_facts(self, configured: bool, observed: str | None) -> None:
        self._plex_configured = configured
        when = datetime.fromisoformat(observed).astimezone() if observed else None
        if when is None:
            self.plex_facts_age.setText(msg.DUP_FILTER_NO_FACTS())
        else:
            date = (
                msg.DUP_FILTER_TODAY()
                if when.date() == datetime.now().astimezone().date()
                else display_date(when.date())
                if viewing_draft()
                else when.strftime("%d %b")
            )
            clock = display_time(when) if viewing_draft() else when.strftime("%H:%M")
            self.plex_facts_age.setText(msg.DUP_FILTER_OBSERVED(date=date, time=clock))
        self.subset_buttons["plex"].setEnabled(when is not None)
        self.subset_buttons["plex"].setToolTip(
            msg.DUP_FILTER_HAS_RATING() if when is not None else msg.DUP_FILTER_READ_FIRST()
        )
        self.plex_refresh.setText(
            msg.DUP_FILTER_REFRESH() if when is not None else msg.DUP_FILTER_READ()
        )
        self.plex_refresh.setToolTip(
            msg.DUP_FILTER_READ_TIP() if configured else msg.DUP_FILTER_CONFIGURE()
        )
        self.set_plex_busy(False)

    def set_plex_busy(self, busy: bool) -> None:
        self.plex_refresh.setEnabled(self._plex_configured and not busy)

    def set_skipped_count(self, count: int, *, matching: int | None = None) -> None:
        skipped = self.subset_buttons["skipped"]
        if count and matching is not None and (self.has_filters() or self.rail.currentRow() > 0):
            skipped.setText(
                words.DUP_FILTER_SKIPPED_MATCHING(
                    counts=words.DUP_FILTER_MATCHING(matching=matching, total=count)
                )
            )
            return
        skipped.setText(
            msg.DUP_FILTER_SKIPPED_COUNT(count=count) if count else msg.DUP_FILTER_SKIPPED()
        )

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
        self.pilot.setText(msg.DUP_FILTER_PILOT_SIZE(n=pilot_count))
        held = self.subset_buttons["kept"].isChecked()

        def visible(entry: Mapping[str, Any]) -> int:
            groups = int(entry.get("groups") or 0)
            actionable = int(entry.get("removable_groups", groups))
            return groups - actionable if held else actionable

        total = sum(map(visible, counts))
        filtered = self.has_filters() and all("matching_groups" in entry for entry in counts)
        matched = sum(int(entry["matching_groups"]) for entry in counts) if filtered else None
        with QSignalBlocker(self.rail):
            self.rail.clear()
            self._add(msg.DUP_FILTER_ALL(), total, "", "", matching=matched)
            target = 0
            for entry in counts:
                count = visible(entry)
                identity = str(entry["id"])
                if count == 0 and identity != selected:
                    continue
                label, rule = pattern_text(identity, str(entry["label"]), str(entry["rule"]))
                self._add(
                    label,
                    count,
                    identity,
                    rule,
                    removable=0 if held else int(entry.get("removable_groups") or 0),
                    matching=int(entry["matching_groups"]) if filtered else None,
                )
                if identity == selected:
                    target = self.rail.count() - 1
            self.rail.setCurrentRow(target)
        current = self.rail.currentItem()
        self._show_rule(current)
        self._update_removal()

    def _add(
        self,
        label: str,
        count: int,
        identity: str,
        rule: str,
        *,
        removable: int = 0,
        matching: int | None = None,
    ) -> None:
        shown = (
            display_number(count)
            if matching is None
            else words.DUP_FILTER_MATCHING(matching=matching, total=count)
        )
        item = QListWidgetItem(f"{label}   {shown}", self.rail)
        item.setData(_PATTERN_ID, identity)
        item.setData(_PATTERN_RULE, rule)
        item.setData(_PATTERN_REMOVABLE, removable)
        item.setData(_PATTERN_COUNT, count)
        item.setData(
            Qt.ItemDataRole.AccessibleTextRole,
            msg.DUP_FILTER_SPOKEN(label=label, n=count) if matching is None else item.text(),
        )
        item.setToolTip(rule or msg.DUP_FILTER_EVERY())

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
        title = msg.DUP_FILTER_CRITERIA()
        selection = current.data(Qt.ItemDataRole.AccessibleTextRole) if current else ""
        self.pattern_button.setText(f"{title}: {current.text()}" if current else title)
        self.pattern_button.setAccessibleName(f"{title}: {selection}" if selection else title)
        self.pattern_button.setToolTip(selection or msg.DUP_FILTER_TIP())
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

    def selected_group_count(self) -> int:
        """Groups on the selected line before search and subset filters."""
        item = self.rail.currentItem()
        return int(item.data(_PATTERN_COUNT) or 0) if item is not None else 0

    def _update_removal(self, _checked: bool = False) -> None:
        item = self.rail.currentItem()
        count = int(item.data(_PATTERN_REMOVABLE) or 0) if item is not None else 0
        # The actions: while the pattern has groups (and not while a job runs).
        groups = self.selected_group_count()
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
        self.remove.setToolTip(msg.DUP_FILTER_BLOCKED() if filtered else "")
        visible = self._matching if filtered else groups
        self.samples.setEnabled(ready and visible > 0)
        self.step.setEnabled(ready and visible > 0)
        self.samples.setText(
            msg.DUP_FILTER_SAMPLES(count=min(5, visible))
            if visible > 1
            else msg.DUP_FILTER_SAMPLE()
        )
        if self.pilot.isChecked():
            self.remove.setText(msg.DUP_FILTER_REMOVE_TRIAL(count=min(count, self._pilot_count)))
        else:
            self.remove.setText(msg.DUP_FILTER_REMOVE_COUNT(n=count))
