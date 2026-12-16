"""Settings rows for non-music content, short-clip fingerprints, representative-cover keywords and
Plex regrouping.

* `NonMusicContentSettingsGroup`: non-music detection, grouping and local speech
  recognition in Identification and research, and clearing reviewer values in Tags and names.
* Settings > Fingerprinting, below the missing-fingerprints run
  (:class:`ShortClipFingerprintSettingsGroup`): containment matching of clips under 30 s and
  clips too short to fingerprint.
* Settings > Artwork, below the representative covers
  (:class:`RepresentativeCoverKeywordSettingsGroup`): keyword overrides and same-name acts.
* Settings > Integrations, below the Plex check (:class:`PlexRegroupSettingsGroup`): Plex
  regrouping after tag writes, the album splits left after the stale-frames rewrite and the
  post-scan sweep.

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_info.py``, ``ui/setting_details/v0796b.py``).
"""

from __future__ import annotations

from typing import Any, Final, cast

from PySide6.QtWidgets import QFormLayout, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.addon_setup import open_addon_setup
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.v0795_settings import _ComboRows

CONTENT_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "content_class_detection",
        "Non-music content",
        "contentClassDetectionComboBox",
        "How non-music content (clips, sound bites, test signals, personal recordings) is "
        "recognised",
        (
            ("Names and the audio · Recommended", "names_and_signal"),
            ("Names and tags only", "names_only"),
            ("Off", "off"),
        ),
        terms=("non-music", "comedy", "sound bites", "test tones", "content class"),
    ),
    _Row(
        "content_grouping_shape",
        "Non-music grouping shape",
        "contentGroupingShapeComboBox",
        "Whether a source with enough clips gets its own album or shares its class's album",
        (
            ("By the source's clip count · Recommended", "by_source_size"),
            ("Shared class albums only", "shared_albums"),
            ("An own album for every source", "own_album_per_source"),
        ),
        terms=("clips album", "Comedy album", "Sound Bites", "TV Themes"),
    ),
    _Row(
        "content_grouping_date",
        "Non-music grouping date",
        "contentGroupingDateComboBox",
        "Which date a grouping album carries",
        (
            ("The source's first year · Recommended", "source_first_year"),
            ("No date on any grouping", "no_date"),
            ("Each file keeps its own date", "keep_file_dates"),
        ),
        terms=("grouping date", "convention album date", "premiere year"),
    ),
    _Row(
        "content_comedy_genre",
        "Comedy genre",
        "contentComedyGenreComboBox",
        "The genre of comedy clips, sound bites and radio bits",
        (
            ("Comedy · Recommended", "comedy"),
            ("Comedy Performance", "comedy_performance"),
        ),
        terms=("comedy genre", "Comedy Performance"),
    ),
    _Row(
        "content_unidentified_artist",
        "Unidentified sound bites",
        "contentUnidentifiedArtistComboBox",
        "The artist of a clip whose source cannot be identified",
        (
            ("[unknown] · Recommended", "unknown"),
            ("Various Artists", "various_artists"),
            ("Wait for Review", "hold"),
        ),
        terms=("unknown artist", "[unknown]", "sound bite"),
    ),
    _Row(
        "content_no_artist_credit",
        "[no artist] sound-effects releases",
        "contentNoArtistCreditComboBox",
        "The artist of a sound-effects release MusicBrainz credits to [no artist]",
        (
            ("The series or label · Recommended", "label_or_series"),
            ("[no artist]", "no_artist"),
        ),
        terms=("[no artist]", "sound effects", "label as artist"),
    ),
    _Row(
        "content_personal_recordings",
        "Personal recordings",
        "contentPersonalRecordingsComboBox",
        "Whether personal recordings go to a private grouping and stay out of research",
        (
            ("Private grouping · Recommended", "private_grouping"),
            ("Keep out of research, wait for Review", "hold"),
            ("Not detected", "off"),
        ),
        terms=("personal recording", "home recording", "privacy", "answering machine"),
    ),
    _Row(
        "content_clip_credit",
        "Film and TV clip credit",
        "contentClipCreditComboBox",
        "Whether a film or TV clip is credited to the show or film or to the performer",
        (
            ("The show or film · Recommended", "show_or_film"),
            ("The performer the file names", "performer"),
        ),
        terms=("clip credit", "show", "film", "actor"),
    ),
    _Row(
        "reviewer_values_clear",
        "Clearing fields in values rows",
        "reviewerValuesClearComboBox",
        "Whether a values row may clear the date, genre, track or disc it names",
        (
            ("Allow clearing · Recommended", "allow"),
            ("Refuse clearing", "refuse"),
        ),
        terms=("clear field", "clear date", "remove date", "stale date", "values row"),
    ),
    _Row(
        "content_speech_recognition",
        "Speech recognition of untitled clips",
        "contentSpeechRecognitionComboBox",
        "Whether untitled speech clips are transcribed by an installed local model",
        (
            ("Off · Recommended", "off"),
            ("Local faster-whisper", "local_whisper"),
        ),
        terms=("speech recognition", "transcribe", "whisper", "ASR"),
    ),
)
FINGERPRINT_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "fingerprint_short_clip_containment",
        "Clips under 30 s",
        "fingerprintShortClipContainmentComboBox",
        "Whether a short clip matches a longer copy that contains it",
        (
            ("Containment · Recommended", "contain"),
            ("Off", "off"),
        ),
        terms=("short clip", "containment", "trimmed copy", "fingerprint overlap"),
    ),
    _Row(
        "fingerprint_too_short",
        "Clips under 3 s",
        "fingerprintTooShortComboBox",
        "Whether a clip too short to fingerprint counts as a failed fingerprint",
        (
            ("Too short to fingerprint · Recommended", "too_short"),
            ("A failed fingerprint", "failed"),
        ),
        terms=("too short", "empty fingerprint", "chirp", "fingerprint failed"),
    ),
)
COVER_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "representative_cover_same_name_acts",
        "Representative covers: same-name acts",
        "representativeCoverSameNameActsComboBox",
        "Whether same-name acts are weighed before a representative cover is offered",
        (
            ("Disambiguate same-name acts · Recommended", "disambiguate"),
            ("The first match", "first_match"),
        ),
        terms=("same name", "disambiguation", "Deezer artist", "representative cover"),
    ),
)
PLEX_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "plex_regroup_after_write",
        "Plex regroup after writes",
        "plexRegroupAfterWriteComboBox",
        "Whether tracks Plex keeps in the wrong album container after a write are regrouped",
        (
            ("Regroup · Recommended", "regroup"),
            ("Report only", "report"),
            ("Off", "off"),
        ),
        terms=("regroup", "one-track album", "Plex album container", "misfiled", "album split"),
    ),
    _Row(
        "plex_regroup_missing_album",
        "Plex regroup: absent album",
        "plexRegroupMissingAlbumComboBox",
        "What the regroup does when Plex has no container with the tags' album",
        (
            ("Targeted scan and refresh · Recommended", "targeted_scan"),
            ("Report only", "report"),
        ),
        terms=("targeted scan", "folder round trip", "refresh"),
    ),
    _Row(
        "stale_frames_rewrite_consolidate",
        "Stale-frames rewrite: remaining splits",
        "staleFramesRewriteConsolidateComboBox",
        "Whether the album splits left after the stale-frames rewrite are consolidated",
        (
            ("Consolidate after the check · Recommended", "after_verify"),
            ("List them for a confirmation", "confirm"),
        ),
        terms=("stale frames", "consolidate", "album split"),
    ),
    _Row(
        "plex_regroup_scope",
        "Plex regroup scope",
        "plexRegroupScopeComboBox",
        "Which containers the regroup may merge",
        (
            ("Same folder only · Recommended", "same_folder"),
            ("Wherever the tags agree", "tags_agree"),
        ),
        terms=("same folder", "regroup scope", "cross-folder"),
    ),
    _Row(
        "plex_regroup_ignored_tags",
        "Plex regroup: tags Plex ignored",
        "plexRegroupIgnoredTagsComboBox",
        "What the regroup does with a track whose tags Plex did not take",
        (
            ("Move each track to its tags' album · Recommended", "move_tracks"),
            ("Report only", "report"),
        ),
        terms=("ignored tags", "split container", "Ice MC", "move track"),
    ),
    _Row(
        "plex_post_scan_sweep",
        "Plex post-scan sweep",
        "plexPostScanSweepComboBox",
        "Whether tracks a Plex scan files under the wrong album are found and repaired",
        (
            ("Check and repair automatically · Recommended", "automatic"),
            ("Report only", "report"),
            ("Off", "off"),
        ),
        terms=("post-scan sweep", "Plex scan", "misfiled", "watermark"),
    ),
)
MIN_CLIPS_ROW: Final = "Clips for a source's own album"
SPEECH_MODEL_ROW: Final = "Speech recognition model"
KEYWORDS_ROW: Final = "Representative covers: keywords"
ROW_LABELS: Final[dict[str, str]] = {
    **{row.field: row.label for row in (*CONTENT_ROWS, *FINGERPRINT_ROWS, *COVER_ROWS, *PLEX_ROWS)},
    "content_grouping_min_clips": MIN_CLIPS_ROW,
    "content_speech_model": SPEECH_MODEL_ROW,
    "representative_cover_keyword_overrides": KEYWORDS_ROW,
}


_CONTENT_SEARCH_PREFIX = ("non-music content", "curation rule")


class _ContentDetailEditors(ScalarSettingsEditors):
    rows = (
        ScalarSettingRow(
            "content_grouping_min_clips",
            MIN_CLIPS_ROW,
            "contentGroupingMinClipsSpinBox",
            "Distinct clips from which a source gets its own album",
            "number",
            minimum=2,
            maximum=50,
            suffix=" clips",
            terms=("clips", "own album"),
        ),
        ScalarSettingRow(
            "content_speech_model",
            SPEECH_MODEL_ROW,
            "contentSpeechModelEdit",
            "The cached faster-whisper model name or a local model folder",
            "text",
            terms=("speech model", "whisper model", "large-v3"),
        ),
    )


class NonMusicContentSettingsGroup(_ComboRows):
    """Non-music identification, speech recognition and clearing reviewer values."""

    rows = CONTENT_ROWS
    editor_rows: tuple[_Row | ScalarSettingRow, ...] = (*CONTENT_ROWS, *_ContentDetailEditors.rows)
    search_prefix = _CONTENT_SEARCH_PREFIX

    def __init__(
        self,
        settings: UserSettings,
        fields: tuple[str, ...] | None = None,
        *,
        speech_addon_available: bool,
    ) -> None:
        self._speech_addon_available = speech_addon_available
        self._details = _ContentDetailEditors(settings, fields)
        super().__init__(settings, fields)

    @property
    def min_clips(self) -> QSpinBox:
        return cast(QSpinBox, self._details.controls["content_grouping_min_clips"])

    @property
    def speech_model(self) -> QLineEdit:
        return cast(QLineEdit, self._details.controls["content_speech_model"])

    def add_rows(self, form: QFormLayout) -> None:
        super().add_rows(form)
        self._details.add_rows(form)
        if "content_speech_model" in self._details.controls and not self._speech_addon_available:
            action = QPushButton("Add or remove add-ons\u2026")
            action.setAccessibleName("Add or remove add-ons")
            action.setMinimumHeight(24)
            action.clicked.connect(open_addon_setup)
            form.addRow("Speech recognition needs the speech add-on.", action)

    def set_values(self, settings: UserSettings) -> None:
        super().set_values(settings)
        self._details.set_values(settings)

    def values(self) -> dict[str, Any]:
        values = {**super().values(), **self._details.values()}
        if "content_speech_model" in values:
            values["content_speech_model"] = values["content_speech_model"] or "large-v3"
        return values

    def field_widgets(self) -> dict[str, QWidget]:
        return {**self.controls, **self._details.field_widgets()}


class ShortClipFingerprintSettingsGroup(_ComboRows):
    """Settings > Fingerprinting: clips under 30 s and under 3 s."""

    rows = FINGERPRINT_ROWS
    search_prefix = ("fingerprint",)


class RepresentativeCoverKeywordSettingsGroup(_ComboRows):
    """Settings > Artwork: representative-cover keywords and same-name acts."""

    rows = COVER_ROWS
    search_prefix = ("representative cover",)

    def __init__(self, settings: UserSettings) -> None:
        self.keywords = QPlainTextEdit()
        self.keywords.setObjectName("representativeCoverKeywordOverridesEdit")
        self.keywords.setAccessibleName(
            "Keyword-image searches per source, one 'source = keywords' pair per line"
        )
        self.keywords.setMaximumHeight(72)
        set_search_terms(self.keywords, "keywords", "keyword image", "Budweiser", "cover search")
        super().__init__(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(KEYWORDS_ROW, self.keywords)
        super().add_rows(form)

    def set_values(self, settings: UserSettings) -> None:
        super().set_values(settings)
        self.keywords.setPlainText(
            "\n".join(
                part.strip()
                for part in settings.representative_cover_keyword_overrides.split(";")
                if part.strip()
            )
        )

    def values(self) -> dict[str, Any]:
        return {
            **super().values(),
            "representative_cover_keyword_overrides": "; ".join(
                line.strip() for line in self.keywords.toPlainText().splitlines() if line.strip()
            ),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {**self.controls, "representative_cover_keyword_overrides": self.keywords}


class PlexRegroupSettingsGroup(_ComboRows):
    """Settings > Integrations: Plex regrouping after tag writes."""

    rows = PLEX_ROWS
    search_prefix = ("plex regroup",)


__all__ = [
    "CONTENT_ROWS",
    "COVER_ROWS",
    "FINGERPRINT_ROWS",
    "PLEX_ROWS",
    "ROW_LABELS",
    "NonMusicContentSettingsGroup",
    "PlexRegroupSettingsGroup",
    "RepresentativeCoverKeywordSettingsGroup",
    "ShortClipFingerprintSettingsGroup",
]
