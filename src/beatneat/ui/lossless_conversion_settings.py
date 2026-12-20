"""Settings > Library > Lossless conversion controls.

The settings of the WAV/SHN to FLAC conversion: the conversion itself and the replacement of
converted originals (both on by default), the FLAC compression level and the ffmpeg executable,
with a live "ffmpeg found / not found" line like fpcalc's. When ffmpeg cannot be found the
conversion is disabled and the built-in player refuses APE files (it decodes them with the same
ffmpeg); nothing else is affected. Two WAV rows sit beside them: whether a WAV tag write also
writes the RIFF INFO list, and whether Full Auto and processing convert WAV files or tag them in
place. Two Matroska rows (0.8.62): whether a Matroska or WebM write also writes the names FFmpeg
reads, and whether audio-only .webm and .mkv files are proposed the .mka name media servers add.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QSpinBox, QWidget

from beatneat.application.mka_names import SETTING_LABEL as MKA_SETTING_LABEL
from beatneat.audio.lossless_codec import FfmpegAvailability, FfmpegCodec
from beatneat.config import UserSettings
from beatneat.ui.window_text import breakable_at_separators
from beatneat.ui.wrapping_check_box import WrappingCheckBox


def _ffmpeg_availability(executable: str) -> FfmpegAvailability:
    return FfmpegCodec(executable=executable).availability()


class LosslessConversionSettingsGroup:
    """Build, load and read the lossless-conversion rows of a Settings form."""

    def __init__(
        self,
        settings: UserSettings,
        *,
        availability: Callable[[str], FfmpegAvailability] | None = None,
        program_row: Callable[[QLineEdit, Callable[[], None]], QWidget] | None = None,
    ) -> None:
        # Looked up at call time, so the module-level resolver can be replaced (tests).
        self._availability = availability or (lambda name: _ffmpeg_availability(name))
        self._program_row = program_row
        self.enabled = WrappingCheckBox("Convert WAV and SHN to FLAC (lossless)")
        self.enabled.setObjectName("losslessConversionEnabledCheckBox")
        self.enabled.setAccessibleName("Convert WAV and SHN files to FLAC losslessly")
        self.enabled.setToolTip(
            "On by default. Full Auto does not research SHN files, nor WAV files unless WAV "
            "files in Full Auto and processing is Tag in place. When this is on, "
            "Library > Convert to FLAC and Full Auto write a FLAC next to each one (same folder, "
            "same name) and keep it only after its decoded audio is proven identical to the "
            "original's. When it is off, WAV and SHN files are left exactly as they are."
        )
        self.replace_originals = WrappingCheckBox(
            "Replace converted originals (originals move to the recovery folder)"
        )
        self.replace_originals.setObjectName("losslessReplaceOriginalsCheckBox")
        self.replace_originals.setAccessibleName(
            "Move converted WAV and SHN originals to the recovery folder"
        )
        self.replace_originals.setToolTip(
            "On by default. After a verified conversion the original WAV or SHN moves to "
            "verified managed recovery in the backup folder (Settings > Backups and "
            "recovery); it is "
            "never "
            "deleted, and Undo brings it back. When this is off, the FLAC is written next to the "
            "original and the original stays. Sidecar files (.txt, .md5, .ffp, .cue ...) are "
            "never touched."
        )
        self.compression_level = QSpinBox()
        self.compression_level.setObjectName("flacCompressionLevelSpinBox")
        self.compression_level.setAccessibleName("FLAC compression level")
        self.compression_level.setRange(0, 8)
        self.compression_level.setToolTip(
            "0 is fastest, 8 is smallest; every level is lossless and plays everywhere. On typical "
            "WAV files level 8 is 1-5% smaller than level 5 and about 20% slower."
        )
        self.conversion_workers = QSpinBox()
        self.conversion_workers.setObjectName("conversionWorkersSpinBox")
        self.conversion_workers.setAccessibleName("Conversion workers")
        self.conversion_workers.setRange(1, 32)
        self.conversion_location = QComboBox()
        self.conversion_location.setObjectName("conversionLocationCombo")
        self.conversion_location.setAccessibleName("Default format conversion location")
        for label, value in (
            ("Beside the original", "beside"),
            ("Mirror tree", "mirror_tree"),
            ("Replace the original", "replace"),
            ("Export only", "export_only"),
        ):
            self.conversion_location.addItem(label, value)
        self.conversion_export_by_album = WrappingCheckBox("Group exports by artist and album")
        self.conversion_export_by_album.setObjectName("conversionExportByAlbumCheckBox")
        self.conversion_export_by_album.setAccessibleName("Group exports by artist and album")
        self.conversion_cover_max_dimension = QSpinBox()
        self.conversion_cover_max_dimension.setObjectName("conversionCoverMaxDimensionSpinBox")
        self.conversion_cover_max_dimension.setAccessibleName("Maximum converted cover size")
        self.conversion_cover_max_dimension.setRange(0, 10_000)
        self.conversion_cover_max_dimension.setSpecialValueText("Keep original size")
        # 0.8.61: the WAV rows (wav_riff_info_tags, wav_riff_info_text, wav_processing).
        self.wav_riff_info = WrappingCheckBox("Also write the RIFF INFO list")
        self.wav_riff_info.setObjectName("wavRiffInfoTagsCheckBox")
        self.wav_riff_info.setAccessibleName("WAV tag writes also write the RIFF INFO list")
        self.wav_riff_info.setToolTip(
            "On by default. A WAV tag write sets the ID3 chunk and gives the RIFF INFO list the "
            "same title, artist, album, date, genre and track, which Windows and many players "
            "read instead. Off writes the ID3 chunk only and keeps the INFO list exactly as it is."
        )
        self.wav_riff_info_text = QComboBox()
        self.wav_riff_info_text.setObjectName("wavRiffInfoTextCombo")
        self.wav_riff_info_text.setAccessibleName("How RIFF INFO texts are stored")
        for label, value in (("Windows-compatible", "windows_compatible"), ("UTF-8", "utf8")):
            self.wav_riff_info_text.addItem(label, value)
        self.wav_riff_info_text.setToolTip(
            "Windows-compatible (default): Windows-1252, which File Explorer reads, and UTF-8 "
            "only for a text with characters Windows-1252 cannot hold. UTF-8: every text in "
            "UTF-8, which newer players read and older Windows tools show wrongly."
        )
        self.wav_riff_info.toggled.connect(self.wav_riff_info_text.setEnabled)
        # 0.8.62: the Matroska and WebM row (matroska_ffmpeg_names).
        self.matroska_ffmpeg_names = WrappingCheckBox("Also write the names FFmpeg reads")
        self.matroska_ffmpeg_names.setObjectName("matroskaFfmpegNamesCheckBox")
        self.matroska_ffmpeg_names.setAccessibleName(
            "Matroska tag writes also write the names FFmpeg-based players read"
        )
        self.matroska_ffmpeg_names.setToolTip(
            "On by default. A Matroska or WebM tag write also puts ALBUM, ALBUM_ARTIST, DATE "
            "and DISC in the album tag, which FFmpeg-based players (Jellyfin, Emby, mpv) read. "
            "Off writes the Matroska tag names only, for players built on the specification."
        )
        # 0.8.62: the .mka names media servers add (matroska_rename_to_mka).
        self.matroska_rename_to_mka = WrappingCheckBox(
            "Propose the .mka name for audio-only .webm and .mkv files"
        )
        self.matroska_rename_to_mka.setObjectName("matroskaRenameToMkaCheckBox")
        self.matroska_rename_to_mka.setAccessibleName(
            "Propose renaming audio-only WebM and MKV files to .mka"
        )
        self.matroska_rename_to_mka.setToolTip(
            "Off by default. Plex, Jellyfin, Emby and Navidrome skip .webm files and audio-only "
            ".mkv files and add the same file named .mka. On, Tools > Audio files > Files named "
            "as another format proposes the .mka name for each file whose every track is audio, "
            "with a preview, a verified backup and Undo. Keep it off when a web browser plays "
            "your files directly: browsers play .webm, not .mka."
        )
        self.wav_processing = QComboBox()
        self.wav_processing.setObjectName("wavProcessingCombo")
        self.wav_processing.setAccessibleName("WAV files in Full Auto and processing")
        for label, value in (
            ("Convert to FLAC first", "convert_to_flac"),
            ("Tag in place", "tag_in_place"),
        ):
            self.wav_processing.addItem(label, value)
        self.wav_processing.setToolTip(
            "Convert to FLAC first (default): Full Auto converts WAV files with the lossless "
            "conversion and processes the new FLAC files. Tag in place: Full Auto and Process "
            "research WAV files and write their tags and cover in the WAV itself."
        )
        self.ffmpeg_executable = QLineEdit()
        self.ffmpeg_executable.setObjectName("ffmpegExecutableEdit")
        self.ffmpeg_executable.setAccessibleName("ffmpeg executable")
        self.ffmpeg_executable.setPlaceholderText("ffmpeg or an absolute executable path")
        self.ffmpeg_executable.setToolTip(
            "ffmpeg decodes WAV and SHN and encodes FLAC, and the built-in player decodes APE "
            "with it; ffprobe must be in the same folder or on PATH. Leave 'ffmpeg' to use the "
            "one on PATH."
        )
        self.ffmpeg_executable.editingFinished.connect(self.refresh_availability)
        self.status = QLabel()
        self.status.setObjectName("ffmpegStatusLabel")
        self.status.setAccessibleName("ffmpeg availability")
        self.status.setWordWrap(True)
        self.enabled.toggled.connect(self._update_enabled)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Lossless conversion", self.enabled)
        form.addRow("Converted originals", self.replace_originals)
        form.addRow("FLAC compression level", self.compression_level)
        form.addRow("Conversion workers", self.conversion_workers)
        form.addRow("Default conversion location", self.conversion_location)
        form.addRow("Export folders", self.conversion_export_by_album)
        form.addRow("Maximum converted cover size", self.conversion_cover_max_dimension)
        form.addRow("WAV files in Full Auto and processing", self.wav_processing)
        form.addRow("WAV: also write RIFF INFO", self.wav_riff_info)
        form.addRow("RIFF INFO text", self.wav_riff_info_text)
        form.addRow("Matroska: also write FFmpeg names", self.matroska_ffmpeg_names)
        form.addRow(MKA_SETTING_LABEL, self.matroska_rename_to_mka)
        form.addRow(
            "ffmpeg executable",
            self._program_row(self.ffmpeg_executable, self.refresh_availability)
            if self._program_row is not None
            else self.ffmpeg_executable,
        )
        form.addRow("ffmpeg status", self.status)

    def set_values(self, settings: UserSettings) -> None:
        self.enabled.setChecked(settings.lossless_conversion_enabled)
        self.replace_originals.setChecked(settings.lossless_conversion_replace_originals)
        self.compression_level.setValue(settings.flac_compression_level)
        self.conversion_workers.setValue(settings.conversion_workers)
        self.conversion_location.setCurrentIndex(
            self.conversion_location.findData(settings.conversion_location)
        )
        self.conversion_export_by_album.setChecked(settings.conversion_export_by_album)
        self.conversion_cover_max_dimension.setValue(settings.conversion_cover_max_dimension)
        self.wav_processing.setCurrentIndex(self.wav_processing.findData(settings.wav_processing))
        self.wav_riff_info.setChecked(settings.wav_riff_info_tags)
        self.wav_riff_info_text.setCurrentIndex(
            self.wav_riff_info_text.findData(settings.wav_riff_info_text)
        )
        self.wav_riff_info_text.setEnabled(settings.wav_riff_info_tags)
        self.matroska_ffmpeg_names.setChecked(settings.matroska_ffmpeg_names)
        self.matroska_rename_to_mka.setChecked(settings.matroska_rename_to_mka)
        self.ffmpeg_executable.setText(settings.ffmpeg_executable)
        self._update_enabled(settings.lossless_conversion_enabled)
        self.refresh_availability()

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "lossless_conversion_enabled": self.enabled.isChecked(),
            "lossless_conversion_replace_originals": self.replace_originals.isChecked(),
            "flac_compression_level": self.compression_level.value(),
            "conversion_workers": self.conversion_workers.value(),
            "conversion_location": self.conversion_location.currentData(),
            "conversion_export_by_album": self.conversion_export_by_album.isChecked(),
            "conversion_cover_max_dimension": self.conversion_cover_max_dimension.value(),
            "wav_processing": self.wav_processing.currentData(),
            "wav_riff_info_tags": self.wav_riff_info.isChecked(),
            "wav_riff_info_text": self.wav_riff_info_text.currentData(),
            "matroska_ffmpeg_names": self.matroska_ffmpeg_names.isChecked(),
            "matroska_rename_to_mka": self.matroska_rename_to_mka.isChecked(),
            "ffmpeg_executable": self.ffmpeg_executable.text().strip() or "ffmpeg",
        }

    def refresh_availability(self) -> None:
        """Show whether ffmpeg resolves, without running it."""

        executable = self.ffmpeg_executable.text().strip() or "ffmpeg"
        try:
            availability = self._availability(executable)
        except Exception:  # the status line never breaks Settings
            self._show_status("Blocked — ffmpeg availability could not be determined safely.")
            return
        if availability.available:
            self._show_status(f"Available — {availability.ffmpeg}")
        else:
            self._show_status(f"Blocked — {availability.reason}")

    def _show_status(self, text: str) -> None:
        # 0.8.26: a long path wraps at its folders (a zero-width space after each separator)
        # instead of being cut at the pane's edge; the tooltip keeps it whole.
        self.status.setText(breakable_at_separators(text))
        self.status.setToolTip(text)

    def _update_enabled(self, enabled: bool) -> None:
        self.replace_originals.setEnabled(enabled)
        self.compression_level.setEnabled(enabled)
