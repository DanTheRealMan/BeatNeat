"""Settings > Tags and names > How files are named: the ready-made patterns, the parts a pattern
may hold and the live example."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from pathlib import PureWindowsPath
from typing import Any

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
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
    NamingError,
    NamingMetadata,
    naming_preset_by_id,
    naming_preset_for_template,
    render_relative_mp3_path,
    validate_naming_template,
)
from beatneat.domain.naming_parts import (
    NAMING_PARTS,
    AlbumParts,
    NamingPart,
    insert_part,
    parse_naming_pattern,
    pattern_note,
)
from beatneat.ui import review_messages as words
from beatneat.ui.local_choices import (
    Choice,
    Suggestions,
    cursor,
    folded,
    rank,
    replace_text,
)
from beatneat.ui.naming_errors import naming_error_text
from beatneat.ui.review_items import KEEP_CURRENT_PATH_MODE
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_deferred import DeferredDisplayRow
from beatneat.ui.wrapping_check_box import WrappingCheckBox

# The domain supplies the stable part names, labels and template syntax. Never
# render a translated label back into a template or use it to choose a preset.
_PART_MESSAGES = {
    "album_artist": (words.NAMING_PART_ALBUM_ARTIST, words.NAMING_ABOUT_ALBUM_ARTIST),
    "album": (words.NAMING_PART_ALBUM, words.NAMING_ABOUT_ALBUM),
    "year": (words.NAMING_PART_YEAR, words.NAMING_ABOUT_YEAR),
    "artist": (words.NAMING_PART_ARTIST, words.NAMING_ABOUT_ARTIST),
    "title": (words.NAMING_PART_TITLE, words.NAMING_ABOUT_TITLE),
    "disc_track": (words.NAMING_PART_DISC_TRACK, words.NAMING_ABOUT_DISC_TRACK),
    "track": (words.NAMING_PART_TRACK, words.NAMING_ABOUT_TRACK),
    "disc": (words.NAMING_PART_DISC, words.NAMING_ABOUT_DISC),
    "genre": (words.NAMING_PART_GENRE, words.NAMING_ABOUT_GENRE),
    "first_letter": (words.NAMING_PART_FIRST_LETTER, words.NAMING_ABOUT_FIRST_LETTER),
    "edition": (words.NAMING_PART_EDITION, words.NAMING_ABOUT_EDITION),
    "release_type": (words.NAMING_PART_RELEASE_TYPE, words.NAMING_ABOUT_RELEASE_TYPE),
}
_PRESET_MESSAGES = {
    "album-disc-track-title": words.NAMING_PRESET_ALBUM_DISC_TRACK_TITLE,
    "title-artist": words.NAMING_PRESET_TITLE_ARTIST,
    "artist-title": words.NAMING_PRESET_ARTIST_TITLE,
    "artist-album-disc-track-title": words.NAMING_PRESET_ARTIST_ALBUM_DISC_TRACK_TITLE,
    "album-title": words.NAMING_PRESET_ALBUM_TITLE,
    "disc-track-artist-title": words.NAMING_PRESET_DISC_TRACK_ARTIST_TITLE,
    "album-year-disc-track-title": words.NAMING_PRESET_ALBUM_YEAR_DISC_TRACK_TITLE,
    "year-album-disc-track-title": words.NAMING_PRESET_YEAR_ALBUM_DISC_TRACK_TITLE,
    "letter-album-year-disc-track-title": words.NAMING_PRESET_LETTER_ALBUM_YEAR_DISC_TRACK_TITLE,
}


def _preset_label(key: str, source: str) -> str:
    message = _PRESET_MESSAGES.get(key)
    return message() if message is not None and message.text == source else source


def _part_text(part: NamingPart) -> tuple[str, str]:
    messages = _PART_MESSAGES.get(part.name)
    if messages is None:
        return part.label, part.explanation
    label, explanation = messages
    return (
        label() if label.text == part.label else part.label,
        explanation() if explanation.text == part.explanation else part.explanation,
    )


# The song of the live example. It is invented.
_EXAMPLE_SONG = NamingMetadata(
    album_artist="Example Album Artist",
    album="Example Album",
    title="Example Song",
    disc_number=1,
    disc_total=1,
    track_number=1,
    track_total=10,
    artist="Example Artist",
    album_parts=AlbumParts(
        year="1969", genre="Folk", first_letter="E", edition="2012 remaster", release_type="Live"
    ),
)
DISPLAYS = (
    DeferredDisplayRow("namingPresetList", words.NAMING_PRESETS.text, caption=words.NAMING_PRESETS),
    DeferredDisplayRow(
        "namingPatternPreview", words.NAMING_EXAMPLE.text, caption=words.NAMING_EXAMPLE
    ),
    DeferredDisplayRow("namingPartsPicker", words.NAMING_PARTS.text, caption=words.NAMING_PARTS),
    DeferredDisplayRow("namingWritePolicyNote", "Write policy"),
    DeferredDisplayRow(
        "renameWholeLibraryButton", words.WHOLE_PREVIEW.text, caption=words.WHOLE_PREVIEW
    ),
    DeferredDisplayRow("playlistCheckNowRow", "Check for new playlists now"),
)
# 0.8.64: when the playlist index checks the whole library (playlist_index_check_mode).
PLAYLIST_CHECK_MODES: tuple[tuple[str, str], ...] = (
    ("background", "In the background"),
    ("each_apply", "Before each Apply"),
    ("app_open", "Once when BeatNeat opens"),
    ("manual", "Only after scans and when asked"),
)


def naming_suggestions(edit: QLineEdit) -> Suggestions:
    def fragment() -> str:
        before = edit.text()[: cursor(edit)]
        start = before.rfind("{")
        if start < 0 or not all(c.isalnum() or c == "_" for c in before[start + 1 :]):
            return ""
        return before[start:]

    def matches(query: str) -> list[Choice]:
        if not query:
            return []
        needle = folded(query[1:])
        found = [
            Choice(f"{label} · {part.field}", part.field, names=("{" + part.name, "{" + label))
            for part in NAMING_PARTS
            for label in (_part_text(part)[0],)
            if part.name.startswith(needle) or folded(label).startswith(needle)
        ]
        return sorted(found, key=lambda choice: rank(query, choice.names))

    def bounds() -> tuple[int, int]:
        """The part at the cursor, up to its closing brace."""
        pos = end = cursor(edit)
        text = edit.text()
        while end < len(text) and (text[end].isalnum() or text[end] == "_"):
            end += 1
        return pos - len(fragment()), end + (text[end : end + 1] == "}")

    def unfinished() -> bool:
        """Nobody means to leave ``{alb`` in a pattern, so Enter finishes it with the marked
        row. ``{album}`` is whole, and Enter leaves it alone."""
        return edit.text()[slice(*bounds())] not in {part.field for part in NAMING_PARTS}

    def choose(option: Choice) -> None:
        replace_text(edit, option.value, *bounds())

    return Suggestions(edit, matches, choose, query=fragment, existing=unfinished)


class NamingPartsPicker(QWidget):
    """The parts a pattern may hold: a button that adds each, with one line about it."""

    part_chosen = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("namingPartsPicker")
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(6)
        layout.setColumnStretch(1, 1)
        self.hint = QLabel(words.NAMING_HINT(start="<", end=">"))
        self.hint.setObjectName("namingPartsHint")
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint, 0, 0, 1, 2)
        self.buttons: dict[str, QPushButton] = {}
        for row, part in enumerate(NAMING_PARTS, start=1):
            label, explanation = _part_text(part)
            button = QPushButton(label)
            button.setObjectName(f"namingPart_{part.name}")
            button.setAccessibleName(words.NAMING_ADD_PART(part=label))
            button.setAccessibleDescription(explanation)
            button.setToolTip(words.NAMING_INSERTS(insert=part.insert.strip()))
            button.clicked.connect(partial(self.part_chosen.emit, part.name))
            text = QLabel(explanation)
            text.setObjectName(f"namingPartText_{part.name}")
            text.setTextFormat(Qt.TextFormat.PlainText)
            text.setWordWrap(True)
            text.setBuddy(button)
            layout.addWidget(button, row, 0, Qt.AlignmentFlag.AlignTop)
            layout.addWidget(text, row, 1, Qt.AlignmentFlag.AlignVCenter)
            self.buttons[part.name] = button
        width = max(button.sizeHint().width() for button in self.buttons.values())
        for button in self.buttons.values():
            button.setMinimumWidth(width)


class PathNamingSettingsGroup(QObject):
    def __init__(
        self,
        settings: UserSettings,
        *,
        parent: QObject | None = None,
        rename: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.rename_whole = QPushButton(words.WHOLE_OPEN())
        self.rename_whole.setObjectName("renameWholeLibraryButton")
        self.rename_whole.setToolTip(words.WHOLE_TIP())
        self.rename_whole.setAccessibleName(words.WHOLE_OPEN())
        self.rename_whole.setAccessibleDescription(words.WHOLE_TIP())
        if rename is not None:
            self.rename_whole.clicked.connect(rename)
        else:
            self.rename_whole.setEnabled(False)
        self.naming_preset_setting = QComboBox()
        self.naming_preset_setting.setObjectName("namingPresetComboBox")
        self.naming_preset_setting.addItem(words.NAMING_KEEP(), KEEP_CURRENT_PATH_MODE)
        for preset in NAMING_PRESETS:
            self.naming_preset_setting.addItem(
                _preset_label(preset.preset_id, preset.label), preset.preset_id
            )
        self.naming_preset_setting.addItem(words.NAMING_CUSTOM(), "custom")
        self.naming_template_setting = QLineEdit()
        self.naming_template_setting.setObjectName("namingTemplateEdit")
        self.naming_preset_list: QListWidget = QListWidget()
        self.naming_preset_list.setObjectName("namingPresetList")
        self.naming_preset_list.setAccessibleName(words.NAMING_PRESETS())
        safe_choices = (
            (KEEP_CURRENT_PATH_MODE, words.NAMING_KEEP(), words.NAMING_CURRENT()),
            *(
                (preset.preset_id, _preset_label(preset.preset_id, preset.label), preset.template)
                for preset in NAMING_PRESETS
            ),
        )
        for preset_id, label, template in safe_choices:
            placement = (
                words.NAMING_UNCHANGED()
                if preset_id == KEEP_CURRENT_PATH_MODE
                else words.NAMING_FOLDERS()
                if "/" in template or "\\" in template
                else words.NAMING_INSIDE()
            )
            # 0.8.37 (part LE): a preset names no extension; each file keeps its own.
            keep = preset_id == KEEP_CURRENT_PATH_MODE
            shown = f"{placement} · " + (template if keep else words.NAMING_EXTENSION())
            item = QListWidgetItem(f"{label}\n{shown}")
            item.setData(Qt.ItemDataRole.UserRole, preset_id)
            item.setToolTip(
                f"{placement}."
                if keep
                else words.NAMING_TIP(placement=placement, template=template)
            )
            self.naming_preset_list.addItem(item)
        self.naming_preset_list.setWordWrap(True)
        # Every pattern at once: a row is 40 px high, with 5 px above and below and a line.
        self.naming_preset_list.setMinimumHeight(self.naming_preset_list.count() * 51 + 2)
        self.copy_shared_album_images_setting: QCheckBox = WrappingCheckBox(
            "Keep a copy of shared images in the new folder for a partial album move"
        )
        self.copy_shared_album_images_setting.setObjectName("copySharedAlbumImagesCheckBox")
        self.move_folder_rest_setting: QCheckBox = WrappingCheckBox(
            "Scans, logs and playlists move along when the whole album moves"
        )
        self.move_folder_rest_setting.setObjectName("moveFolderRestCheckBox")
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
        self.playlist_check_now_button = QPushButton(words.LISTS_CHECK_NOW())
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
        # A pattern may hold < and >, which Qt would take for rich text.
        self.naming_pattern_preview.setTextFormat(Qt.TextFormat.PlainText)
        self.parts_picker = NamingPartsPicker()
        self.parts_picker.part_chosen.connect(self._add_part)
        self.write_policy = QLabel(words.NAMING_POLICY_MOVE() + "\n" + words.NAMING_POLICY_ALBUM())
        self.write_policy.setTextFormat(Qt.TextFormat.PlainText)
        # 0.8.3: wraps, so the scrolling Naming tab never needs a horizontal scroll bar.
        self.write_policy.setWordWrap(True)
        self.write_policy.setObjectName("namingWritePolicyNote")

        self.naming_preset_setting.currentIndexChanged.connect(self._naming_preset_changed)
        self.naming_preset_list.currentItemChanged.connect(self._naming_preset_row_changed)
        naming_suggestions(self.naming_template_setting)
        self.naming_template_setting.textEdited.connect(self._naming_custom_template_edited)
        self.naming_template_setting.textChanged.connect(self._refresh_naming_pattern_preview)
        self.include_disc_when_single_setting.stateChanged.connect(self._naming_disc_policy_changed)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(words.NAMING_PRESETS(), self.naming_preset_list)
        form.addRow("Advanced mode", self.naming_preset_setting)
        form.addRow("Path template", self.naming_template_setting)
        form.addRow(
            field_caption("copy_shared_album_images", "Copy shared album images"),
            self.copy_shared_album_images_setting,
        )
        form.addRow("Move an album's other files", self.move_folder_rest_setting)
        form.addRow(
            "Update playlist files when BeatNeat moves or removes files",
            self.playlist_files_follow_changes_setting,
        )
        form.addRow("Use the playlist index", self.playlist_index_enabled_setting)
        form.addRow("List every folder again after", self.playlist_index_full_listing_days_setting)
        form.addRow("Check for new playlists", self.playlist_index_check_mode_setting)
        form.addRow(words.LISTS_CHECK_NOW(), self.playlist_check_now_row)
        form.addRow("Single-disc numbering", self.include_disc_when_single_setting)
        form.addRow(words.NAMING_EXAMPLE(), self.naming_pattern_preview)
        form.addRow(words.NAMING_PARTS(), self.parts_picker)
        form.addRow("Write policy", self.write_policy)
        form.addRow(words.WHOLE_PREVIEW(), self.rename_whole)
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
        self.move_folder_rest_setting.setChecked(settings.move_folder_rest)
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
            "move_folder_rest": self.move_folder_rest_setting.isChecked(),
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
            "move_folder_rest": self.move_folder_rest_setting,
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

    @Slot(str)
    def _add_part(self, name: str) -> None:
        """Add a part at the cursor. A ready-made pattern becomes the start of an own one."""

        part: NamingPart = next(part for part in NAMING_PARTS if part.name == name)
        editor = self.naming_template_setting
        own = self.naming_preset_setting.currentData() == "custom"
        pattern = editor.text()
        # Without a cursor of the user's own the part goes where it usually stands.
        cursor = editor.cursorPosition() if own else 0
        changed, cursor = insert_part(pattern, cursor, part)
        self._custom_naming_template = changed
        if own:
            editor.setText(changed)
        else:
            self.naming_preset_setting.setCurrentIndex(
                self.naming_preset_setting.findData("custom")
            )
        editor.setCursorPosition(cursor)

    @Slot(int)
    def _naming_disc_policy_changed(self, _state: int) -> None:
        self._refresh_naming_pattern_preview(self.naming_template_setting.text())

    @Slot(str)
    def _refresh_naming_pattern_preview(self, template: str) -> None:
        if self.naming_preset_setting.currentData() == KEEP_CURRENT_PATH_MODE:
            self.naming_pattern_preview.setText(words.NAMING_KEEP_PREVIEW())
            return
        try:
            text = self._example(template)
        except (NamingError, TypeError, ValueError):
            # The path template's own row says what is wrong.
            self.naming_pattern_preview.setText(words.NAMING_NO_EXAMPLE())
            return
        self.naming_pattern_preview.setText(text)

    def _example(self, template: str) -> str:
        """The invented song under ``template``, and examples without optional details."""

        validate_naming_template(template)

        def named(parts: AlbumParts) -> PureWindowsPath:
            return render_relative_mp3_path(
                template,
                replace(_EXAMPLE_SONG, album_parts=parts),
                include_disc_when_single=self.include_disc_when_single_setting.isChecked(),
            )

        example = _EXAMPLE_SONG.album_parts or AlbumParts()
        rendered = named(example)
        placement = words.NAMING_ROOT() if len(rendered.parts) > 1 else words.NAMING_SAME()
        lines = [f"{placement} → {rendered}"]
        fields = parse_naming_pattern(template).fields
        if {"edition", "release_type"} & fields:
            without = replace(example, edition=None, release_type=None)
            lines.append(f"{words.NAMING_WITHOUT_RELEASE()} → {named(without)}")
        if "year" in fields or "genre" in fields:
            nameless = replace(example, year=None, genre=None)
            if "year" in fields and "genre" in fields:
                missing = words.NAMING_WITHOUT_BOTH()
            elif "year" in fields:
                missing = words.NAMING_WITHOUT_YEAR()
            else:
                missing = words.NAMING_WITHOUT_GENRE()
            lines.append(f"{missing} → {named(nameless)}")
        note = pattern_note(template)
        if note is not None:
            lines.append(naming_error_text(note))
        return "\n".join(lines)
