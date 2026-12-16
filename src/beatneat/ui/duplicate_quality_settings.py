"""Settings > Library: the detailed duplicate-quality model and the audio-quality analysis.

Rows "Duplicate quality: ..." (``duplicate_copies_quality_*``, ``duplicate_copies_transcode_
sensitivity``): the model (detailed or basic), the factors in order, the bit rate tie band, the VBR
preference and credit, the codec equivalence, the transcode sensitivity and the clipping, quiet
rip and dynamic range thresholds. Rows "Audio analysis: ..." (``duplicate_copies_analysis_*``):
decoding on or off, the seconds analysed, the files at once, what previews read, the decodes per
preview and the folders the run leaves out. "Duplicate quality: remasters"
(``duplicate_copies_quality_remaster``) lets a remaster win a measured tie. 0.8.36 part DQ: rows
"Duplicate quality: repairable findings" (``duplicate_copies_repairable_defects``), "... repair
bit-rate gap" (``duplicate_copies_repair_bitrate_steps``), "... repair over transcodes"
(``duplicate_copies_repair_over_transcode``) and "... repair kept copies"
(``duplicate_copies_repair_kept_copies``): a repairable finding never keeps a clearly worse copy.

Each row's info button and search text come from its settings-reference row and its informational
(``ui/setting_details/duplicate_quality.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QFormLayout, QLineEdit, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.domain.audio_quality import (
    DEFAULT_CODEC_EQUIVALENCE,
    validate_codec_equivalence,
    validate_factors,
)
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

MODEL_ROW: Final = "Duplicate quality: model"
FACTORS_ROW: Final = "Duplicate quality: factors"
BAND_ROW: Final = "Duplicate quality: bit rate tie band"
VBR_ROW: Final = "Duplicate quality: VBR preference"
CREDIT_ROW: Final = "Duplicate quality: VBR credit"
CODECS_ROW: Final = "Duplicate quality: codec equivalence"
TRANSCODE_ROW: Final = "Duplicate quality: transcode sensitivity"
CLIPPING_ROW: Final = "Duplicate quality: clipping"
QUIET_ROW: Final = "Duplicate quality: quiet rip margin"
DR_ROW: Final = "Duplicate quality: dynamic range margin"
# 0.7.96: remasters win a measured tie.
REMASTER_ROW: Final = "Duplicate quality: remasters"
# 0.8.36 part DQ: repairable findings never keep a clearly worse copy.
REPAIRABLE_ROW: Final = "Duplicate quality: repairable findings"
REPAIR_STEPS_ROW: Final = "Duplicate quality: repair bit-rate gap"
REPAIR_TRANSCODE_ROW: Final = "Duplicate quality: repair over transcodes"
REPAIR_KEPT_ROW: Final = "Duplicate quality: repair kept copies"
DECODE_ROW: Final = "Audio analysis: decode"
SECONDS_ROW: Final = "Audio analysis: seconds analysed"
WORKERS_ROW: Final = "Audio analysis: files at once"
PREVIEW_ROW: Final = "Audio analysis: in previews"
PREVIEW_MAX_ROW: Final = "Audio analysis: decodes per preview"
SKIP_ROW: Final = "Audio analysis: skip folders"
SEPARATOR: Final = ";"

_MODELS = (
    ("Detailed: the quality profiles · Recommended", "detailed"),
    ("Basic: lossless, bit rate, integrity", "basic"),
)
_VBR = (
    ("Comparable bit rates · Recommended", "comparable"),
    ("Only a bit rate tie", "tie_only"),
    ("No preference", "off"),
)
# 0.7.96: the remaster evidence.
_REMASTER = (
    ("A remaster wins a measured tie · Recommended", "after_measured"),
    ("No evidence", "off"),
)
# 0.8.36 part DQ.
_REPAIRABLE = (
    ("Repair the better copy · Recommended", "repair_better_copy"),
    ("Prefer a copy that needs no repair", "prefer_no_repair"),
)
_REPAIR_KEPT = (
    ("Repair it with the removal · Recommended", "repair"),
    ("Leave it for the next write", "leave"),
)
_TRANSCODE = (
    ("Balanced (2 kHz) · Recommended", "balanced"),
    ("Conservative (3 kHz)", "conservative"),
    ("Aggressive (1 kHz)", "aggressive"),
    ("Off", "off"),
)
_PREVIEW = (
    ("Read headers · Recommended", "headers"),
    ("Cached profiles only", "off"),
    ("Decode a few", "decode"),
)


def _combo(name: str, accessible: str, choices: tuple[tuple[str, str], ...]) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(name)
    combo.setAccessibleName(accessible)
    for label, value in choices:
        combo.addItem(label, value)
    return combo


def factors_text(values: list[str]) -> str:
    return ", ".join(values)


def factors_values(text: str) -> list[str]:
    """The factors of a comma-separated line (validated by the settings model on save)."""

    return [part.strip().casefold() for part in text.replace(";", ",").split(",") if part.strip()]


def codecs_text(values: dict[str, int]) -> str:
    return f"{SEPARATOR} ".join(f"{codec}={percent}" for codec, percent in values.items())


def codecs_values(text: str) -> dict[str, int]:
    """``aac=130; vorbis=130`` as a mapping; an entry without a number keeps the default."""

    found: dict[str, int] = {}
    for part in text.replace(",", SEPARATOR).split(SEPARATOR):
        name, _equals, number = part.partition("=")
        name = name.strip().casefold()
        if not name:
            continue
        try:
            found[name] = int(number.strip())
        except ValueError:
            found[name] = DEFAULT_CODEC_EQUIVALENCE.get(name, 100)
    return found


def skip_text(values: list[str]) -> str:
    return f"{SEPARATOR} ".join(values)


def skip_values(text: str) -> list[str]:
    found: list[str] = []
    for part in text.split(SEPARATOR):
        value = part.strip()
        if value and value.casefold() not in {item.casefold() for item in found}:
            found.append(value)
    return found


class DuplicateQualitySettingsGroup:
    """Build, load and read the duplicate-quality and audio-analysis rows of the Library form."""

    def __init__(self, settings: UserSettings) -> None:
        self.model = _combo(
            "duplicateQualityModelComboBox",
            "How duplicate copies are ranked within each format class",
            _MODELS,
        )
        self.model.setToolTip(
            "Detailed (default): the copies' audio-quality profiles decide, factor by factor "
            "with tie bands (errors, completeness, transcode signs, resolution, bit rate, VBR and "
            "encoder, level, fingerprint), then the location. Basic: lossless first, then the bit "
            "rate and integrity in the order Duplicate copies: audio quality sets."
        )
        set_search_terms(self.model, "duplicate quality", "best copy", "transcode", "VBR")
        self.origin_audit = WrappingCheckBox("Use Audio origin audit measurements")
        self.origin_audit.setObjectName("duplicateQualityOriginAuditCheckBox")
        self.origin_audit.setAccessibleName("Use Audio origin audit measurements to rank copies")
        set_search_terms(
            self.origin_audit, "audio origin", "lossy", "upsampled", "duplicate quality"
        )
        self.factors = QLineEdit()
        self.factors.setObjectName("duplicateQualityFactorsEdit")
        self.factors.setAccessibleName("The detailed model's factors in order, comma-separated")
        self.factors.setToolTip(
            "integrity, completeness, authenticity, resolution, bitrate, encoding, level, "
            "fingerprint (the default order); any subset, each once."
        )
        set_search_terms(self.factors, "duplicate quality factors", "order")
        self.band = QSpinBox()
        self.band.setObjectName("duplicateQualityBitrateBandSpinBox")
        self.band.setAccessibleName("Effective bit rates within this share of the best tie")
        self.band.setRange(0, 50)
        self.band.setSuffix(" %")
        set_search_terms(self.band, "bit rate tie", "duplicate quality")
        self.vbr = _combo(
            "duplicateQualityVbrPreferenceComboBox", "How strongly VBR is preferred over CBR", _VBR
        )
        set_search_terms(self.vbr, "VBR", "CBR", "duplicate quality")
        self.credit = QSpinBox()
        self.credit.setObjectName("duplicateQualityVbrCreditSpinBox")
        self.credit.setAccessibleName("How much more a VBR copy's average bit rate counts")
        self.credit.setRange(0, 100)
        self.credit.setSuffix(" %")
        set_search_terms(self.credit, "VBR credit", "duplicate quality")
        self.codecs = QLineEdit()
        self.codecs.setObjectName("duplicateQualityCodecEquivalenceEdit")
        self.codecs.setAccessibleName(
            "Each lossy codec's bit rate as a percentage of an MP3's, codec=percent separated by "
            "semicolons"
        )
        self.codecs.setToolTip("mp3=100; mp2=70; aac=130; vorbis=130; opus=160; wma=100")
        set_search_terms(self.codecs, "AAC", "Opus", "Vorbis", "codec", "duplicate quality")
        self.transcode = _combo(
            "duplicateTranscodeSensitivityComboBox",
            "How far below the expected cutoff a lowpass counts as a transcode",
            _TRANSCODE,
        )
        set_search_terms(self.transcode, "transcode", "fake FLAC", "upconverted", "cutoff")
        self.clipping = QDoubleSpinBox()
        self.clipping.setObjectName("duplicateQualityClippingSpinBox")
        self.clipping.setAccessibleName("Clipped runs a minute from which a copy counts as clipped")
        self.clipping.setRange(0.5, 10_000.0)
        self.clipping.setDecimals(1)
        self.clipping.setSuffix(" a minute")
        set_search_terms(self.clipping, "clipping", "brick-walled", "duplicate quality")
        self.quiet = QDoubleSpinBox()
        self.quiet.setObjectName("duplicateQualityQuietMarginSpinBox")
        self.quiet.setAccessibleName("A copy this far below its group's loudness is a quiet rip")
        self.quiet.setRange(1.0, 40.0)
        self.quiet.setDecimals(1)
        self.quiet.setSuffix(" LU")
        set_search_terms(self.quiet, "loudness", "quiet rip", "duplicate quality")
        self.dynamic = QDoubleSpinBox()
        self.dynamic.setObjectName("duplicateQualityDrMarginSpinBox")
        self.dynamic.setAccessibleName("Dynamic ranges within this many dB tie")
        self.dynamic.setRange(0.5, 20.0)
        self.dynamic.setDecimals(1)
        self.dynamic.setSuffix(" dB")
        set_search_terms(self.dynamic, "dynamic range", "DR", "duplicate quality")
        # 0.7.96: remasters typically have better audio.
        self.remaster = QComboBox()
        self.remaster.setObjectName("duplicateQualityRemasterComboBox")
        self.remaster.setAccessibleName("Whether a remaster wins a measured quality tie")
        for label, value in _REMASTER:
            self.remaster.addItem(label, value)
        set_search_terms(self.remaster, "remaster", "remastered", "duplicate quality")
        # 0.8.36 part DQ: a repairable finding never keeps a clearly worse copy.
        self.repairable = _combo(
            "duplicateQualityRepairableComboBox",
            "How a repairable finding ranks against a clearly better copy",
            _REPAIRABLE,
        )
        self.repairable.setToolTip(
            "Recommended: a copy whose only finding BeatNeat repairs losslessly (a cut-short "
            "last frame, a wrong length header) counts as repaired when it is clearly better than "
            "every copy without one, so the better copy is kept and repaired. The other choice "
            "keeps the copy without a finding whatever its quality."
        )
        set_search_terms(
            self.repairable, "truncated frame", "repairable", "repair", "duplicate quality"
        )
        self.repair_steps = QSpinBox()
        self.repair_steps.setObjectName("duplicateQualityRepairStepsSpinBox")
        self.repair_steps.setAccessibleName(
            "Steps of the MP3 bit-rate ladder a repairable copy must be above a clean copy"
        )
        self.repair_steps.setRange(0, 6)
        self.repair_steps.setSpecialValueText("Always")
        self.repair_steps.setSuffix(" steps")
        self.repair_steps.setToolTip(
            "How much better a copy with a repairable finding must be: steps of the MP3 "
            "bit-rate ladder (... 96, 112, 128, 160, 192, 224, 256, 320 kbps; AAC and VBR "
            "copies count at their MP3-equivalent rate). 1 (default): 128 against 160 kbps or "
            "more. Always: a repairable finding never decides on its own."
        )
        set_search_terms(self.repair_steps, "bit rate", "repair", "truncated frame")
        self.repair_transcode = WrappingCheckBox(
            "Keep a repairable copy over clean copies that show transcode signs"
        )
        self.repair_transcode.setObjectName("duplicateQualityRepairTranscodeCheckBox")
        self.repair_transcode.setAccessibleName(
            "A repairable copy without transcode signs wins over transcoded clean copies"
        )
        set_search_terms(self.repair_transcode, "transcode", "repair", "upconverted")
        self.repair_kept = _combo(
            "duplicateQualityRepairKeptComboBox",
            "Whether a kept copy's repairable finding is repaired with the removal",
            _REPAIR_KEPT,
        )
        set_search_terms(self.repair_kept, "repair", "truncated frame", "duration header")
        self.decode = WrappingCheckBox("Decode files with ffmpeg for the decoded measurements")
        self.decode.setObjectName("audioAnalysisEnabledCheckBox")
        self.decode.setAccessibleName("Decode files for the audio-quality analysis")
        set_search_terms(self.decode, "audio analysis", "ffmpeg", "decode")
        self.seconds = QSpinBox()
        self.seconds.setObjectName("audioAnalysisSecondsSpinBox")
        self.seconds.setAccessibleName("Seconds decoded per file; 0 decodes the whole file")
        self.seconds.setRange(0, 1_800)
        self.seconds.setSpecialValueText("The whole file")
        self.seconds.setSuffix(" s")
        set_search_terms(self.seconds, "audio analysis", "seconds", "windows")
        self.workers = QSpinBox()
        self.workers.setObjectName("audioAnalysisWorkersSpinBox")
        self.workers.setAccessibleName("Files the audio-quality run analyses at once")
        self.workers.setRange(1, 32)
        set_search_terms(self.workers, "audio analysis", "parallel")
        self.on_preview = _combo(
            "audioAnalysisOnPreviewComboBox",
            "What a duplicates preview reads for a copy without a cached profile",
            _PREVIEW,
        )
        set_search_terms(self.on_preview, "audio analysis", "preview")
        self.preview_max = QSpinBox()
        self.preview_max.setObjectName("audioAnalysisPreviewMaxFilesSpinBox")
        self.preview_max.setAccessibleName("The most copies one preview decodes in memory")
        self.preview_max.setRange(1, 1_024)
        self.preview_max.setSuffix(" files")
        set_search_terms(self.preview_max, "audio analysis", "preview")
        self.skip = QLineEdit()
        self.skip.setObjectName("audioAnalysisSkipFoldersEdit")
        self.skip.setAccessibleName(
            "Folders the audio analysis leaves out, separated by semicolons"
        )
        self.skip.setPlaceholderText("Audio Books; Podcasts")
        set_search_terms(self.skip, "audio analysis", "skip folders")
        self.decode.toggled.connect(self._follow_decode_enablement)
        self.set_values(settings)

    def _follow_decode_enablement(self, enabled: bool) -> None:
        for editor in (self.seconds, self.workers, self.on_preview, self.preview_max, self.skip):
            editor.setEnabled(enabled)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(MODEL_ROW, self.model)
        form.addRow(FACTORS_ROW, self.factors)
        form.addRow(BAND_ROW, self.band)
        form.addRow(VBR_ROW, self.vbr)
        form.addRow(CREDIT_ROW, self.credit)
        form.addRow(CODECS_ROW, self.codecs)
        form.addRow(TRANSCODE_ROW, self.transcode)
        form.addRow("Duplicate quality from audio origin", self.origin_audit)
        form.addRow(CLIPPING_ROW, self.clipping)
        form.addRow(QUIET_ROW, self.quiet)
        form.addRow(DR_ROW, self.dynamic)
        form.addRow(REMASTER_ROW, self.remaster)
        form.addRow(REPAIRABLE_ROW, self.repairable)
        form.addRow(REPAIR_STEPS_ROW, self.repair_steps)
        form.addRow(REPAIR_TRANSCODE_ROW, self.repair_transcode)
        form.addRow(REPAIR_KEPT_ROW, self.repair_kept)
        form.addRow(DECODE_ROW, self.decode)
        form.addRow(SECONDS_ROW, self.seconds)
        form.addRow(WORKERS_ROW, self.workers)
        form.addRow(PREVIEW_ROW, self.on_preview)
        form.addRow(PREVIEW_MAX_ROW, self.preview_max)
        form.addRow(SKIP_ROW, self.skip)

    @staticmethod
    def _select(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(max(0, index))

    def set_values(self, settings: UserSettings) -> None:
        self._select(self.model, settings.duplicate_copies_quality_model)
        self.factors.setText(factors_text(list(settings.duplicate_copies_quality_factors)))
        self.band.setValue(settings.duplicate_copies_quality_bitrate_band_percent)
        self._select(self.vbr, settings.duplicate_copies_quality_vbr_preference)
        self.credit.setValue(settings.duplicate_copies_quality_vbr_credit_percent)
        self.codecs.setText(codecs_text(dict(settings.duplicate_copies_quality_codec_equivalence)))
        self._select(self.transcode, settings.duplicate_copies_transcode_sensitivity)
        self.origin_audit.setChecked(settings.lossy_origin_duplicate_ranking)
        self.clipping.setValue(settings.duplicate_copies_quality_clipping_per_minute)
        self.quiet.setValue(settings.duplicate_copies_quality_quiet_margin_lu)
        self.dynamic.setValue(settings.duplicate_copies_quality_dr_margin_db)
        self._select(self.remaster, settings.duplicate_copies_quality_remaster)
        self._select(self.repairable, settings.duplicate_copies_repairable_defects)
        self.repair_steps.setValue(settings.duplicate_copies_repair_bitrate_steps)
        self.repair_transcode.setChecked(settings.duplicate_copies_repair_over_transcode)
        self._select(self.repair_kept, settings.duplicate_copies_repair_kept_copies)
        self.decode.setChecked(settings.duplicate_copies_analysis_enabled)
        self._follow_decode_enablement(settings.duplicate_copies_analysis_enabled)
        self.seconds.setValue(settings.duplicate_copies_analysis_seconds)
        self.workers.setValue(settings.duplicate_copies_analysis_workers)
        self._select(self.on_preview, settings.duplicate_copies_analysis_on_preview)
        self.preview_max.setValue(settings.duplicate_copies_analysis_preview_max_files)
        self.skip.setText(skip_text(list(settings.duplicate_copies_analysis_skip_folders)))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own (the factors and codecs are validated
        here so a typo names its problem; the settings model validates the rest)."""

        return {
            "duplicate_copies_quality_model": self.model.currentData(),
            "duplicate_copies_quality_factors": list(
                validate_factors(factors_values(self.factors.text()))
            ),
            "duplicate_copies_quality_bitrate_band_percent": self.band.value(),
            "duplicate_copies_quality_vbr_preference": self.vbr.currentData(),
            "duplicate_copies_quality_vbr_credit_percent": self.credit.value(),
            "duplicate_copies_quality_codec_equivalence": validate_codec_equivalence(
                codecs_values(self.codecs.text())
            ),
            "duplicate_copies_transcode_sensitivity": self.transcode.currentData(),
            "lossy_origin_duplicate_ranking": self.origin_audit.isChecked(),
            "duplicate_copies_quality_clipping_per_minute": self.clipping.value(),
            "duplicate_copies_quality_quiet_margin_lu": self.quiet.value(),
            "duplicate_copies_quality_dr_margin_db": self.dynamic.value(),
            "duplicate_copies_quality_remaster": self.remaster.currentData(),
            "duplicate_copies_repairable_defects": self.repairable.currentData(),
            "duplicate_copies_repair_bitrate_steps": self.repair_steps.value(),
            "duplicate_copies_repair_over_transcode": self.repair_transcode.isChecked(),
            "duplicate_copies_repair_kept_copies": self.repair_kept.currentData(),
            "duplicate_copies_analysis_enabled": self.decode.isChecked(),
            "duplicate_copies_analysis_seconds": self.seconds.value(),
            "duplicate_copies_analysis_workers": self.workers.value(),
            "duplicate_copies_analysis_on_preview": self.on_preview.currentData(),
            "duplicate_copies_analysis_preview_max_files": self.preview_max.value(),
            "duplicate_copies_analysis_skip_folders": skip_values(self.skip.text()),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "duplicate_copies_quality_factors": self.factors,
            "duplicate_copies_quality_codec_equivalence": self.codecs,
            "duplicate_copies_analysis_skip_folders": self.skip,
        }
