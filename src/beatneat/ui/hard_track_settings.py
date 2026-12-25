"""Settings rows for hard-track evidence (0.8.37 part AC).

Settings > Identification and research > Research (advanced): which proposals count as hard tracks
(``research_hard_track_threshold``, ``research_confidence_routing``) and the evidence sources,
every one off by default (``research_catalog_identity_evidence``,
``research_catalog_first_edition_date``, ``research_album_sequence_evidence``,
``research_live_music_archive``, ``research_backup_tags``,
``research_fingerprint_release_evidence``, ``research_lyrics_evidence``). 0.8.37 part AC2 adds
``research_fingerprint_leads``, ``research_tag_match_rerun`` and
``research_repeat_failure_backoff``.

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/hard_tracks.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import QComboBox, QFormLayout, QLineEdit, QSpinBox, QWidget

from beatneat.config import CONFIDENCE_REFIT_MINIMUM_FLOOR, UserSettings
from beatneat.ui import review_messages as words
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.recognition_settings import (
    INVOICE_FIELD,
    SPENDING_LIMIT_FIELD,
    AudDKeyControls,
    dollar_editor,
    microdollars,
)
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "commercial_recognition",
        "AudD prepaid recognition",
        "commercialRecognitionComboBox",
        "Offer individual audition and approval before any paid AudD request",
        (("Off", "off"), ("Offer in the Library menu", "on")),
        terms=("AudD", "prepaid", "audio excerpt", "recognition", "paid"),
    ),
    _Row(
        "research_hard_track_threshold",
        "Hard tracks",
        "researchHardTrackThresholdComboBox",
        "Which research proposals gather evidence from the hard-track sources",
        (
            ("Below 80 %", "below_80"),
            ("Below 85 % · Recommended", "below_85"),
            ("Below 90 %", "below_90"),
            ("Below 95 %", "below_95"),
        ),
        terms=("hard tracks", "low confidence", "threshold", "evidence", "accuracy"),
    ),
    _Row(
        "research_confidence_routing",
        "Confidence shown and acted on",
        "researchConfidenceRoutingComboBox",
        "Whether Review, Full Auto and the hard-track threshold use the score or the evidence "
        "confidence",
        (
            ("The score", "score"),
            ("Evidence confidence", "calibrated"),
        ),
        terms=("calibrated", "calibration", "confidence", "routing", "evidence", "precision"),
    ),
    _Row(
        "research_catalog_identity_evidence",
        "Store songs as evidence",
        "researchCatalogIdentityEvidenceComboBox",
        "Whether Apple's song search is identification evidence",
        (
            ("Off · Recommended", "off"),
            ("Apple", "apple"),
        ),
        terms=("Apple", "iTunes", "store", "catalogue", "length", "version"),
    ),
    _Row(
        "research_catalog_first_edition_date",
        "First-edition year from stores",
        "researchCatalogFirstEditionDateComboBox",
        "Whether a store's first-edition year of the album is offered as its date in Review",
        (
            ("Off · Recommended", "off"),
            ("Offer it in Review", "review"),
        ),
        terms=("first edition", "year", "date", "Apple", "Discogs master"),
    ),
    _Row(
        "research_album_sequence_evidence",
        "Album track lengths",
        "researchAlbumSequenceEvidenceComboBox",
        "Whether the folder's track lengths are matched against release tracklists",
        (
            ("Off · Recommended", "off"),
            ("On", "on"),
        ),
        terms=("track lengths", "TOC", "album rip", "tracklist", "sequence"),
    ),
    _Row(
        "research_exact_edition",
        "Exact source edition",
        "researchExactEditionComboBox",
        "Whether Deep Research checks edition tags and adjacent CUE sheets or rip logs",
        (
            ("Off · Recommended", "off"),
            ("On", "on"),
        ),
        terms=(
            "exact edition",
            "barcode",
            "catalogue number",
            "Discogs",
            "disc ID",
            "CUE",
            "rip log",
        ),
    ),
    _Row(
        "research_live_music_archive",
        "Live Music Archive",
        "researchLiveMusicArchiveComboBox",
        "Whether live shows are looked up in the Internet Archive's Live Music Archive",
        (
            ("Off · Recommended", "off"),
            ("On", "on"),
        ),
        terms=("live", "bootleg", "taper", "Internet Archive", "etree", "show"),
    ),
    _Row(
        "research_backup_tags",
        "Backup copy tags",
        "researchBackupTagsComboBox",
        "Whether the tags of the file's copy in a backup of the library are evidence",
        (
            ("Off · Recommended", "off"),
            ("On", "on"),
        ),
        terms=("backup", "mirror", "original tags"),
    ),
    _Row(
        "research_fingerprint_release_evidence",
        "Fingerprint releases",
        "researchFingerprintReleaseEvidenceComboBox",
        "Whether the albums of every recording the fingerprint matched are evidence",
        (
            ("Off · Recommended", "off"),
            ("On", "on"),
        ),
        terms=("fingerprint", "AcoustID", "releases", "original album"),
    ),
    _Row(
        "research_lyrics_evidence",
        "Sung words as evidence",
        "researchLyricsEvidenceComboBox",
        "Whether the words sung in the file are compared with candidates' lyrics",
        (
            ("Off · Recommended", "off"),
            ("LRCLIB", "lrclib"),
        ),
        terms=("lyrics", "LRCLIB", "transcription", "speech", "words"),
    ),
    _Row(
        "lyrics_lookup",
        "Lyrics lookup",
        "lyricsLookupComboBox",
        "Look up lyrics in LRCLIB and offer them for review before filling an empty lyrics tag",
        (("Off", "off"), ("Fill empty lyrics in Review", "fill_empty")),
        terms=("lyrics", "LRCLIB", "tags", "embedded"),
    ),
    # 0.8.58: the monthly accuracy report and when it suggests a refit.
    _Row(
        "accuracy_report_schedule",
        "Accuracy report",
        "accuracyReportScheduleComboBox",
        "Whether the background server measures the confident proposals every month",
        (
            ("Monthly · Recommended", "monthly"),
            ("Off", "off"),
        ),
        terms=("accuracy", "report", "monthly", "calibration", "confidence", "schedule"),
    ),
    _Row(
        "accuracy_report_refit_rule",
        "Refit suggestion",
        "accuracyReportRefitRuleComboBox",
        "When the accuracy report suggests refitting the confidence model",
        (
            ("When the whole interval is below the target · Recommended", "interval_below"),
            ("When the measured share is below the target", "estimate_below"),
            ("Never", "never"),
        ),
        terms=("refit", "accuracy", "model", "confidence", "target", "error bars"),
    ),
    # 0.8.37 part AC2.
    _Row(
        "research_fingerprint_leads",
        "Fingerprint matches opened",
        "researchFingerprintLeadsComboBox",
        "Which recordings named by the file's fingerprint research opens for the album rules",
        (
            ("Every match · Recommended", "all"),
            ("The first three", "first_three"),
        ),
        terms=("fingerprint", "AcoustID", "leads", "album", "releases", "matches"),
    ),
    _Row(
        "research_tag_match_rerun",
        "Matches that confirm the tags",
        "researchTagMatchRerunComboBox",
        "Whether fingerprint matches that confirm the tags are researched when album rules change",
        (
            ("Again when the album rules change · Recommended", "on_rules_change"),
            ("Never", "never"),
        ),
        terms=("AcoustID", "tags", "album rules", "rules version", "research again"),
    ),
    # 0.8.61: how old a match must be before Check matched tracks against MusicBrainz.
    _Row(
        "musicbrainz_recheck_age",
        "Check matched tracks after",
        "musicbrainzRecheckAgeComboBox",
        "How old a track's MusicBrainz match must be before Check matched tracks against "
        "MusicBrainz compares it again",
        (
            ("Every match", "every_match"),
            ("30 days", "30_days"),
            ("90 days · Recommended", "90_days"),
            ("180 days", "180_days"),
            ("A year", "365_days"),
        ),
        terms=("MusicBrainz", "recheck", "re-check", "matched tracks", "corrections", "age"),
    ),
    _Row(
        "research_repeat_failure_backoff",
        "Research that keeps failing",
        "researchRepeatFailureBackoffComboBox",
        "Whether a track whose research fails the same way waits for a change",
        (
            ("Waits for a change · Recommended", "until_change"),
            ("Tried on every pass", "every_pass"),
        ),
        terms=("failed", "error", "back off", "retry", "every pass"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}
TIME_PATTERN: Final = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"


class HardTrackSettingsGroup:
    """Build, load and read the hard-track evidence rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.controls: dict[str, QComboBox] = {}
        self.threshold = QSpinBox()
        self.threshold.setRange(80, 99)
        self.threshold.setSuffix(" %")
        self.threshold.setObjectName("researchConfidenceThresholdSpinBox")
        self.threshold.setAccessibleName("Confidence threshold percent")
        self.report_day = QSpinBox()
        self.report_day.setRange(1, 28)
        self.report_day.setObjectName("accuracyReportDaySpinBox")
        self.report_day.setAccessibleName("Accuracy report day of the month")
        set_search_terms(self.report_day, "accuracy", "report", "monthly", "day", "schedule")
        self.report_time = QLineEdit()
        self.report_time.setMaxLength(5)
        self.report_time.setPlaceholderText("04:00")
        self.report_time.setValidator(
            QRegularExpressionValidator(QRegularExpression(TIME_PATTERN), self.report_time)
        )
        self.report_time.setObjectName("accuracyReportTimeEdit")
        self.report_time.setAccessibleName("Accuracy report time, 24-hour HH:MM")
        set_search_terms(self.report_time, "accuracy", "report", "monthly", "time", "schedule")
        self._saved_time = "04:00"
        self.report_window = QSpinBox()
        self.report_window.setRange(7, 365)
        self.report_window.setSuffix(" days")
        self.report_window.setObjectName("accuracyReportWindowSpinBox")
        self.report_window.setAccessibleName("Accuracy report window in days")
        set_search_terms(self.report_window, "accuracy", "report", "window", "days", "decisions")
        self.report_minimum = QSpinBox()
        self.report_minimum.setRange(1, 10000)
        self.report_minimum.setObjectName("accuracyReportMinimumDecisionsSpinBox")
        self.report_minimum.setAccessibleName("Accuracy report minimum decisions")
        set_search_terms(self.report_minimum, "accuracy", "report", "decision", "minimum", "sample")
        self.refit_minimum = QSpinBox()
        self.refit_minimum.setRange(CONFIDENCE_REFIT_MINIMUM_FLOOR, 100000)
        self.refit_minimum.setObjectName("confidenceRefitMinimumExamplesSpinBox")
        self.refit_minimum.setAccessibleName("Confidence refit minimum examples")
        set_search_terms(self.refit_minimum, "fit", "refit", "confidence", "minimum", "examples")
        self.local_lyrics = WrappingCheckBox(words.LOCAL_LYRICS_SETTING())
        self.local_lyrics.setObjectName("localLyricsEnabledCheckBox")
        self.local_lyrics.setAccessibleName(words.LOCAL_LYRICS_SETTING())
        set_search_terms(self.local_lyrics, "lyrics", "LRC", "TXT", "offline", "import", "export")
        self.lyrics_sidecar = WrappingCheckBox("Save reviewed synced lyrics beside the track")
        self.lyrics_sidecar.setObjectName("lyricsWriteLrcCheckBox")
        set_search_terms(self.lyrics_sidecar, "lyrics", "LRC", "synced", "sidecar")
        for row in ROWS:
            combo = QComboBox()
            for label, value in row.choices:
                combo.addItem(label, value)
            combo.setObjectName(row.object_name)
            combo.setAccessibleName(row.accessible)
            set_search_terms(combo, *row.terms)
            self.controls[row.field] = combo
        self.recognition = AudDKeyControls(self.controls["commercial_recognition"])
        self.recognition_invoice = dollar_editor(
            "commercialRecognitionInvoicePrice",
            "AudD invoice price per lookup",
            decimal_places=6,
            empty="Published quote",
        )
        self.recognition_limit = dollar_editor(
            "commercialRecognitionSpendingLimit",
            "Spending limit for paid recognition",
            decimal_places=6,
            empty="US$0.00",
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in ROWS:
            if row.field == "commercial_recognition":
                form.addRow(row.label, self.recognition)
                form.addRow("AudD invoice price per lookup", self.recognition_invoice)
                form.addRow("Spending limit for paid recognition", self.recognition_limit)
                continue
            form.addRow(row.label, self.controls[row.field])
            if row.field == "research_confidence_routing":
                form.addRow("Confidence threshold", self.threshold)
            if row.field == "accuracy_report_schedule":
                form.addRow("Accuracy report day", self.report_day)
                form.addRow("Accuracy report time", self.report_time)
                form.addRow("Accuracy report window", self.report_window)
                form.addRow("Accuracy report minimum decisions", self.report_minimum)
                form.addRow("Confidence refit minimum examples", self.refit_minimum)
            if row.field == "lyrics_lookup":
                form.addRow("Synced lyrics file", self.lyrics_sidecar)
                form.addRow(words.LOCAL_LYRICS_TITLE(), self.local_lyrics)

    def set_values(self, settings: UserSettings) -> None:
        for field, control in self.controls.items():
            control.setCurrentIndex(max(control.findData(getattr(settings, field)), 0))
        self.recognition_invoice.setValue(
            (settings.commercial_recognition_invoice_microunits or 0) / 1_000_000
        )
        self.recognition_limit.setValue(
            settings.commercial_recognition_spending_limit_microunits / 1_000_000
        )
        self.threshold.setValue(settings.research_confidence_threshold_percent)
        self.report_day.setValue(settings.accuracy_report_day)
        self._saved_time = settings.accuracy_report_time
        self.report_time.setText(settings.accuracy_report_time)
        self.report_window.setValue(settings.accuracy_report_window_days)
        self.report_minimum.setValue(settings.accuracy_report_min_decisions)
        self.refit_minimum.setValue(settings.confidence_refit_min_examples)
        self.lyrics_sidecar.setChecked(settings.lyrics_write_lrc)
        self.local_lyrics.setChecked(settings.local_lyrics_enabled)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            **{field: str(control.currentData()) for field, control in self.controls.items()},
            INVOICE_FIELD: microdollars(self.recognition_invoice) or None,
            SPENDING_LIMIT_FIELD: microdollars(self.recognition_limit),
            "research_confidence_threshold_percent": self.threshold.value(),
            "accuracy_report_day": self.report_day.value(),
            # An unfinished time keeps the saved one.
            "accuracy_report_time": (
                self.report_time.text().strip()
                if self.report_time.hasAcceptableInput()
                else self._saved_time
            ),
            "accuracy_report_window_days": self.report_window.value(),
            "accuracy_report_min_decisions": self.report_minimum.value(),
            "confidence_refit_min_examples": self.refit_minimum.value(),
            "lyrics_write_lrc": self.lyrics_sidecar.isChecked(),
            "local_lyrics_enabled": self.local_lyrics.isChecked(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            **self.controls,
            INVOICE_FIELD: self.recognition_invoice,
            SPENDING_LIMIT_FIELD: self.recognition_limit,
            "research_confidence_threshold_percent": self.threshold,
            "accuracy_report_day": self.report_day,
            "accuracy_report_time": self.report_time,
            "accuracy_report_window_days": self.report_window,
            "accuracy_report_min_decisions": self.report_minimum,
            "confidence_refit_min_examples": self.refit_minimum,
            "lyrics_write_lrc": self.lyrics_sidecar,
            "local_lyrics_enabled": self.local_lyrics,
        }


__all__ = ["ROWS", "ROW_LABELS", "HardTrackSettingsGroup"]
