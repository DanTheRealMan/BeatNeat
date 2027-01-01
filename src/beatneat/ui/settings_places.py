"""Brief explanations and shortcuts to the single editor for a shared choice."""

from collections.abc import Callable
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout

from beatneat.ui import messages_settings as words

_NOTES = {
    ("covers", "cover_checks"): ("coverChecksNote", words.COVER_NOTE),
    ("library", "scanning"): ("containerFoldersNote", words.FOLDER_NOTE),
    ("identification", "sources"): ("sourceUsesNote", words.SOURCES_NOTE),
}

_LINKS = {
    ("audio", "damaged"): ("backup_compare_mirror_roots", words.TOOL_COMPARE_MUSIC),
    ("safety", "compare_music"): ("recovery_restore_whole_albums", words.TOOL_RESTORES),
    ("safety", "writes"): ("tag_editor_enabled", words.TAG_LINK),
    ("plex", "posters"): ("library_container_folders", words.FOLDER_LINK),
    ("identification", "research"): ("library_container_folders", words.FOLDER_LINK),
    ("library", "analytics"): ("genres_over_time_plays_account", words.ACCOUNT_LINK),
    ("automation", "batches"): ("overnight_measure", words.OVERNIGHT_LINK),
}


def add_section_guidance(
    layout: QVBoxLayout, group: str, section: str, open_field: Callable[[str], None]
) -> QPushButton | None:
    if (group, section) == ("names", "artists"):
        from beatneat.ui.artist_choices_panel import ArtistChoices

        layout.addWidget(ArtistChoices())
    key = (group, section)
    if key in _NOTES:
        name, text = _NOTES[key]
        note = QLabel(text())
        note.setObjectName(name)
        note.setWordWrap(True)
        layout.addWidget(note)
    if key in _LINKS:
        field, caption = _LINKS[key]
        button = QPushButton(caption())
        button.setObjectName(f"settingsLink_{field}")
        # Keep the same text-only shortcut when the page is built before
        # the window's initial pass that decorates command buttons.
        button.setProperty("actionIcon", "none")
        button.setProperty("kind", "quiet")
        button.setAccessibleName(button.text())
        button.setMinimumHeight(24)
        button.clicked.connect(partial(open_field, field))
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        return button
    return None
