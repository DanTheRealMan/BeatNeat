"""Settings > Plex: synchronization and music sidecar preferences."""

from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel

from beatneat.ui import messages_pages as words
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors


class PlexPolicySettingsGroup(ScalarSettingsEditors):
    def add_rows(self, form: QFormLayout) -> None:
        for row in self._rows:
            control = self.controls[row.field]
            form.addRow(field_caption(row.field, row.label), control)
            if row.field == "plex_sync_mode" and isinstance(control, QComboBox):
                self._add_prepare_note(form, control)

    @staticmethod
    def _add_prepare_note(form: QFormLayout, mode: QComboBox) -> None:
        note = QLabel(words.CONTENT_PREPARE_NOTE())
        note.setWordWrap(True)
        note.setObjectName("plexPrepareNote")
        note.setAccessibleName(note.text())
        mode.setAccessibleName(words.CONTENT_PLEX())
        form.addRow(note)

        def refresh() -> None:
            chosen = mode.currentData() == "prepare"
            note.setVisible(chosen)
            mode.setAccessibleDescription(note.text() if chosen else "")

        mode.currentIndexChanged.connect(refresh)
        refresh()

    rows = (
        ScalarSettingRow(
            "plex_music_nfo_enabled",
            "Plex music sidecars",
            "plexMusicNfoEnabledCheckBox",
            "Plex music sidecars",
            "switch",
            text="Offer artist and album NFO exports",
        ),
        ScalarSettingRow(
            "plex_sync_mode",
            "Update mode",
            "plexSyncModeComboBox",
            "",
            "choice",
            (
                ("Manual · Recommended while testing", "manual"),
                ("Automatic after a committed Apply", "automatic"),
                ("Prepare and show me", "prepare"),
            ),
            terms=("preview each change", "prepare", "approval"),
        ),
        ScalarSettingRow(
            "plex_refresh_metadata",
            "Reconciliation",
            "plexRefreshMetadataCheckBox",
            "",
            "switch",
            text="Synchronize and lock changed fields on matched Plex tracks",
        ),
        ScalarSettingRow(
            "plex_empty_field_policy",
            "When media is blank",
            "plexEmptyFieldPolicyComboBox",
            "",
            "choice",
            (
                ("Preserve existing Plex value · Recommended", "preserve_plex"),
                ("Flag Plex Value for Review", "review_plex"),
                ("Clear Supported Plex Album/Date Fields", "clear_plex"),
            ),
            tooltip=(
                "Controls reconciliation when the media tag is blank but Plex has a value. "
                "Preserve avoids destructive clearing; Review reports the Plex value as an "
                "import suggestion; Clear affects only album and date because empty title, "
                "artist, and artwork are never deleted automatically."
            ),
        ),
        ScalarSettingRow(
            "plex_playlist_carry",
            "Playlists",
            "plexPlaylistCarryCheckBox",
            "Keep Plex playlist entries when files move",
            "switch",
            text="Keep playlist entries when files are renamed, replaced or removed",
            tooltip=(
                "Before a write renames a file, a lossless conversion replaces it or a duplicate "
                "copy is removed, its static Plex playlist entries are recorded; once the "
                "renamed file, the FLAC or the kept copy is in Plex it takes the same place in "
                "each playlist. Plex otherwise drops those entries when its scan deletes the "
                "old item. Smart playlists and media files are not changed; no playlist gets a "
                "second copy."
            ),
        ),
        ScalarSettingRow(
            "plex_playlist_refresh_existing",
            "Let a recipe refresh a playlist you made in Plex",
            "plexPlaylistRefreshExistingCheckBox",
            "Allow a recipe to refresh a playlist you made in Plex",
            "switch",
            text="Let a recipe refresh a playlist you made in Plex",
        ),
        ScalarSettingRow(
            "plex_playlist_repeat_write_enabled",
            "Allow removing repeats from Plex playlists",
            "plexPlaylistRepeatWriteEnabledCheckBox",
            "Allow removing repeats from Plex playlists",
            "switch",
            text="Allow removing repeats from Plex playlists",
        ),
        ScalarSettingRow(
            "plex_playlist_repeat_keep",
            "Which occurrence to keep",
            "plexPlaylistRepeatKeepComboBox",
            "Which occurrence to keep",
            "choice",
            (("First", "first"), ("Last", "last")),
        ),
        ScalarSettingRow(
            "plex_rename_user_data_carry",
            "Ratings and plays",
            "plexRenameUserDataCarryComboBox",
            "Plex ratings and plays of renamed files",
            "choice",
            (
                ("Carry them to the renamed file · Recommended", "carry"),
                ("Leave them to Plex (kept only when Plex matches the same track)", "off"),
            ),
            tooltip=(
                "Before a write renames or moves a file, its Plex rating, plays, collections and "
                "labels are recorded; once Plex indexes the new name, its new item receives "
                "them. Plex otherwise keeps the rating and plays only when it matches the "
                "renamed file to the same track, and never keeps its collections and labels."
            ),
        ),
    )
