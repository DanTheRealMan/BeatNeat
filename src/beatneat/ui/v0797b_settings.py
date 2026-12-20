"""Settings rows for the speech add-on, MPEG Layer II files under .mp3, and Plex regroup
verification, duplicate albums and agent matches.

* Settings > Naming, below Speech recognition model: the speech add-on's machine-local device,
  compute type, CPU threads and model download (``content_speech_*``).
* Settings > Library, below Lossless conversion: MPEG Layer II under an .mp3 name
  (``mp2_in_mp3_container``, ``mp2_conversion_bitrate``).
* Settings > Integrations, below the Plex regroup rows: the regroup verification's settle
  (``plex_regroup_verify_attempts``, ``plex_regroup_verify_delay_seconds``), mixed duplicate-album
  groups (``plex_album_consolidation_mixed_groups``) and Plex agent matches of same-named acts
  (``plex_agent_mismatch_*``).

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/v0797b.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

SPEECH_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "content_speech_device",
        "Speech recognition device",
        "contentSpeechDeviceComboBox",
        "Where the speech add-on runs its model on this computer",
        (("CPU · Recommended", "cpu"), ("NVIDIA GPU (CUDA)", "cuda"), ("Automatic", "auto")),
        terms=("speech", "whisper", "CUDA", "GPU", "CPU"),
    ),
    _Row(
        "content_speech_compute_type",
        "Speech recognition precision",
        "contentSpeechComputeTypeComboBox",
        "The number format the speech model computes in",
        (
            ("8-bit integers · Recommended", "int8"),
            ("8-bit weights, 16-bit compute", "int8_float16"),
            ("16-bit floats", "float16"),
            ("32-bit floats", "float32"),
            ("The model's own", "default"),
        ),
        terms=("speech", "int8", "float16", "compute type"),
    ),
    _Row(
        "content_speech_cpu_threads",
        "Speech recognition CPU threads",
        "contentSpeechCpuThreadsSpinBox",
        "How many processor threads the speech model uses (0: the library's default)",
        minimum=0,
        maximum=64,
        suffix=" threads",
        terms=("speech", "threads", "cores"),
    ),
    _Row(
        "content_speech_model_download",
        "Speech model download",
        "contentSpeechModelDownloadComboBox",
        "Whether a speech model not yet on this computer may be downloaded",
        (("Never download · Recommended", "never"), ("Allow a download", "allow")),
        terms=("speech", "model download", "Hugging Face", "offline"),
    ),
)
LIBRARY_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "mp2_in_mp3_container",
        "MPEG Layer II under .mp3",
        "mp2InMp3ContainerComboBox",
        "What happens to MPEG Layer II audio under an .mp3 name",
        (
            ("Convert to a real MP3 · Recommended", "convert_to_mp3"),
            ("Rename to .mp2", "rename_to_mp2"),
            ("Report only", "report"),
        ),
        terms=("mp2", "Layer II", "convert", "libmp3lame"),
    ),
    _Row(
        "mp2_conversion_bitrate",
        "MP2 conversion bitrate",
        "mp2ConversionBitrateComboBox",
        "The MP3 bitrate a Layer II file is converted at",
        (
            ("CBR 320 kbps · Recommended", "cbr_320"),
            ("The source's bitrate", "match_source"),
            ("LAME V0 (variable)", "vbr_v0"),
        ),
        terms=("mp2", "bitrate", "320 kbps", "V0"),
    ),
)
PLEX_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "plex_regroup_verify_attempts",
        "Plex regroup: verification checks",
        "plexRegroupVerifyAttemptsSpinBox",
        "How many times a regroup checks Plex before it is journaled unverified",
        minimum=1,
        maximum=10,
        suffix=" checks",
        terms=("regroup", "unverified", "settle", "LaserLight"),
    ),
    _Row(
        "plex_regroup_verify_delay_seconds",
        "Plex regroup: wait between checks",
        "plexRegroupVerifyDelaySecondsSpinBox",
        "How long a regroup waits between its verification checks",
        minimum=0,
        maximum=300,
        suffix=" s",
        terms=("regroup", "settle delay", "unverified"),
    ),
    _Row(
        "plex_album_consolidation_mixed_groups",
        "Duplicate albums across folders",
        "plexAlbumConsolidationMixedGroupsComboBox",
        "How a duplicate-album group with containers in several folders is consolidated",
        (
            ("Merge each folder's containers · Recommended", "same_folder_parts"),
            ("Decide the whole group", "whole_group"),
        ),
        terms=("same folder", "cross-folder", "consolidate", "Blade Runner", "held"),
    ),
    _Row(
        "plex_agent_mismatch_detection",
        "Plex agent matches of same-named acts",
        "plexAgentMismatchDetectionComboBox",
        "Whether Plex artists matched to another act of the same name are found",
        (("Compare MusicBrainz ids · Recommended", "musicbrainz_ids"), ("Off", "off")),
        terms=("agent match", "same name", "The Other Ones", "MusicBrainz"),
    ),
    _Row(
        "plex_agent_mismatch_fix",
        "Plex agent mismatch: fix",
        "plexAgentMismatchFixComboBox",
        "How a Plex artist matched to another act is fixed",
        (
            ("Match the right entry, else unmatch · Recommended", "match_or_unmatch"),
            ("Unmatch", "unmatch"),
            ("Report only", "report"),
        ),
        terms=("fix match", "unmatch", "agent"),
    ),
    _Row(
        "plex_agent_mismatch_min_files",
        "Plex agent mismatch: files that agree",
        "plexAgentMismatchMinFilesSpinBox",
        "How many files must name the same MusicBrainz artist before a mismatch is reported",
        minimum=1,
        maximum=50,
        suffix=" files",
        terms=("agent match", "MusicBrainz artist id"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {
    row.field: row.label for row in (*SPEECH_ROWS, *LIBRARY_ROWS, *PLEX_ROWS)
}


class PartB0797SettingsGroup(ScalarSettingsEditors):
    """Build, load and read the speech, MPEG Layer II and Plex rows of three Settings forms."""

    rows = tuple(
        ScalarSettingRow.from_choice_or_number(row)
        for row in (*SPEECH_ROWS, *LIBRARY_ROWS, *PLEX_ROWS)
    )

    def add_speech_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, SPEECH_ROWS)

    def add_library_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, LIBRARY_ROWS)

    def add_plex_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, PLEX_ROWS)


__all__ = ["LIBRARY_ROWS", "PLEX_ROWS", "ROW_LABELS", "SPEECH_ROWS", "PartB0797SettingsGroup"]
