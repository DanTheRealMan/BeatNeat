"""Settings > File naming: safe presets and the live sanitized path example."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.domain.naming import (
    NAMING_PRESETS,
    PRESET_EXTENSION_NOTE,
    NamingError,
    NamingMetadata,
    naming_preset_by_id,
    naming_preset_for_template,
    render_relative_mp3_path,
)
from beatneat.ui.review_items import KEEP_CURRENT_PATH_MODE
from beatneat.ui.settings_deferred import DeferredDisplayRow
from beatneat.ui.wrapping_check_box import WrappingCheckBox

_KEEP_CURRENT_PATH_LABEL = "Keep current path and filename (tags/artwork only)"


_KEEP_CURRENT_PATH_PREVIEW = (
    "Current path and filename will be kept; only reviewed tags/artwork can change."
)
DISPLAYS = (
    DeferredDisplayRow("namingPresetList", "Seven safe presets"),
    DeferredDisplayRow("namingPatternPreview", "Sanitized example"),
    DeferredDisplayRow("namingClosedFieldList", "Closed field list"),
    DeferredDisplayRow("namingWritePolicyNote", "Write policy"),
    DeferredDisplayRow("playlistCheckNowRow", "Check for new playlists now"),
)
# 0.8.64: when the playlist index checks the whole library (playlist_index_check_mode).
PLAYLIST_CHECK_MODES: tuple[tuple[str, str], ...] = (
    ("background", "In the background"),
    ("each_apply", "Before each Apply"),
    ("app_open", "Once when BeatNeat opens"),
    ("manual", "Only after scans and when asked"),
)


class PathNamingSettingsGroup(QObject):
    def __init__(self, settings: UserSettings, *, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.naming_preset_setting = QComboBox()
        self.naming_preset_setting.setObjectName("namingPresetComboBox")
        self.naming_preset_setting.addItem(_KEEP_CURRENT_PATH_LABEL, KEEP_CURRENT_PATH_MODE)
        for preset in NAMING_PRESETS:
            self.naming_preset_setting.addItem(preset.label, preset.preset_id)
        self.naming_preset_setting.addItem("Custom template", "custom")
        self.naming_template_setting = QLineEdit()
        self.naming_template_setting.setObjectName("namingTemplateEdit")
        self.naming_preset_list: QListWidget = QListWidget()
        self.naming_preset_list.setObjectName("namingPresetList")
        self.naming_preset_list.setAccessibleName("Seven safe naming presets")
        safe_choices = (
            (KEEP_CURRENT_PATH_MODE, _KEEP_CURRENT_PATH_LABEL, "Current path"),
            *((preset.preset_id, preset.label, preset.template) for preset in NAMING_PRESETS),
        )
        for preset_id, label, template in safe_choices:
            placement = (
                "Current path unchanged"
                if preset_id == KEEP_CURRENT_PATH_MODE
                else "Reorganizes from library root"
                if "/" in template or "\\" in template
                else "Keeps current folder"
            )
            # 0.8.37 (part LE): a preset names no extension; each file keeps its own.
            keep = preset_id == KEEP_CURRENT_PATH_MODE
            shown = f"{placement} · " + (template if keep else PRESET_EXTENSION_NOTE)
            item = QListWidgetItem(f"{label}\n{shown}")
            item.setData(Qt.ItemDataRole.UserRole, preset_id)
            item.setToolTip(
                f"{placement}."
                if keep
                else f"{placement}. Template: {template} (the .mp3 stands for each file's own "
                "extension: a FLAC keeps .flac, an M4A .m4a)"
            )
            self.naming_preset_list.addItem(item)
        self.naming_preset_list.setMinimumHeight(7 * 48)
        self.copy_shared_album_images_setting: QCheckBox = WrappingCheckBox(
            "Keep a copy of shared images in the new folder for a partial album move"
        )
        self.copy_shared_album_images_setting.setObjectName("copySharedAlbumImagesCheckBox")
        self.playlist_files_follow_changes_setting: QCheckBox = WrappingCheckBox(
            "Update matching M3U and M3U8 entries"
        )
        self.playlist_files_follow_changes_setting.setObjectName(
            "playlistFilesFollowChangesCheckBox"
        )
        # 0.8.61 (part playlist-index): how a move or rename finds those playlists.
        self.playlist_index_enabled_setting: QCheckBox = WrappingCheckBox(
            "Check only the folders that changed since the last search"
        )
        self.playlist_index_enabled_setting.setObjectName("playlistIndexEnabledCheckBox")
        self.playlist_index_enabled_setting.setToolTip(
            "On: every library folder is asked whether it changed since the last search, and "
            "only the folders that changed are listed again. Off: every search lists every "
            "library folder and reads every playlist. Either way the playlist lines in Preview "
            "come from the playlists' current contents."
        )
        self.playlist_index_full_listing_days_setting = QSpinBox()
        self.playlist_index_full_listing_days_setting.setObjectName(
            "playlistIndexFullListingDaysSpinBox"
        )
        self.playlist_index_full_listing_days_setting.setRange(1, 90)
        self.playlist_index_full_listing_days_setting.setSuffix(" days")
        self.playlist_index_full_listing_days_setting.setAccessibleName(
            "Days before the playlist search lists every library folder again"
        )
        self.playlist_index_full_listing_days_setting.setToolTip(
            "The playlist search lists every library folder and reads every playlist again once "
            "its last full listing is older than this. Default 7 days."
        )
        self.playlist_index_enabled_setting.toggled.connect(
            self.playlist_index_full_listing_days_setting.setEnabled
        )
        # 0.8.64: when the index checks the whole library, and a check on request.
        self.playlist_index_check_mode_setting = QComboBox()
        self.playlist_index_check_mode_setting.setObjectName("playlistIndexCheckModeComboBox")
        for value, label in PLAYLIST_CHECK_MODES:
            self.playlist_index_check_mode_setting.addItem(label, value)
        self.playlist_index_check_mode_setting.setAccessibleName("When to check for new playlists")
        self.playlist_index_check_mode_setting.setToolTip(
            "In the background (default): the whole library is checked after start-up, after "
            "scans and every 6 hours while nothing else runs, and an Apply checks only the "
            "moving songs' own folders. Before each Apply: every Apply checks the whole library "
            "first. The others check after start-up or only after scans and when asked."
        )
        self.playlist_check_now_row = QWidget()
        self.playlist_check_now_row.setObjectName("playlistCheckNowRow")
        check_row = QHBoxLayout(self.playlist_check_now_row)
        check_row.setContentsMargins(0, 0, 0, 0)
        self.playlist_check_now_button = QPushButton("Check for new playlists now")
        self.playlist_check_now_button.setObjectName("playlistCheckNowButton")
        self.playlist_check_now_button.setToolTip(
            "Check every library folder for new and changed playlists now. The check has Pause "
            "in the Library's job controls and steps aside while an Apply runs."
        )
        self.playlist_check_status = QLabel("")
        self.playlist_check_status.setObjectName("playlistCheckStatus")
        self.playlist_check_status.setWordWrap(True)
        self.playlist_check_blocked = QLabel()
        self.playlist_check_blocked.setWordWrap(True)
        self.playlist_check_blocked.hide()
        check_row.addWidget(self.playlist_check_now_button)
        check_row.addWidget(self.playlist_check_status, 1)
        check_row.addWidget(self.playlist_check_blocked, 1)
        for follower in (self.playlist_index_check_mode_setting, self.playlist_check_now_button):
            self.playlist_index_enabled_setting.toggled.connect(follower.setEnabled)
        self.include_disc_when_single_setting: QCheckBox = WrappingCheckBox(
            "Include disc number for single-disc albums"
        )
        self.include_disc_when_single_setting.setObjectName("includeDiscWhenSingleCheckBox")
        self.include_disc_when_single_setting.setToolTip(
            "Controls single-disc numbering for standardized paths and is saved even while "
            "Keep current path is selected."
        )
        self.naming_pattern_preview = QLabel()
        self.naming_pattern_preview.setObjectName("namingPatternPreview")
        self.naming_pattern_preview.setWordWrap(True)
        self.closed_fields = QLabel("{album_artist} · {album} · {artist} · {disc_track} · {title}")
        self.closed_fields.setObjectName("namingClosedFieldList")
        self.closed_fields.setWordWrap(True)
        self.closed_fields.setToolTip(
            "Only these non-executable fields are accepted by the renderer."
        )
        self.write_policy = QLabel(
            "Flat formats rename in the current folder. Formats containing folders reorganize "
            "from the library root. Every change requires an exact preview and confirmation."
        )
        # 0.8.3: wraps, so the scrolling Naming tab never needs a horizontal scroll bar.
        self.write_policy.setWordWrap(True)
        self.write_policy.setObjectName("namingWritePolicyNote")

        self.naming_preset_setting.currentIndexChanged.connect(self._naming_preset_changed)
        self.naming_preset_list.currentItemChanged.connect(self._naming_preset_row_changed)
        self.naming_template_setting.textEdited.connect(self._naming_custom_template_edited)
        self.naming_template_setting.textChanged.connect(self._refresh_naming_pattern_preview)
        self.include_disc_when_single_setting.stateChanged.connect(self._naming_disc_policy_changed)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Seven safe presets", self.naming_preset_list)
        form.addRow("Advanced mode", self.naming_preset_setting)
        form.addRow("Path template", self.naming_template_setting)
        form.addRow("Copy shared album images", self.copy_shared_album_images_setting)
        form.addRow(
            "Update playlist files when BeatNeat moves or removes files",
            self.playlist_files_follow_changes_setting,
        )
        form.addRow("Use the playlist index", self.playlist_index_enabled_setting)
        form.addRow("List every folder again after", self.playlist_index_full_listing_days_setting)
        form.addRow("Check for new playlists", self.playlist_index_check_mode_setting)
        form.addRow("Check for new playlists now", self.playlist_check_now_row)
        form.addRow("Single-disc numbering", self.include_disc_when_single_setting)
        form.addRow("Sanitized example", self.naming_pattern_preview)
        form.addRow("Closed field list", self.closed_fields)
        form.addRow("Write policy", self.write_policy)
        # 0.8.64: the window's check for new playlists takes the button and the status line
        # (``ui/playlist_check_controller.py``) once the rows are in the window.
        controller = getattr(
            self.playlist_check_now_row.window(), "playlist_check_controller", None
        )
        attach = getattr(controller, "attach_settings", None)
        if callable(attach):
            attach(self)

    def set_values(self, settings: UserSettings) -> None:
        self._custom_naming_template = settings.naming_template
        self.naming_template_setting.setText(settings.naming_template)
        preset = naming_preset_for_template(settings.naming_template)
        preset_id = (
            KEEP_CURRENT_PATH_MODE
            if settings.path_update_mode == KEEP_CURRENT_PATH_MODE
            else "custom"
            if preset is None
            else preset.preset_id
        )
        index = self.naming_preset_setting.findData(preset_id)
        with QSignalBlocker(self.naming_preset_setting):
            self.naming_preset_setting.setCurrentIndex(index)
        self._naming_preset_changed(index)
        self.copy_shared_album_images_setting.setChecked(settings.copy_shared_album_images)
        self.playlist_files_follow_changes_setting.setChecked(
            settings.playlist_files_follow_changes
        )
        self.playlist_index_enabled_setting.setChecked(settings.playlist_index_enabled)
        self.playlist_index_full_listing_days_setting.setValue(
            settings.playlist_index_full_listing_days
        )
        self.playlist_index_full_listing_days_setting.setEnabled(settings.playlist_index_enabled)
        mode = self.playlist_index_check_mode_setting.findData(settings.playlist_index_check_mode)
        self.playlist_index_check_mode_setting.setCurrentIndex(max(0, mode))
        for follower in (self.playlist_index_check_mode_setting, self.playlist_check_now_button):
            follower.setEnabled(settings.playlist_index_enabled)
        self.include_disc_when_single_setting.setChecked(settings.include_disc_when_single)

    def values(self) -> Mapping[str, Any]:
        return {
            "path_update_mode": (
                KEEP_CURRENT_PATH_MODE
                if self.naming_preset_setting.currentData() == KEEP_CURRENT_PATH_MODE
                else "standardized"
            ),
            "naming_template": self.naming_template_setting.text(),
            "copy_shared_album_images": self.copy_shared_album_images_setting.isChecked(),
            "playlist_files_follow_changes": self.playlist_files_follow_changes_setting.isChecked(),
            "playlist_index_enabled": self.playlist_index_enabled_setting.isChecked(),
            "playlist_index_full_listing_days": (
                self.playlist_index_full_listing_days_setting.value()
            ),
            "playlist_index_check_mode": self.playlist_index_check_mode_setting.currentData(),
            "include_disc_when_single": self.include_disc_when_single_setting.isChecked(),
        }

    def field_widgets(self) -> Mapping[str, QWidget]:
        return {
            "path_update_mode": self.naming_preset_setting,
            "naming_template": self.naming_template_setting,
            "copy_shared_album_images": self.copy_shared_album_images_setting,
            "playlist_files_follow_changes": self.playlist_files_follow_changes_setting,
            "playlist_index_enabled": self.playlist_index_enabled_setting,
            "playlist_index_full_listing_days": self.playlist_index_full_listing_days_setting,
            "playlist_index_check_mode": self.playlist_index_check_mode_setting,
            "include_disc_when_single": self.include_disc_when_single_setting,
        }

    @Slot(QListWidgetItem, QListWidgetItem)
    def _naming_preset_row_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        if current is None:
            return
        preset_id = current.data(Qt.ItemDataRole.UserRole)
        index = self.naming_preset_setting.findData(preset_id)
        if index >= 0 and index != self.naming_preset_setting.currentIndex():
            self.naming_preset_setting.setCurrentIndex(index)

    @Slot(int)
    def _naming_preset_changed(self, _index: int) -> None:
        preset_id = self.naming_preset_setting.currentData()
        for row in range(self.naming_preset_list.count()):
            item = self.naming_preset_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == preset_id:
                self.naming_preset_list.setCurrentItem(item)
                break
        else:
            self.naming_preset_list.clearSelection()
            self.naming_preset_list.setCurrentRow(-1)
        is_custom = preset_id == "custom"
        keep_current = preset_id == KEEP_CURRENT_PATH_MODE
        self.naming_template_setting.setEnabled(is_custom)
        if is_custom:
            self.naming_template_setting.setText(self._custom_naming_template)
        elif not keep_current:
            self.naming_template_setting.setText(naming_preset_by_id(str(preset_id)).template)
        self._refresh_naming_pattern_preview(self.naming_template_setting.text())

    @Slot(str)
    def _naming_custom_template_edited(self, template: str) -> None:
        if self.naming_preset_setting.currentData() == "custom":
            self._custom_naming_template = template

    @Slot(int)
    def _naming_disc_policy_changed(self, _state: int) -> None:
        self._refresh_naming_pattern_preview(self.naming_template_setting.text())

    @Slot(str)
    def _refresh_naming_pattern_preview(self, template: str) -> None:
        if self.naming_preset_setting.currentData() == KEEP_CURRENT_PATH_MODE:
            self.naming_pattern_preview.setText(_KEEP_CURRENT_PATH_PREVIEW)
            return
        try:
            rendered = render_relative_mp3_path(
                template,
                NamingMetadata(
                    album_artist="Example Album Artist",
                    album="Example Album",
                    title="Example Song",
                    disc_number=1,
                    disc_total=1,
                    track_number=1,
                    track_total=10,
                    artist="Example Artist",
                ),
                include_disc_when_single=self.include_disc_when_single_setting.isChecked(),
            )
        except (NamingError, TypeError, ValueError):
            self.naming_pattern_preview.setText("Invalid template")
            return
        placement = (
            "Reorganize from library root" if len(rendered.parts) > 1 else "Keep current folder"
        )
        self.naming_pattern_preview.setText(f"{placement} → {rendered}")
