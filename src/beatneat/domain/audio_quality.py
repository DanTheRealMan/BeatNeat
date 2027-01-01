"""Audio-quality profiles and the detailed quality model of duplicate copies (0.7.88 part B).

Goal: duplicate removal weighs the quality of lossy and lossless copies (lossless bit rate, VBR
over CBR, lossy bit rate, audio level, MP3 file errors and other measures that help select the
best lossy and the best lossless copy).

Until 0.7.87 a duplicate group's copies ranked lossless > effective bit rate > integrity verdict
(``duplicate_copies_quality_order``), then by location and the tie-breaks. This module holds the
pure rules of the **detailed** model (no I/O):

* **The profile** of one file (:class:`QualityProfile`): its header facts (:class:`HeaderFacts`:
  codec, bit rate and its mode, encoder and preset from the LAME/Xing/VBRI header, the LAME
  lowpass, sample rate, bit depth, channels and stereo mode, DRM, the FLAC MD5) read cheaply, and
  optionally the decoded measurements (:class:`DecodedFacts`: the spectral cutoff and its
  sharpness, the effective bit depth, upsampling, stereo, peak, loudness, dynamic range,
  clipping, DC offset, dropouts, silent gaps, abrupt ends, the decoded length, decoder errors,
  the FLAC MD5 check) measured with ffmpeg and cached (``application/audio_quality``).
* **Detectors** that read a profile: transcode signs (:func:`transcode_assessment`: a lossless
  file with an encoder's brick-wall lowpass, a lossy file whose cutoff lies far below what its
  claimed bit rate keeps), the effective resolution, the MP3-equivalent bit rate (codec
  equivalence and the VBR credit), the encoder tier.
* **Ranking by elimination** (:func:`rank_detailed`): the copies of one format class pass the
  factors of ``duplicate_copies_quality_factors`` in order; at each factor the copies that fall
  outside the factor's tie band of the best one drop out, with the factor and both values
  recorded, so every decision explains itself ("removed MP3 CBR 256 kbps with 3 decoder errors").
  What is known counts (0.9.10): a copy without a decoded measurement is neither better nor worse
  at that step, and the others are compared all the same. Tiny differences tie: a bit rate within
  10 %, a dynamic range within 3 dB, loudness within the quiet margin; then the location priority
  and the 0.7.61-0.7.63 tie-breaks decide as before.

Both models compare playback before format and the optional factors. The basic model
uses existing measurements only. A quick check cannot prove the song plays cleanly.

Within a playback tie, the repair preference can still apply. A copy whose only integrity
findings are ones BeatNeat repairs losslessly (a truncated final frame, a wrong duration
header: the integrity class ``repairable``) used to drop out at the first step against a clean
copy, so a 192 kbps copy with a cut-short last frame was removed for a clean 128 kbps one. Under
``duplicate_copies_repairable_defects`` = ``repair_better_copy`` (the default) such a copy counts
as it will be once repaired (passing) whenever it is clearly better than the best copy without the
defect (:func:`repaired_keys`): a bit-rate class gap of at least
``duplicate_copies_repair_bitrate_steps`` steps of the MP3 bit-rate ladder
(:data:`BITRATE_LADDER_KBPS`, on the MP3-equivalent rate: the codec equivalence and the VBR credit
count), or (``duplicate_copies_repair_over_transcode``) the clean copies all show transcode signs
and it does not. The kept copy's repair is
then planned with the removal. When every quality factor ties, the copy that needs no repair wins
(the stage ``integrity.repair``). ``prefer_no_repair`` is the 0.8.35 ranking.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from statistics import median
from typing import Any, Final, Literal

from beatneat.domain.sound_note import WorkshopSound
from beatneat.domain.source_damage import DURATION_HEADER_CODE, TRUNCATED_FRAME_CODE

ANALYSIS_VERSION: Final = "audio-quality-v1"

QualityModel = Literal["detailed", "basic"]
QUALITY_MODELS: Final[tuple[QualityModel, ...]] = ("detailed", "basic")
VbrPreference = Literal["comparable", "tie_only", "off"]
VBR_PREFERENCES: Final[tuple[VbrPreference, ...]] = ("comparable", "tie_only", "off")
# 0.8.36 part DQ (``duplicate_copies_repairable_defects``): how a repairable integrity finding
# ranks against a clearly better copy.
RepairableRanking = Literal["repair_better_copy", "prefer_no_repair"]
REPAIRABLE_RANKINGS: Final[tuple[RepairableRanking, ...]] = (
    "repair_better_copy",
    "prefer_no_repair",
)
# The MP3 bit-rate ladder (kbps): a "bit-rate class" is a step of it. A copy's MP3-equivalent rate
# is placed on its highest step at or below the rate (within LADDER_SLACK_KBPS: an average of
# 191.9 kbps is the 192 step).
BITRATE_LADDER_KBPS: Final[tuple[int, ...]] = (
    32,
    40,
    48,
    56,
    64,
    80,
    96,
    112,
    128,
    160,
    192,
    224,
    256,
    320,
)
LADDER_SLACK_KBPS: Final = 2.0
REPAIR_STEPS_RANGE: Final = (0, 6)
TranscodeSensitivity = Literal["off", "conservative", "balanced", "aggressive"]
TRANSCODE_SENSITIVITIES: Final[tuple[TranscodeSensitivity, ...]] = (
    "off",
    "conservative",
    "balanced",
    "aggressive",
)
# How far below the expected cutoff a brick-wall lowpass must lie to count as a transcode.
TRANSCODE_MARGINS_HZ: Final[Mapping[str, float]] = {
    "conservative": 3_000.0,
    "balanced": 2_000.0,
    "aggressive": 1_000.0,
}
# A cutoff counts as a brick wall (an encoder's lowpass) with this drop across it.
SHARP_CUTOFF_DB: Final = 25.0

# The factors of the detailed model, in the default order (``duplicate_copies_quality_factors``).
QUALITY_FACTORS: Final[tuple[str, ...]] = (
    "integrity",
    "completeness",
    "authenticity",
    "resolution",
    "bitrate",
    "encoding",
    "level",
    "fingerprint",
)
FACTOR_LABELS: Final[Mapping[str, str]] = {
    "drm": "no DRM protection",
    "integrity": "fewer file errors (the integrity audit, decoder errors, the FLAC MD5)",
    "completeness": "a complete track (no missing audio, cut-off end, dropouts or silent gaps)",
    "authenticity": "no transcode signs (a lossless file whose audio ends early)",
    "resolution": "a higher real resolution (bit depth, sample rate, channels)",
    "bitrate": "a higher effective bit rate",
    "origin": "an original file, not one made from another file",
    "encoding": "a better encoding (VBR, a known encoder preset)",
    "level": "a better audio level (not too quiet, not clipped, more dynamic range)",
    "fingerprint": "a fingerprint closer to the group's recording",
}
# The sub-steps of each factor, in their fixed order, with their labels.
STAGE_LABELS: Final[Mapping[str, str]] = {
    "drm": "no DRM protection",
    "integrity.playback": "less damage to the sound",
    "integrity.verdict": "a better integrity verdict",
    "integrity.errors": "fewer decoder errors",
    # 0.8.36 part DQ: after every quality factor tied, the copy that needs no lossless repair.
    "integrity.repair": "no repair needed (the other copy's finding is repairable)",
    "completeness.truncated": "no missing audio",
    "completeness.cut": "no cut-off start or end",
    "completeness.dropouts": "fewer dropouts",
    "completeness.gaps": "fewer silent gaps inside the track",
    # A lossless file known to come from a lossy one counts as that file (``LossyOrigin``).
    "authenticity.source": "real lossless audio",
    "authenticity": "no transcode signs",
    "resolution.channels": "real stereo",
    "resolution.depth": "a higher real bit depth and sample rate",
    "resolution.padding": "a file that holds no empty bits or added sample rate",
    "resolution.sample_rate": "a full sample rate (44.1 kHz or more)",
    "bitrate.lossy": "a higher effective bit rate",
    "bitrate.lossless": "a lossless bit rate that is not unusually low",
    "origin.source": "the file the other copy was made from",
    "origin.sound": "the original's sound, not one changed in the Sound workshop",
    "origin.original": "an original file, not one made from another file",
    "encoding.vbr": "VBR encoding",
    "encoding.encoder": "a known encoder and preset",
    "encoding.genuine": "no upconversion",
    "encoding.md5": "a FLAC MD5 signature",
    "level.quiet": "a normal loudness for the group",
    "level.clipping": "no clipping",
    "level.dynamic_range": "more dynamic range",
    "level.dc_offset": "no DC offset",
    "fingerprint": "a fingerprint closer to the group's recording",
}

LOSSLESS_CODECS: Final = frozenset(
    {"flac", "alac", "ape", "wav", "aiff", "wma_lossless", "dsf", "dff"}
)
# One-bit DSD streams: measured as 176.4 kHz PCM.
DSD_CODECS: Final = frozenset({"dsf", "dff"})
CODEC_LABELS: Final[Mapping[str, str]] = {
    "wavpack": "WavPack",
    "musepack": "Musepack",
    "dsf": "DSF (DSD)",
    "dff": "DSDIFF (DSD)",
    "mp3": "MP3",
    "mp2": "MP2",
    "aac": "AAC",
    "vorbis": "Ogg Vorbis",
    "opus": "Opus",
    "wma": "WMA",
    "flac": "FLAC",
    "alac": "ALAC",
    "ape": "APE",
    "wav": "WAV",
    "aiff": "AIFF",
    "wma_lossless": "WMA Lossless",
    "unknown": "audio",
}
# ``duplicate_copies_quality_codec_equivalence``: a lossy codec's bit rate counts as this
# percentage of an MP3's (AAC 128 kbps sounds about like MP3 160-170 kbps).
DEFAULT_CODEC_EQUIVALENCE: Final[Mapping[str, int]] = {
    "mp3": 100,
    "mp2": 70,
    "aac": 130,
    "vorbis": 130,
    "opus": 160,
    "wma": 100,
}
CODEC_EQUIVALENCE_RANGE: Final = (25, 400)

# The lowpass LAME 3.98-3.100 applies at each constant bit rate (Hz, 44.1 kHz stereo); other MP3
# encoders keep at least LEGACY_LOWPASS_SLACK_HZ less (FhG and Xing at 128 kbps: 16 kHz).
MP3_LOWPASS_HZ: Final[tuple[tuple[int, float], ...]] = (
    (32, 8_000.0),
    (48, 10_000.0),
    (64, 11_000.0),
    (80, 13_500.0),
    (96, 15_000.0),
    (112, 15_500.0),
    (128, 17_000.0),
    (160, 17_500.0),
    (192, 18_500.0),
    (224, 19_400.0),
    (256, 19_700.0),
    (320, 20_000.0),
)
LEGACY_LOWPASS_SLACK_HZ: Final = 1_000.0
# A lossless file of 44.1/48 kHz keeps content to at least this share of the Nyquist frequency
# (a CD's anti-alias filter sits at about 21-22 kHz).
LOSSLESS_FULL_BAND_SHARE: Final = 0.93
# Two lossless copies whose audio ends within this much of each other hold the same recording's
# band: an old recording that stops at 8 kHz does so in every copy, and says nothing of any.
SAME_BAND_HZ: Final = 1_000.0
# A hi-res file (above 48 kHz) whose content stops below this frequency, or whose energy above
# 22.05 kHz lies this far below the whole, is a CD-resolution master upsampled.
UPSAMPLED_CUTOFF_HZ: Final = 24_500.0
# A brick wall below this is a lower rate's anti-alias filter (a soft resampler leaks the band up
# to about 25 kHz; a real 88.2/96 kHz converter filters near its own Nyquist frequency).
UPSAMPLED_SHARP_CUTOFF_HZ: Final = 26_500.0
UPSAMPLED_ABOVE_22K_DB: Final = -80.0
# Content of an upsampled file stopping at or below this came from a CD (44.1 kHz), else 48 kHz.
CD_BAND_HZ: Final = 22_100.0
# A lossless bit rate under this share of the PCM rate hints at mono content, a transcode or
# digital silence (FLAC of a CD is usually 50-70 % of 1,411 kbps).
LOW_LOSSLESS_SHARE: Final = 0.20
# A decoded length this much shorter than the header's: audio is missing.
TRUNCATED_SECONDS: Final = 1.0
# An abrupt end on a copy this much shorter than the group's longest: cut off.
CUT_OFF_SECONDS: Final = 1.0
# A DC offset beyond this share of full scale.
DC_OFFSET_LIMIT: Final = 0.01
# Decoder damage counts by class: up to 2 (a stray header at a junk tail) is minor, then 3-20,
# 21-200 and more; non-conformant frames (an old encoder's overreads) up to 10, 11-500 and more.
# Copies of one class tie on the errors, so a handful more never outweighs the location.
DAMAGE_CLASSES: Final[tuple[int, ...]] = (2, 20, 200)
NONCONFORMANT_CLASSES: Final[tuple[int, ...]] = (10, 500)
# A fingerprint this much further (mean bit error rate) from the group than the closest copy's.
FINGERPRINT_BAND: Final = 0.05
# Stereo: the side signal this far below the channels is one signal in two channels.
MONO_SIDE_DB: Final = -50.0


# -- the profile ------------------------------------------------------------------------------


def _clean(document: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if value not in (None, (), [], "")}


@dataclass(frozen=True, slots=True)
class HeaderFacts:
    """What a file's headers say about its audio (read without decoding)."""

    codec: str = "unknown"
    lossless: bool = False
    drm: bool = False
    bitrate_kbps: float | None = None
    # "cbr", "vbr", "abr" (None: unknown)
    bitrate_mode: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bits_per_sample: int | None = None
    # "stereo", "joint_stereo", "dual_channel", "mono"
    channel_mode: str | None = None
    encoder: str | None = None
    encoder_settings: str | None = None
    lowpass_hz: float | None = None
    duration_seconds: float | None = None
    md5_present: bool | None = None
    replaygain: bool = False
    crc_protected: bool | None = None
    # 0.9.11: the note a copy from the Sound workshop carries in its tags (domain/sound_note).
    sound_note: str | None = None

    def document(self) -> dict[str, Any]:
        return _clean({item.name: getattr(self, item.name) for item in fields(self)})

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> HeaderFacts:
        names = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in document.items() if key in names})


@dataclass(frozen=True, slots=True)
class DecodedFacts:
    """What the decoded audio measured (``audio/quality_metrics``, ffmpeg's ebur128/astats)."""

    whole_file: bool = True
    seconds: float = 0.0
    decoded_seconds: float | None = None
    # Audio missing against the header's length at the analysis (the whole file or the tail
    # window); the model judges with the inventory's (counted) length instead
    # (:func:`missing_seconds`). In three-window mode, where the tail window started and how
    # much it decoded.
    truncated_seconds: float | None = None
    tail_start_seconds: float | None = None
    tail_seconds: float | None = None
    # Damage the decoder reported (a missing frame header, a failed frame, a CRC mismatch)
    # and frames an encoder wrote out of the standard (an MP3 frame reading past its end).
    decode_errors: int = 0
    decode_warnings: int = 0
    error_messages: tuple[str, ...] = ()
    # FLAC: whether the decoded samples match STREAMINFO's MD5 (None: not checked).
    md5_ok: bool | None = None
    cutoff_hz: float | None = None
    cutoff_sharpness_db: float | None = None
    spectrum_db: tuple[float, ...] = ()
    above_22k_db: float | None = None
    effective_bits: int | None = None
    stereo_side_db: float | None = None
    peak_dbfs: float | None = None
    rms_dbfs: float | None = None
    loudness_lufs: float | None = None
    loudness_range_lu: float | None = None
    dynamic_range_db: float | None = None
    dc_offset: float | None = None
    clipped_runs: int = 0
    clipped_samples: int = 0
    dropouts: int = 0
    silent_gaps: int = 0
    longest_gap_seconds: float = 0.0
    abrupt_start: bool = False
    abrupt_end: bool = False

    @property
    def clipped_runs_per_minute(self) -> float:
        return 0.0 if self.seconds <= 0 else self.clipped_runs * 60.0 / self.seconds

    @property
    def sharp_cutoff(self) -> bool:
        return (self.cutoff_sharpness_db or 0.0) >= SHARP_CUTOFF_DB

    def document(self) -> dict[str, Any]:
        document = {item.name: getattr(self, item.name) for item in fields(self)}
        document["spectrum_db"] = list(self.spectrum_db)
        document["error_messages"] = list(self.error_messages)
        cleaned = _clean(document)
        # Zero counts and false flags are measurements too: keep them.
        for name in (
            "whole_file",
            "decode_errors",
            "decode_warnings",
            "clipped_runs",
            "dropouts",
            "silent_gaps",
            "abrupt_start",
            "abrupt_end",
        ):
            cleaned[name] = document[name]
        return cleaned

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> DecodedFacts:
        names = {item.name for item in fields(cls)}
        values = {key: value for key, value in document.items() if key in names}
        for name in ("spectrum_db", "error_messages"):
            if name in values:
                values[name] = tuple(values[name] or ())
        return cls(**values)


ProfileStatus = Literal["analysed", "header_only", "decoder_missing", "failed"]
PROFILE_STATUSES: Final = frozenset({"analysed", "header_only", "decoder_missing", "failed"})


@dataclass(frozen=True, slots=True)
class QualityProfile:
    """One file's audio-quality profile."""

    header: HeaderFacts
    decoded: DecodedFacts | None = None
    status: ProfileStatus = "header_only"
    error: str | None = None
    version: str = ANALYSIS_VERSION
    analysis_seconds: float | None = None

    @property
    def analysed(self) -> bool:
        return self.decoded is not None

    def document(self) -> dict[str, Any]:
        return _clean(
            {
                "version": self.version,
                "status": self.status,
                "error": self.error,
                "analysis_seconds": self.analysis_seconds,
                "header": self.header.document(),
                "decoded": None if self.decoded is None else self.decoded.document(),
            }
        )

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> QualityProfile:
        decoded = document.get("decoded")
        status = str(document.get("status") or "header_only")
        return cls(
            header=HeaderFacts.from_document(dict(document.get("header") or {})),
            decoded=(
                None if not isinstance(decoded, Mapping) else DecodedFacts.from_document(decoded)
            ),
            status=status if status in PROFILE_STATUSES else "failed",  # type: ignore[arg-type]
            error=document.get("error"),
            version=str(document.get("version") or ANALYSIS_VERSION),
            analysis_seconds=document.get("analysis_seconds"),
        )


# -- what a lossless file was made from ----------------------------------------------------------

_ORIGIN_WORDS: Final[Mapping[str, str]] = {
    "mp3": "an MP3 file",
    "mp2": "an MP2 file",
    "aac": "an AAC file",
    "vorbis": "an Ogg Vorbis file",
    "opus": "an Opus file",
    "wma": "a WMA file",
    "musepack": "a Musepack file",
}


@dataclass(frozen=True, slots=True)
class LossyOrigin:
    """The lossy file a lossless file was made from, as BeatNeat's own journals name it.

    Converting a lossy file to a lossless format keeps its loss, so such a file ranks as its
    source: lossy, with the source's codec and bit rate, whatever its own bit depth and sample
    rate say. A measured cutoff never makes one: an old recording ends as early as an MP3.
    """

    codec: str = "unknown"
    bitrate_kbps: float | None = None
    bitrate_mode: str | None = None
    sample_rate: int | None = None
    # The files it was made from that are still there, as the inventory names them: between a
    # file and its own source the source wins.
    sources: tuple[str, ...] = ()
    # 0.9.11: the new file is in a lossy format itself, so it holds no more than either one.
    lossy_file: bool = False
    # Only the file's own tags say so. That lowers its place and removes nothing by itself.
    from_note: bool = False

    @property
    def phrase(self) -> str:
        """The origin in plain words: "made from an MP3 file, 320 kbps"."""

        words = f"made from {_ORIGIN_WORDS.get(self.codec, 'a lossy file')}"
        if not self.bitrate_kbps:
            return words
        return f"{words}, {self.bitrate_kbps:.0f} kbps"

    def document(self) -> dict[str, Any]:
        return {
            "codec": self.codec,
            "bitrate_kbps": self.bitrate_kbps,
            "description": self.phrase,
        }


def source_header(header: HeaderFacts, origin: LossyOrigin) -> HeaderFacts:
    """The header a file made from a lossy one is compared by: its source's."""

    own_rate = min(header.sample_rate, 48_000) if header.sample_rate else None
    return HeaderFacts(
        codec=origin.codec,
        lossless=False,
        drm=header.drm,
        bitrate_kbps=origin.bitrate_kbps,
        bitrate_mode=origin.bitrate_mode,
        sample_rate=origin.sample_rate or own_rate,
        channels=header.channels,
        duration_seconds=header.duration_seconds,
        replaygain=header.replaygain,
    )


# -- settings ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class QualitySettings:
    """The settings of the detailed model (bound into a removal's confirmation)."""

    model: QualityModel = "detailed"
    factors: tuple[str, ...] = QUALITY_FACTORS
    bitrate_band_percent: float = 10.0
    vbr_preference: VbrPreference = "comparable"
    vbr_credit_percent: float = 25.0
    codec_equivalence: Mapping[str, int] = field(
        default_factory=lambda: dict(DEFAULT_CODEC_EQUIVALENCE)
    )
    transcode_sensitivity: TranscodeSensitivity = "balanced"
    clipping_runs_per_minute: float = 50.0
    quiet_margin_lu: float = 10.0
    dynamic_range_margin_db: float = 3.0
    # 0.8.36 part DQ: a repairable finding never keeps a clearly worse copy
    # (``duplicate_copies_repairable_defects``, ``duplicate_copies_repair_bitrate_steps``,
    # ``duplicate_copies_repair_over_transcode``).
    repairable_ranking: RepairableRanking = "repair_better_copy"
    repair_bitrate_steps: int = 1
    repair_over_transcode: bool = True

    @property
    def detailed(self) -> bool:
        return self.model == "detailed"

    @property
    def repairs_better_copies(self) -> bool:
        return self.repairable_ranking == "repair_better_copy"

    def document(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "factors": list(self.factors),
            "bitrate_band_percent": self.bitrate_band_percent,
            "vbr_preference": self.vbr_preference,
            "vbr_credit_percent": self.vbr_credit_percent,
            "codec_equivalence": dict(sorted(self.codec_equivalence.items())),
            "transcode_sensitivity": self.transcode_sensitivity,
            "clipping_runs_per_minute": self.clipping_runs_per_minute,
            "quiet_margin_lu": self.quiet_margin_lu,
            "dynamic_range_margin_db": self.dynamic_range_margin_db,
            "repairable_ranking": self.repairable_ranking,
            "repair_bitrate_steps": self.repair_bitrate_steps,
            "repair_over_transcode": self.repair_over_transcode,
        }


def validate_factors(values: Iterable[str]) -> tuple[str, ...]:
    """The factor order: known factors, each once (an empty list leaves only the format class,
    DRM and the tie-breaks)."""

    cleaned: list[str] = []
    for value in values:
        name = str(value).strip().casefold()
        if name not in QUALITY_FACTORS:
            raise ValueError(
                f"Unknown quality factor {value!r}; the factors are {', '.join(QUALITY_FACTORS)}."
            )
        if name in cleaned:
            raise ValueError(f"The quality factor {name!r} is named twice.")
        cleaned.append(name)
    return tuple(cleaned)


def validate_codec_equivalence(values: Mapping[str, object]) -> dict[str, int]:
    """Known lossy codecs, each a whole percentage of 25-400 (MP3 is 100)."""

    low, high = CODEC_EQUIVALENCE_RANGE
    cleaned: dict[str, int] = {}
    for key, value in values.items():
        name = str(key).strip().casefold()
        if name not in DEFAULT_CODEC_EQUIVALENCE:
            raise ValueError(
                f"Unknown lossy codec {key!r}; the codecs are "
                f"{', '.join(DEFAULT_CODEC_EQUIVALENCE)}."
            )
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"The equivalence of {name} is a whole percentage.")
        number = int(value)
        if number != value or not low <= number <= high:
            raise ValueError(f"The equivalence of {name} is a whole percentage of {low}-{high}.")
        cleaned[name] = number
    return {**DEFAULT_CODEC_EQUIVALENCE, **cleaned}


# -- detectors --------------------------------------------------------------------------------


def expected_mp3_lowpass(kbps: float) -> float:
    """The lowpass an MP3 encoder keeps at ``kbps`` (LAME's defaults, interpolated)."""

    table = MP3_LOWPASS_HZ
    if kbps <= table[0][0]:
        return table[0][1]
    for (low_kbps, low_hz), (high_kbps, high_hz) in itertools.pairwise(table):
        if kbps <= high_kbps:
            share = (kbps - low_kbps) / (high_kbps - low_kbps)
            return low_hz + share * (high_hz - low_hz)
    return table[-1][1]


def implied_kbps(cutoff_hz: float) -> float:
    """The highest standard MP3 bit rate an encoder could have cut at ``cutoff_hz`` (the source a
    transcode came from, read generously: the older encoders' lowpass, LAME's less
    :data:`LEGACY_LOWPASS_SLACK_HZ`, with 250 Hz of slack): 16 kHz is 128 kbps, 18.5 kHz 256."""

    found = MP3_LOWPASS_HZ[0][0]
    for kbps, lowpass in MP3_LOWPASS_HZ:
        if lowpass - LEGACY_LOWPASS_SLACK_HZ <= cutoff_hz + 250.0:
            found = kbps
    return float(found)


def is_lame(header: HeaderFacts) -> bool:
    encoder = (header.encoder or "").casefold()
    return encoder.startswith("lame") or encoder.startswith("lav")


@dataclass(frozen=True, slots=True)
class Transcode:
    """What the spectrum says about a file's source."""

    suspected: bool
    cutoff_hz: float | None
    expected_hz: float | None
    sharp: bool
    # The MP3 bit rate the cutoff points to when a transcode is suspected.
    implied_kbps: float | None = None

    def phrase(self, lossless: bool) -> str:
        if self.cutoff_hz is None:
            return ""
        cutoff = f"{self.cutoff_hz / 1000:.1f} kHz"
        if self.suspected and lossless:
            # Never a claim: many old recordings end there too.
            about = f"{self.cutoff_hz / 1000:.1f}".removesuffix(".0")
            return f"ends at about {about} kHz (an old recording or a converted MP3)"
        if self.suspected:
            return f"a {cutoff} cutoff (upconverted, about {self.implied_kbps:.0f} kbps of audio)"
        if lossless:
            return "no transcode signs"
        return f"cutoff {cutoff}"


def transcode_assessment(
    header: HeaderFacts, decoded: DecodedFacts | None, sensitivity: str
) -> Transcode | None:
    """Transcode signs: a brick-wall lowpass far below what the format keeps.

    A lossless file keeps content to about 93 % of its Nyquist frequency (20.5 kHz for 44.1 kHz);
    a sharp cutoff ``TRANSCODE_MARGINS_HZ[sensitivity]`` or more below that is an MP3 or AAC
    encoder's lowpass (16 kHz: 128 kbps). A lossy file keeps about what its encoder's lowpass at
    its claimed bit rate allows (the LAME header names the lowpass; otherwise LAME's defaults,
    1 kHz less for other encoders); a sharp cutoff that far below it means the audio came from a
    lower bit rate (a "320 kbps" file cut at 16 kHz is an upconverted 128 kbps one). ``None``: not
    analysed, or ``off``.
    """

    if decoded is None or sensitivity == "off" or decoded.cutoff_hz is None:
        return None
    margin = TRANSCODE_MARGINS_HZ.get(sensitivity, TRANSCODE_MARGINS_HZ["balanced"])
    cutoff = float(decoded.cutoff_hz)
    sharp = decoded.sharp_cutoff
    rate = header.sample_rate or 44_100
    if header.lossless:
        expected = min(rate, 48_000) / 2.0 * LOSSLESS_FULL_BAND_SHARE
        suspected = sharp and cutoff <= expected - margin
        return Transcode(
            suspected=suspected,
            cutoff_hz=cutoff,
            expected_hz=round(expected, 0),
            sharp=sharp,
            implied_kbps=implied_kbps(cutoff) if suspected else None,
        )
    kbps = header.bitrate_kbps
    if not kbps:
        return Transcode(False, cutoff, None, sharp)
    if header.lowpass_hz and is_lame(header):
        expected = float(header.lowpass_hz)
    else:
        slack = 0.0 if is_lame(header) else LEGACY_LOWPASS_SLACK_HZ
        expected = expected_mp3_lowpass(kbps) - slack
    expected = min(expected, rate / 2.0 * LOSSLESS_FULL_BAND_SHARE)
    suspected = sharp and cutoff <= expected - margin
    return Transcode(
        suspected=suspected,
        cutoff_hz=cutoff,
        expected_hz=round(expected, 0),
        sharp=sharp,
        implied_kbps=implied_kbps(cutoff) if suspected else None,
    )


def effective_sample_rate(header: HeaderFacts, decoded: DecodedFacts | None) -> int | None:
    """The header's sample rate, or for a hi-res file without content above 22.05 kHz the CD
    (or DAT) rate it was upsampled from: 44.1 kHz when its content stops at a CD's band (a 96 kHz
    file made from a CD), else the rate family's (88.2 and 176.4 kHz: 44.1; 96 and 192: 48).
    A soft resampler's transition band hides which of the two it was."""

    rate = header.sample_rate
    if rate is None or rate <= 48_000 or decoded is None:
        return rate
    cutoff = decoded.cutoff_hz
    upsampled = (
        (cutoff is not None and cutoff < UPSAMPLED_CUTOFF_HZ)
        or (cutoff is not None and cutoff < UPSAMPLED_SHARP_CUTOFF_HZ and decoded.sharp_cutoff)
        or (decoded.above_22k_db is not None and decoded.above_22k_db <= UPSAMPLED_ABOVE_22K_DB)
    )
    if not upsampled:
        return rate
    if cutoff is not None and cutoff <= CD_BAND_HZ:
        return 44_100
    return 44_100 if rate % 44_100 == 0 else 48_000


def effective_bits(header: HeaderFacts, decoded: DecodedFacts | None) -> int | None:
    """The header's bit depth, or the bits the samples really use (a 24-bit file of 16-bit
    audio padded with zeros is 16-bit)."""

    bits = header.bits_per_sample
    if bits is None:
        return None
    if decoded is not None and decoded.effective_bits:
        return min(bits, int(decoded.effective_bits))
    return bits


def effective_channels(header: HeaderFacts, decoded: DecodedFacts | None) -> int | None:
    channels = header.channels
    if channels is None:
        return None
    if (
        channels >= 2
        and decoded is not None
        and decoded.stereo_side_db is not None
        and decoded.stereo_side_db <= MONO_SIDE_DB
    ):
        return 1
    return min(channels, 2)


def encoder_tier(header: HeaderFacts) -> int:
    """How much the encoder and preset are trusted (higher is better): 3 a LAME (or FFmpeg's
    libmp3lame) VBR preset -V0..-V3, --preset standard/extreme/insane or 256-320 kbps; 2 another
    LAME setting, or a known AAC/Vorbis/Opus encoder; 1 unknown; 0 an encoder known to be poor
    (FAAC, Xing without a LAME tag, LAME before 3.90, BladeEnc, Shine)."""

    encoder = (header.encoder or "").casefold()
    settings = (header.encoder_settings or "").casefold()
    if header.codec in {"mp3", "mp2"}:
        if any(word in encoder for word in ("blade", "shine")):
            return 0
        if encoder.startswith("lame"):
            version = encoder.removeprefix("lame").strip()
            major_minor = version.replace("r", ".").split(".")
            try:
                if (int(major_minor[0]), int(major_minor[1][:2] or 0)) < (3, 90):
                    return 0
            except (ValueError, IndexError):
                pass
        if is_lame(header):
            if any(
                key in settings
                for key in ("-v 0", "-v 1", "-v 2", "-v 3", "-v0", "-v1", "-v2", "-v3")
            ) or any(key in settings for key in ("standard", "extreme", "insane")):
                return 3
            if header.bitrate_kbps and header.bitrate_kbps >= 256:
                return 3
            return 2
        if encoder == "xing":
            return 0
        return 1
    if "faac" in encoder:
        return 0
    if encoder:
        return 2
    return 1


def equivalent_kbps(
    header: HeaderFacts,
    settings: QualitySettings,
    transcode: Transcode | None,
    *,
    vbr_credit: bool = True,
) -> float | None:
    """A lossy copy's bit rate as an MP3's (codec equivalence), with the VBR credit, never more
    than a suspected transcode's source."""

    kbps = header.bitrate_kbps
    if not kbps or header.lossless:
        return None
    factor = settings.codec_equivalence.get(header.codec, 100) / 100.0
    value = kbps * factor
    if (
        vbr_credit
        and settings.vbr_preference == "comparable"
        and header.bitrate_mode in {"vbr", "abr"}
    ):
        value *= 1.0 + settings.vbr_credit_percent / 100.0
    if transcode is not None and transcode.suspected and transcode.implied_kbps:
        value = min(value, float(transcode.implied_kbps))
    return round(value, 1)


def ladder_step(kbps: float) -> int:
    """0.8.36 part DQ: the index of the highest step of the MP3 bit-rate ladder
    (:data:`BITRATE_LADDER_KBPS`) at or below ``kbps`` (within :data:`LADDER_SLACK_KBPS`); -1
    below the lowest step. 128 kbps is step 8, 192 step 10, an average of 245 kbps step 11 (224)."""

    found = -1
    for index, step in enumerate(BITRATE_LADDER_KBPS):
        if step <= kbps + LADDER_SLACK_KBPS:
            found = index
    return found


# -- one copy as the model sees it ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CopyQuality:
    """One copy's facts as the detailed model compares them (inventory facts where the profile
    has none)."""

    key: str
    profile: QualityProfile | None
    header: HeaderFacts
    integrity: str
    duration: float | None
    fingerprint_ber: float | None = None
    # The lossy file this lossless file was made from (``header`` is then the source's).
    origin: LossyOrigin | None = None
    # The file's own header, where ``header`` is the source's and the file is lossy itself.
    own_header: HeaderFacts | None = None
    # What the Sound workshop did to it (0.9.11).
    sound: WorkshopSound | None = None
    # The caller's own record of the copy (``domain/duplicate_copies.CopyFacts``), for the
    # tie-break stages after the quality factors.
    source: Any = field(default=None, compare=False)
    repair_codes: tuple[str, ...] = ()

    @property
    def decoded(self) -> DecodedFacts | None:
        return None if self.profile is None else self.profile.decoded

    @property
    def analysed(self) -> bool:
        return self.decoded is not None


def counted_kbps(
    copy: CopyQuality, settings: QualitySettings, transcode: Transcode | None
) -> float | None:
    """The bit rate a lossy copy counts as. Made from another lossy file, and lossy itself, it
    holds no more than the smaller of the two."""

    rate = equivalent_kbps(copy.header, settings, transcode)
    if copy.own_header is None:
        return rate
    own = equivalent_kbps(copy.own_header, settings, None)
    known = [value for value in (rate, own) if value is not None]
    return min(known) if known else None


def merged_header(
    profile: QualityProfile | None,
    *,
    codec: str,
    lossless: bool,
    bitrate: int | None,
    sample_rate: int | None,
    channels: int | None,
    duration: float | None,
) -> HeaderFacts:
    """The profile's header facts, completed with the inventory's (the inventory's effective bit
    rate and counted length win: 0.7.58 and 0.7.85 measured them from the stream)."""

    base = HeaderFacts() if profile is None else profile.header
    kbps = None if not bitrate else round(bitrate / 1000.0, 1)
    return HeaderFacts(
        codec=base.codec if base.codec != "unknown" else codec,
        lossless=lossless,
        drm=base.drm,
        bitrate_kbps=kbps if kbps is not None else base.bitrate_kbps,
        bitrate_mode=base.bitrate_mode,
        sample_rate=sample_rate or base.sample_rate,
        channels=channels or base.channels,
        bits_per_sample=base.bits_per_sample,
        channel_mode=base.channel_mode,
        encoder=base.encoder,
        encoder_settings=base.encoder_settings,
        lowpass_hz=base.lowpass_hz,
        duration_seconds=duration if duration is not None else base.duration_seconds,
        md5_present=base.md5_present,
        replaygain=base.replaygain,
        crc_protected=base.crc_protected,
    )


def summary(
    header: HeaderFacts,
    decoded: DecodedFacts | None,
    settings: QualitySettings,
    *,
    brief: bool = False,
    origin: LossyOrigin | None = None,
    container: str = "",
) -> str:
    """A copy's quality in a few words: "MP3 LAME 3.99.5 -V 0 VBR 245 kbps, joint stereo, 44.1
    kHz, cutoff 19.6 kHz", "FLAC 16/44.1 kHz, no transcode signs". ``brief``: without the level
    measurements (dynamic range, loudness) a decision sentence does not need. ``origin``: "FLAC
    made from an MP3 file, 320 kbps" (``container`` is the file's own codec)."""

    codec = CODEC_LABELS.get(header.codec, header.codec.upper())
    parts: list[str] = []
    transcode = transcode_assessment(header, decoded, settings.transcode_sensitivity)
    if origin is not None:
        own = CODEC_LABELS.get(container, container.upper())
        parts.append(f"{own} {origin.phrase}".strip())
    elif header.lossless:
        bits = effective_bits(header, decoded)
        rate = effective_sample_rate(header, decoded)
        resolution = (
            f"{bits}/{(rate or 0) / 1000:g} kHz" if bits and rate else f"{(rate or 0) / 1000:g} kHz"
        )
        first = f"{codec} {resolution}"
        if bits and header.bits_per_sample and bits < header.bits_per_sample:
            first += f" (a {header.bits_per_sample}-bit file of {bits}-bit audio)"
        if rate and header.sample_rate and rate < header.sample_rate:
            first += f" (upsampled from {rate / 1000:g} kHz)"
        parts.append(first)
    else:
        words = [codec]
        if header.encoder:
            words.append(header.encoder)
        if header.encoder_settings:
            words.append(header.encoder_settings)
        if header.bitrate_mode:
            words.append(header.bitrate_mode.upper())
        if header.bitrate_kbps:
            words.append(f"{header.bitrate_kbps:.0f} kbps")
        parts.append(" ".join(words))
        if header.channel_mode and header.channel_mode != "stereo":
            parts.append(header.channel_mode.replace("_", " "))
        if header.sample_rate:
            parts.append(f"{header.sample_rate / 1000:g} kHz")
    if header.drm:
        parts.append("DRM-protected")
    if origin is None and transcode is not None and transcode.phrase(header.lossless):
        parts.append(transcode.phrase(header.lossless))
    if decoded is not None:
        if effective_channels(header, decoded) == 1 and (header.channels or 0) >= 2:
            parts.append("mono audio in two channels")
        if decoded.decode_errors:
            parts.append(f"{decoded.decode_errors} decoder error(s)")
        if decoded.decode_warnings > NONCONFORMANT_CLASSES[0]:
            parts.append(f"{decoded.decode_warnings} non-conformant frames")
        if decoded.md5_ok is False:
            parts.append("FLAC MD5 mismatch")
        missing = missing_seconds(decoded, header.duration_seconds)
        if missing > TRUNCATED_SECONDS:
            parts.append(f"{missing:.1f} s of audio missing")
        if decoded.dropouts:
            parts.append(f"{decoded.dropouts} dropout(s)")
        if decoded.clipped_runs_per_minute >= settings.clipping_runs_per_minute:
            parts.append(f"clipped ({decoded.clipped_runs_per_minute:.0f}/min)")
        if decoded.dynamic_range_db is not None and not brief:
            parts.append(f"DR {decoded.dynamic_range_db:.0f}")
        if decoded.loudness_lufs is not None and not brief:
            parts.append(f"{decoded.loudness_lufs:.1f} LUFS")
    return ", ".join(parts)


# -- elimination ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Stage:
    """One comparison of the elimination: the higher value is better; a value within the band
    of the best ties (``band`` relative, ``absolute`` in the value's own unit); ``None``: not
    known for that copy, which is then neither better nor worse at this stage (0.9.10)."""

    name: str
    value: Callable[[Any], Any]
    band: float = 0.0
    absolute: float = 0.0
    describe: Callable[[Any], str] = lambda _copy: ""

    def within(self, value: Any, best: Any) -> bool:
        if value == best:
            return True
        if isinstance(value, int | float) and isinstance(best, int | float):
            if self.band and best > 0 and value >= best * (1.0 - self.band):
                return True
            if self.absolute and value >= best - self.absolute:
                return True
        return False


@dataclass(frozen=True, slots=True)
class Loss:
    """Where one copy dropped out: the stage, its value and the best value then, and (0.9.10)
    the key of the copy that had the best value."""

    stage: str
    value: Any
    best: Any
    detail: str = ""
    best_detail: str = ""
    best_key: str = ""


@dataclass(slots=True)
class Elimination:
    """One round: the copies left at the end (best first by the last stage) and each dropped
    copy's loss; the stages that were skipped because fewer than two copies had a value."""

    remaining: list[Any]
    losses: dict[str, Loss] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    decided: str | None = None


type StepState = Literal["tie", "decides", "not_needed"]


def eliminate(
    copies: Sequence[Any],
    stages: Sequence[Stage],
    *,
    key: Callable[[Any], str],
    observed: dict[str, StepState] | None = None,
) -> Elimination:
    """Pass the copies through the stages: at each, the copies outside the band of the best drop
    out. The order of the input decides nothing (the last stage, the path, is a total order).

    0.9.10: what is known counts. A copy without a value stays in, and the others are compared
    all the same: a third, unmeasured copy doesn't hide the known damage of another one."""

    remaining = list(copies)
    result = Elimination(remaining=remaining)
    for stage in stages:
        if len(remaining) < 2:
            break
        values = [stage.value(copy) for copy in remaining]
        known = [value for value in values if value is not None]
        if len(known) < 2:
            result.skipped.append(stage.name)
            continue
        best = max(known)
        best_copy: Any = None
        kept: list[Any] = []
        for copy, value in zip(remaining, values, strict=True):
            if value is None or stage.within(value, best):
                kept.append(copy)
                continue
            if best_copy is None:
                best_copy = min(
                    (item for item, own in zip(remaining, values, strict=True) if own == best),
                    key=key,
                )
            result.losses[key(copy)] = Loss(
                stage=stage.name,
                value=value,
                best=best,
                detail=stage.describe(copy),
                best_detail=stage.describe(best_copy),
                best_key=key(best_copy),
            )
        dropped = len(kept) < len(remaining)
        if dropped:
            result.decided = stage.name
        if observed is not None:
            observed[stage.name] = "decides" if dropped else "tie"
        remaining = kept
    result.remaining = remaining
    return result


def full_order(
    copies: Sequence[Any], stages: Sequence[Stage], *, key: Callable[[Any], str]
) -> tuple[list[Any], dict[str, Loss]]:
    """Every copy best first (repeated rounds), and each copy's loss in the first round."""

    first = eliminate(copies, stages, key=key)
    order: list[Any] = []
    pending = list(copies)
    round_result = first
    while pending:
        winner = round_result.remaining[0]
        order.append(winner)
        pending = [copy for copy in pending if key(copy) != key(winner)]
        round_result = eliminate(pending, stages, key=key)
    return order, first.losses


def pairwise(
    winner: Any, other: Any, stages: Sequence[Stage], *, key: Callable[[Any], str]
) -> Loss | None:
    """The stage at which ``other`` loses to ``winner`` when only the two compete."""

    result = eliminate([winner, other], stages, key=key)
    return result.losses.get(key(other))


# -- the copy stages --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GroupContext:
    """What the copies of one group share: the median loudness, the longest length; 0.8.36 part
    DQ: the copies whose repairable finding counts as repaired (key -> why,
    :func:`repair_reasons`)."""

    median_loudness: float | None
    longest_duration: float | None
    repaired: Mapping[str, str] = field(default_factory=dict)
    # Whether a copy was made from a lossy file, and the ones whose own source competes too.
    made_from_lossy: bool = False
    with_own_source: frozenset[str] = frozenset()
    # Whether the Sound workshop changed the sound of one of them.
    changed_sound: bool = False
    # The highest frequency any lossless copy reaches (:func:`widest_cutoff`).
    widest_cutoff: float | None = None


def group_context(
    copies: Sequence[CopyQuality], settings: QualitySettings | None = None
) -> GroupContext:
    loudness = [
        copy.decoded.loudness_lufs
        for copy in copies
        if copy.decoded is not None and copy.decoded.loudness_lufs is not None
    ]
    durations = [copy.duration for copy in copies if copy.duration is not None]
    return GroupContext(
        median_loudness=median(loudness) if loudness else None,
        longest_duration=max(durations) if durations else None,
        repaired={} if settings is None else repair_reasons(copies, settings),
        made_from_lossy=any(copy.origin is not None for copy in copies),
        with_own_source=with_own_source({copy.key: made_of(copy) for copy in copies}),
        changed_sound=any(copy.sound is not None and copy.sound.changed for copy in copies),
        widest_cutoff=widest_cutoff(copies),
    )


def widest_cutoff(copies: Iterable[CopyQuality]) -> float | None:
    """How high the lossless copies' audio reaches at most (None: nothing measured)."""

    return max(
        (
            copy.decoded.cutoff_hz
            for copy in copies
            if copy.header.lossless
            and copy.decoded is not None
            and copy.decoded.cutoff_hz is not None
        ),
        default=None,
    )


def same_band(first: float | None, second: float | None) -> bool:
    """Whether two measured copies end at about the same frequency."""

    return first is not None and second is not None and abs(first - second) <= SAME_BAND_HZ


def ends_early(found: Transcode | None, widest: float | None) -> bool:
    """Whether a lossless copy's audio stops at an encoder's cutoff while another lossless copy
    really has more. A cutoff that every copy shares is the recording's own."""

    return (
        found is not None
        and found.suspected
        and found.cutoff_hz is not None
        and widest is not None
        and widest > found.cutoff_hz
        and not same_band(widest, found.cutoff_hz)
    )


def made_of(copy: Any) -> tuple[str, ...]:
    """The files a copy was made from, of a kind that never ranks above them: from a lossy file,
    or with a changed sound. ``copy``: anything with ``origin`` and ``sound``."""

    origin, sound = copy.origin, copy.sound
    return (
        *(() if origin is None else origin.sources),
        *(sound.sources if sound is not None and sound.changed else ()),
    )


def with_own_source(sources: Mapping[str, Sequence[str]]) -> frozenset[str]:
    """The files of a group (path -> what it was made from) whose own source is in the group."""

    return frozenset(
        path
        for path, own in sources.items()
        if any(source in sources and source != path for source in own)
    )


# 0.8.36 part DQ: why a repairable copy counts as repaired (the words of a decision).
REPAIR_REASON_LABELS: Final[Mapping[str, str]] = {
    "always": "a repairable finding never decides on its own",
    "bitrate": "a clearly higher bit rate than every copy without the finding",
    "transcode": "no transcode signs where every copy without the finding has them",
}


def _clean_integrity(integrity: str) -> bool:
    return _DETAILED_INTEGRITY.get(integrity, 3) >= _DETAILED_INTEGRITY["pass"]


def repair_reasons(copies: Sequence[CopyQuality], settings: QualitySettings) -> dict[str, str]:
    """0.8.36 part DQ: the copies whose only integrity findings are repairable (a truncated final
    frame, a wrong duration header) and that count as they will be once repaired, because they
    are clearly better than the best copy of their own format class without a finding: key ->
    ``always`` (``repair_bitrate_steps`` 0), ``bitrate`` (an MP3-equivalent rate at least
    ``repair_bitrate_steps`` steps of :data:`BITRATE_LADDER_KBPS` higher and outside the bit
    rate tie band) or ``transcode`` (``repair_over_transcode``: every such copy shows transcode
    signs and this one does not, a lossless one while its audio really reaches further; these
    copies' decoded profiles needed). Empty under ``prefer_no_repair``."""

    if not settings.repairs_better_copies:
        return {}
    sensitivity = settings.transcode_sensitivity

    def transcode(copy: CopyQuality) -> Transcode | None:
        return transcode_assessment(copy.header, copy.decoded, sensitivity)

    def rate(copy: CopyQuality) -> float | None:
        return counted_kbps(copy, settings, transcode(copy))

    found: dict[str, str] = {}
    for copy in copies:
        if copy.integrity != "repairable":
            continue
        clean = [
            other
            for other in copies
            if other.key != copy.key
            and other.header.lossless == copy.header.lossless
            and other.header.drm == copy.header.drm
            and _clean_integrity(other.integrity)
        ]
        if not clean:
            continue
        if settings.repair_bitrate_steps <= 0:
            found[copy.key] = "always"
            continue
        mine = None if copy.header.lossless else rate(copy)
        theirs = [value for value in (rate(other) for other in clean) if value is not None]
        if mine is not None and theirs:
            best = max(theirs)
            band = settings.bitrate_band_percent / 100.0
            if ladder_step(mine) - ladder_step(
                best
            ) >= settings.repair_bitrate_steps and mine > best * (1.0 + band):
                found[copy.key] = "bitrate"
                continue
        if settings.repair_over_transcode:
            own = transcode(copy)
            others = [transcode(other) for other in clean]
            if own is None or own.suspected:
                continue
            if all(
                ends_early(item, own.cutoff_hz)
                if copy.header.lossless
                else item is not None and item.suspected
                for item in others
            ):
                found[copy.key] = "transcode"
    return found


_DETAILED_INTEGRITY: Final[Mapping[str, int]] = {
    "damaged": 0,
    "fail": 1,
    "repairable": 2,
    "attention": 3,
    "pass": 3,  # nosec B105 # an integrity verdict, not a password
    "not_checked": 3,
    "outdated": 3,
}


def _decoded(copy: CopyQuality, value: Callable[[DecodedFacts], Any]) -> Any:
    decoded = copy.decoded
    return None if decoded is None else value(decoded)


def count_class(count: int, edges: Sequence[int]) -> int:
    """How many class edges a count exceeds (0: within the first class)."""

    return sum(1 for edge in edges if count > edge)


def missing_seconds(decoded: DecodedFacts, duration: float | None) -> float:
    """The audio missing from a copy: its length (the inventory's, counted from the frames for
    an MP3 whose header only estimates it) less what decoded (the whole file, or the tail window
    from where it started); the analysis's own figure when the length is unknown."""

    if duration is not None and duration > 0:
        if decoded.whole_file and decoded.decoded_seconds is not None:
            return max(0.0, round(duration - decoded.decoded_seconds, 2))
        if decoded.tail_start_seconds is not None and decoded.tail_seconds is not None:
            expected = max(0.0, duration - decoded.tail_start_seconds)
            return max(0.0, round(expected - decoded.tail_seconds, 2))
    return decoded.truncated_seconds or 0.0


def samples_proven(
    checksum_ok: bool | None, decoded_seconds: float | None, missing_seconds: float
) -> bool:
    """0.9.10: whether a whole decode proves that every sample is there and right, whatever the
    decoder says about single frames (it also stumbles over bytes after the audio, such as an old
    ID3 tag). The checksum of all samples must be stored and right, and the measured length full:
    without a checksum, or with the length the header states alone, nothing is proven."""

    return (
        checksum_ok is True
        and decoded_seconds is not None
        and decoded_seconds > 0
        and missing_seconds <= TRUNCATED_SECONDS
    )


def _proven(decoded: DecodedFacts) -> bool:
    return decoded.whole_file and samples_proven(
        decoded.md5_ok, decoded.decoded_seconds, decoded.truncated_seconds or 0.0
    )


def error_score(decoded: DecodedFacts) -> tuple[int, int]:
    """Decoder trouble as a score (higher is better): the damage class (a FLAC MD5 mismatch is
    the worst), then the class of non-conformant frames (:data:`DAMAGE_CLASSES`,
    :data:`NONCONFORMANT_CLASSES`). A file with every sample proven has none."""

    if _proven(decoded):
        return (0, 0)
    damage = (
        len(DAMAGE_CLASSES) + 1
        if decoded.md5_ok is False
        else count_class(decoded.decode_errors, DAMAGE_CLASSES)
    )
    return (-damage, -count_class(decoded.decode_warnings, NONCONFORMANT_CLASSES))


def decoder_damage(decoded: DecodedFacts) -> bool:
    """Real damage: more decoder errors than the minor class, or a FLAC MD5 mismatch."""

    return error_score(decoded)[0] < 0


# Below all decoder error bands, including the failed checksum band.
_UNPLAYABLE: Final = -(len(DAMAGE_CLASSES) + 3)


def playback_errors(decoded: DecodedFacts) -> int:
    """Ignore spurious errors only with proof of every sample."""

    return 0 if _proven(decoded) else decoded.decode_errors


def playback_rank(copy: CopyQuality) -> int:
    """Compare playback before format or preferences. Negative means damaged sound.

    Even one unaccounted-for error loses to a clean decode. Keep the established error
    bands and the exception for a verified, full-length sample stream. With only headers
    the order is provisional. The replacement check holds uncertain pairs.

    A fault that a repair fixes without touching the sound (a wrong length in the header)
    ties with no fault when the song plays whole and without errors. The quality steps and
    ``duplicate_copies_repairable_defects`` decide then.
    """

    decoded = copy.decoded
    if copy.integrity in {"damaged", "fail"}:
        return _UNPLAYABLE
    if decoded is None:
        return 1
    if decoded.decoded_seconds == 0 or missing_seconds(decoded, copy.duration) > TRUNCATED_SECONDS:
        return _UNPLAYABLE
    severity = error_score(decoded)[0]
    if severity < 0:
        return severity - 1
    if playback_errors(decoded):
        return -1
    return 1


def damage_known(copy: CopyQuality) -> bool:
    """A fault repairable without touching the sound is not damage to the song."""

    return playback_rank(copy) < 0


def whole_known(copy: CopyQuality) -> bool:
    """A quick structural pass alone says nothing about playback."""

    return copy.analysed and playback_rank(copy) > 0


def playback_detail(copy: CopyQuality) -> str:
    """The evidence for the decision, including the recorded repair when known."""

    words = []
    decoded = copy.decoded
    if decoded is not None:
        if decoded.decoded_seconds == 0:
            words.append("no sound could be read")
        elif (missing := missing_seconds(decoded, copy.duration)) > TRUNCATED_SECONDS:
            words.append(f"{missing:g} seconds of sound missing")
        if decoded.md5_ok is False:
            words.append("built-in check failed")
        if playback_errors(decoded):
            count = decoded.decode_errors
            words.append(f"{count} error{'s' if count != 1 else ''} while playing")
    if copy.integrity in {"damaged", "fail"}:
        words.append("file check failed")
    elif copy.integrity == "repairable":
        faults = []
        if TRUNCATED_FRAME_CODE in copy.repair_codes:
            faults.append("last frame cut short")
        if DURATION_HEADER_CODE in copy.repair_codes:
            faults.append("wrong length in the header")
        defect = " and ".join(faults) or "small file fault"
        words.append(f"{defect}, a repair fixes it without changing the sound")
    if decoded is None:
        words.append("sound not measured")
    return ", ".join(words) or "no errors while playing"


def playback_step(copy: CopyQuality) -> str:
    """Preserve the decoder-error category used to filter past removals."""

    if copy.decoded is not None and copy.decoded.md5_ok is False:
        return "integrity.playback"
    return "integrity.errors" if _UNPLAYABLE < playback_rank(copy) < 0 else "integrity.playback"


def playback_loss(kept: CopyQuality, other: CopyQuality) -> Loss:
    return Loss(
        playback_step(other),
        playback_rank(other),
        playback_rank(kept) if kept.analysed else None,
        playback_detail(other),
        playback_detail(kept),
        kept.key,
    )


def playback_stage() -> Stage:
    return Stage("integrity.playback", playback_rank, describe=playback_detail)


def quality_stages(settings: QualitySettings, context: GroupContext) -> dict[str, list[Stage]]:
    """The stages of each factor, in their fixed order (the factors' order is the setting's)."""

    sensitivity = settings.transcode_sensitivity

    def transcode(copy: CopyQuality) -> Transcode | None:
        return transcode_assessment(copy.header, copy.decoded, sensitivity)

    def truncated(copy: CopyQuality) -> int | None:
        decoded = copy.decoded
        if decoded is None:
            return None
        return 0 if missing_seconds(decoded, copy.duration) > TRUNCATED_SECONDS else 1

    def cut(copy: CopyQuality) -> int | None:
        decoded = copy.decoded
        if decoded is None:
            return None
        longest = context.longest_duration
        shorter = (
            longest is not None
            and copy.duration is not None
            and longest - copy.duration > CUT_OFF_SECONDS
        )
        return 0 if shorter and (decoded.abrupt_end or decoded.abrupt_start) else 1

    def authentic(copy: CopyQuality) -> float | None:
        if not copy.header.lossless:
            return 1_000.0  # lossy copies compare their transcode signs in the bit rate
        found = transcode(copy)
        if found is None:
            return None
        if ends_early(found, context.widest_cutoff):
            return float(found.implied_kbps or 0.0)
        return 1_000.0

    def channels(copy: CopyQuality) -> int | None:
        if copy.header.channels is None:
            return None
        return effective_channels(copy.header, copy.decoded)

    def depth(copy: CopyQuality) -> float | None:
        # What was measured of a copy always counts, whether or not the others were analysed
        # (0.9.10: its channels and bit rate too): a measurement only takes away what the header
        # claims.
        if not copy.header.lossless:
            return 0.0
        bits = effective_bits(copy.header, copy.decoded)
        rate = effective_sample_rate(copy.header, copy.decoded)
        if bits is None or rate is None:
            return None
        return float(bits * rate)

    def padding(copy: CopyQuality) -> int:
        header, decoded = copy.header, copy.decoded
        if not header.lossless or decoded is None:
            return 1
        return 0 if stores_padding(header, decoded) else 1

    def rate_class(copy: CopyQuality) -> int | None:
        if copy.header.lossless:
            return 2
        rate = copy.header.sample_rate
        if rate is None:
            return None
        return 2 if rate >= 44_100 else 1 if rate >= 32_000 else 0

    def lossy_rate(copy: CopyQuality) -> float | None:
        if copy.header.lossless:
            return 0.0
        return counted_kbps(copy, settings, transcode(copy))

    def lossless_rate(copy: CopyQuality) -> int | None:
        header = copy.header
        if not header.lossless:
            return 1
        if not header.bitrate_kbps or not header.bits_per_sample or not header.sample_rate:
            return None
        pcm = header.bits_per_sample * header.sample_rate * (header.channels or 2) / 1000.0
        return 0 if header.bitrate_kbps < pcm * LOW_LOSSLESS_SHARE else 1

    def vbr(copy: CopyQuality) -> int | None:
        if copy.header.lossless or settings.vbr_preference == "off":
            return 0
        mode = copy.header.bitrate_mode
        if mode is None and copy.profile is None:
            return None
        return 1 if mode in {"vbr", "abr"} else 0

    def genuine(copy: CopyQuality) -> int | None:
        if copy.header.lossless:
            return 1
        found = transcode(copy)
        if found is None:
            return None
        return 0 if found.suspected else 1

    def md5(copy: CopyQuality) -> int | None:
        if copy.header.codec != "flac":
            return 1
        if copy.header.md5_present is None:
            return None
        return 1 if copy.header.md5_present else 0

    def quiet(copy: CopyQuality) -> int | None:
        loudness = _decoded(copy, lambda decoded: decoded.loudness_lufs)
        middle = context.median_loudness
        if loudness is None or middle is None:
            return None
        return 0 if loudness < middle - settings.quiet_margin_lu else 1

    def clipped(copy: CopyQuality) -> int | None:
        decoded = copy.decoded
        if decoded is None:
            return None
        return 0 if decoded.clipped_runs_per_minute >= settings.clipping_runs_per_minute else 1

    def describe_rate(copy: CopyQuality) -> str:
        header = copy.header
        if header.lossless:
            return ""
        value = lossy_rate(copy)
        if copy.origin is not None:
            return copy.origin.phrase + ("" if value is None else f" (counts {value:.0f})")
        base = f"{header.bitrate_kbps:.0f} kbps" if header.bitrate_kbps else "unknown"
        words = [CODEC_LABELS.get(header.codec, header.codec), header.bitrate_mode or "", base]
        text = " ".join(word.upper() if word in {"vbr", "cbr", "abr"} else word for word in words)
        return " ".join(text.split()) + ("" if value is None else f" (counts {value:.0f})")

    def describe_transcode(copy: CopyQuality) -> str:
        found = transcode(copy)
        return "" if found is None else found.phrase(copy.header.lossless)

    def describe_integrity(copy: CopyQuality) -> str:
        return {
            "damaged": "a damaged source",
            "fail": "an integrity failure",
            "repairable": "a repairable finding (a cut-short last frame or a wrong length header)",
        }.get(copy.integrity, "no integrity finding")

    def describe_errors(copy: CopyQuality) -> str:
        decoded = copy.decoded
        if decoded is None:
            return ""
        words = []
        if decoded.decode_errors:
            words.append(f"{decoded.decode_errors} decoder error(s)")
        if decoded.decode_warnings:
            words.append(f"{decoded.decode_warnings} non-conformant frame(s)")
        if decoded.md5_ok is False:
            words.append("a FLAC MD5 mismatch")
        return ", ".join(words) or "no decoder error"

    def describe_level(copy: CopyQuality) -> str:
        decoded = copy.decoded
        if decoded is None:
            return ""
        words = []
        if decoded.loudness_lufs is not None:
            words.append(f"{decoded.loudness_lufs:.1f} LUFS")
        if decoded.clipped_runs:
            words.append(f"{decoded.clipped_runs_per_minute:.0f} clipped runs a minute")
        if decoded.dynamic_range_db is not None:
            words.append(f"DR {decoded.dynamic_range_db:.1f}")
        return ", ".join(words)

    def describe_completeness(copy: CopyQuality) -> str:
        decoded = copy.decoded
        if decoded is None:
            return ""
        words = []
        missing = missing_seconds(decoded, copy.duration)
        if missing > TRUNCATED_SECONDS:
            words.append(f"{missing:.1f} s of audio missing")
        if cut(copy) == 0:
            words.append("cut off" if decoded.abrupt_end else "cut in")
        if decoded.dropouts:
            words.append(f"{decoded.dropouts} dropout(s)")
        if decoded.silent_gaps:
            words.append(f"{decoded.silent_gaps} silent gap(s)")
        return ", ".join(words) or "complete"

    def describe_resolution(copy: CopyQuality) -> str:
        decoded = copy.decoded
        header = copy.header
        count = effective_channels(header, decoded)
        if not header.lossless:
            rate = f"{header.sample_rate / 1000:g} kHz" if header.sample_rate else ""
            return ", ".join(part for part in ("mono" if count == 1 else "", rate) if part)
        bits = effective_bits(header, decoded)
        rate_value = effective_sample_rate(header, decoded)
        return f"{bits or '?'}-bit/{(rate_value or 0) / 1000:g} kHz" + (
            " mono" if count == 1 else ""
        )

    def describe_padding(copy: CopyQuality) -> str:
        header = copy.header
        if padding(copy):
            return describe_resolution(copy)
        stored = f"{header.bits_per_sample or '?'}-bit/{(header.sample_rate or 0) / 1000:g} kHz"
        bits = effective_bits(header, copy.decoded)
        rate = effective_sample_rate(header, copy.decoded)
        return f"{bits or '?'}-bit/{(rate or 0) / 1000:g} kHz audio in a {stored} file"

    def describe_encoding(copy: CopyQuality) -> str:
        header = copy.header
        words = [header.bitrate_mode.upper() if header.bitrate_mode else "", header.encoder or ""]
        if header.encoder_settings:
            words.append(header.encoder_settings)
        return " ".join(word for word in words if word) or "unknown encoder"

    def describe_fingerprint(copy: CopyQuality) -> str:
        if copy.fingerprint_ber is None:
            return ""
        return f"{copy.fingerprint_ber * 100:.0f} % of fingerprint bits differ"

    def verdict(copy: CopyQuality) -> int:
        # 0.8.36 part DQ: a repairable copy clearly better than the clean ones counts as it will
        # be once repaired.
        if copy.key in context.repaired:
            return _DETAILED_INTEGRITY["pass"]
        return _DETAILED_INTEGRITY.get(copy.integrity, 3)

    return {
        "integrity": [
            playback_stage(),
            Stage("integrity.verdict", verdict, describe=describe_integrity),
            Stage(
                "integrity.errors",
                lambda copy: _decoded(copy, error_score),
                describe=describe_errors,
            ),
        ],
        "completeness": [
            Stage("completeness.truncated", truncated, describe=describe_completeness),
            Stage("completeness.cut", cut, describe=describe_completeness),
            Stage(
                "completeness.dropouts",
                lambda copy: _decoded(copy, lambda decoded: -decoded.dropouts),
                describe=describe_completeness,
            ),
            Stage(
                "completeness.gaps",
                lambda copy: _decoded(copy, lambda decoded: -decoded.silent_gaps),
                describe=describe_completeness,
            ),
        ],
        "authenticity": [
            Stage(
                "authenticity",
                authentic,
                band=settings.bitrate_band_percent / 100.0,
                describe=describe_transcode,
            )
        ],
        "resolution": [
            Stage("resolution.channels", channels, describe=describe_resolution),
            Stage("resolution.depth", depth, describe=describe_resolution),
            Stage("resolution.padding", padding, describe=describe_padding),
            Stage("resolution.sample_rate", rate_class, describe=describe_resolution),
        ],
        "bitrate": [
            Stage(
                "bitrate.lossy",
                lossy_rate,
                band=settings.bitrate_band_percent / 100.0,
                describe=describe_rate,
            ),
            Stage(
                "bitrate.lossless",
                lossless_rate,
                describe=lambda copy: (
                    f"{copy.header.bitrate_kbps:.0f} kbps" if copy.header.bitrate_kbps else ""
                ),
            ),
        ],
        "encoding": [
            Stage("encoding.vbr", vbr, describe=describe_encoding),
            Stage(
                "encoding.encoder",
                lambda copy: encoder_tier(copy.header) if copy.profile is not None else None,
                describe=describe_encoding,
            ),
            Stage("encoding.genuine", genuine, describe=describe_transcode),
            Stage("encoding.md5", md5, describe=lambda _copy: ""),
        ],
        "level": [
            Stage("level.quiet", quiet, describe=describe_level),
            Stage("level.clipping", clipped, describe=describe_level),
            Stage(
                "level.dynamic_range",
                lambda copy: _decoded(copy, lambda decoded: decoded.dynamic_range_db),
                absolute=settings.dynamic_range_margin_db,
                describe=describe_level,
            ),
            Stage(
                "level.dc_offset",
                lambda copy: _decoded(
                    copy,
                    lambda decoded: (
                        0
                        if decoded.dc_offset is not None and decoded.dc_offset > DC_OFFSET_LIMIT
                        else 1
                    ),
                ),
                describe=lambda copy: (
                    _decoded(copy, lambda decoded: f"DC offset {decoded.dc_offset or 0:.3f}") or ""
                ),
            ),
        ],
        "fingerprint": [
            Stage(
                "fingerprint",
                lambda copy: None if copy.fingerprint_ber is None else -copy.fingerprint_ber,
                absolute=FINGERPRINT_BAND,
                describe=describe_fingerprint,
            )
        ],
    }


def drm_stage() -> Stage:
    return Stage(
        "drm",
        lambda copy: 0 if copy.header.drm else 1,
        describe=lambda copy: "DRM-protected" if copy.header.drm else "not protected",
    )


def repair_stage() -> Stage:
    """0.8.36 part DQ: after every quality factor tied, the copy that needs no lossless repair."""

    return Stage(
        "integrity.repair",
        lambda copy: 0 if copy.integrity == "repairable" else 1,
        describe=lambda copy: (
            "a repairable finding (a cut-short last frame or a wrong length header)"
            if copy.integrity == "repairable"
            else "no repairable finding"
        ),
    )


def own_source_stage(context: GroupContext) -> Stage:
    """Before everything else: a file never beats the file it was made from."""

    return Stage(
        "origin.source",
        lambda copy: 0 if copy.key in context.with_own_source else 1,
        describe=describe_origin,
    )


def sound_stage() -> Stage:
    """Right after that: a copy whose sound was changed never beats one with its own sound."""

    return Stage(
        "origin.sound",
        lambda copy: 2 if copy.sound is None else copy.sound.rank,
        describe=lambda copy: (
            copy.sound.phrase
            if copy.sound is not None and copy.sound.changed
            else "the original's sound"
        ),
    )


def original_stage() -> Stage:
    """At the same effective bit rate, the file that was not made from another one."""

    return Stage(
        "origin.original",
        lambda copy: 0 if copy.origin is not None else 1,
        describe=describe_origin,
    )


def describe_origin(copy: CopyQuality) -> str:
    return "an original file" if copy.origin is None else copy.origin.phrase


def stores_padding(header: HeaderFacts, decoded: DecodedFacts) -> bool:
    """Whether a lossless file stores more than its audio holds: zeros in the low bits, or a
    sample rate its audio does not use."""

    bits = header.bits_per_sample
    used = decoded.effective_bits
    if bits is not None and used and used <= bits - 4:
        return True
    return effective_sample_rate(header, decoded) != header.sample_rate


def ordered_stages(
    settings: QualitySettings, context: GroupContext, *, format_stages: Sequence[Stage] = ()
) -> list[Stage]:
    """The quality stages in the order of ``duplicate_copies_quality_factors``; 0.8.36 part DQ:
    under ``repair_better_copy`` the repair stage after them. With a copy that was made from a
    lossy file, its own source first, and after the bit rate the original file. With one whose
    sound was changed (0.9.11), the ones with their own sound before every quality stage."""

    stages = quality_stages(settings, context)
    # Damage cannot be reordered or turned off with the optional quality factors.
    ordered = [stages["integrity"].pop(0), *format_stages]
    if context.with_own_source:
        ordered.append(own_source_stage(context))
    if context.changed_sound:
        ordered.append(sound_stage())
    for factor in settings.factors:
        ordered.extend(stages.get(factor, ()))
        if factor == "bitrate" and context.made_from_lossy:
            ordered.append(original_stage())
    if context.made_from_lossy and "bitrate" not in settings.factors:
        ordered.append(original_stage())
    if settings.repairs_better_copies:
        ordered.append(repair_stage())
    return ordered


def factor_of(stage: str) -> str:
    return stage.split(".", 1)[0]


def stage_label(stage: str | None) -> str:
    if not stage:
        return ""
    return STAGE_LABELS.get(stage, FACTOR_LABELS.get(stage, stage))


def loss_sentence(loss: Loss, better: str = "the kept copy") -> str:
    """Why one copy lost, in words: "it has 3 decoder error(s) where the kept copy has no
    decoder error". ``better``: the copy that was better there."""

    if loss.stage in {"integrity.errors", "integrity.playback"} and loss.best is None:
        return f"check the sound first ({loss.best_detail}, this copy has {loss.detail})"
    if loss.stage == "integrity.playback":
        return f"{better} ({loss.best_detail}) ranks above this copy ({loss.detail})"
    if loss.stage == "origin.source":
        return "this copy was made from the kept copy"
    if loss.stage == "origin.original":
        return (
            f"the kept copy is as good and wasn't made from another file (this copy: {loss.detail})"
        )
    if loss.stage == "origin.sound":
        return f"the kept copy has its own sound (this copy: {loss.detail})"
    label = stage_label(loss.stage)
    kept = loss.best_detail if loss.best_detail and loss.best_detail != label else ""
    if loss.detail and loss.detail != loss.best_detail:
        if kept:
            return f"{better} has {label} ({kept}; this copy: {loss.detail})"
        return f"{better} has {label} (this copy: {loss.detail})"
    return f"{better} has {label}"


def rounded(value: float | None, digits: int = 1) -> float | None:
    return None if value is None or math.isnan(value) else round(value, digits)


__all__ = [
    "ANALYSIS_VERSION",
    "BITRATE_LADDER_KBPS",
    "CODEC_LABELS",
    "DEFAULT_CODEC_EQUIVALENCE",
    "FACTOR_LABELS",
    "LOSSLESS_CODECS",
    "QUALITY_FACTORS",
    "QUALITY_MODELS",
    "REPAIRABLE_RANKINGS",
    "REPAIR_REASON_LABELS",
    "REPAIR_STEPS_RANGE",
    "STAGE_LABELS",
    "TRANSCODE_SENSITIVITIES",
    "VBR_PREFERENCES",
    "CopyQuality",
    "DecodedFacts",
    "Elimination",
    "GroupContext",
    "HeaderFacts",
    "Loss",
    "LossyOrigin",
    "QualityProfile",
    "QualitySettings",
    "RepairableRanking",
    "Stage",
    "Transcode",
    "drm_stage",
    "effective_bits",
    "effective_channels",
    "effective_sample_rate",
    "eliminate",
    "encoder_tier",
    "equivalent_kbps",
    "expected_mp3_lowpass",
    "factor_of",
    "full_order",
    "group_context",
    "implied_kbps",
    "ladder_step",
    "loss_sentence",
    "merged_header",
    "ordered_stages",
    "pairwise",
    "quality_stages",
    "repair_reasons",
    "repair_stage",
    "source_header",
    "stage_label",
    "stores_padding",
    "summary",
    "transcode_assessment",
    "validate_codec_equivalence",
    "validate_factors",
    "with_own_source",
]
