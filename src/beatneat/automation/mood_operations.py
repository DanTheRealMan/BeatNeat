"""Measure and authorize exact, empty-only local mood tags."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from mutagen import MutagenError

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.source_revision import (
    Revision,
    SourceChangedError,
    SourceRead,
    require_unchanged,
)
from beatneat.audio import tag_preservation
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.measurement_windows import DECODER_NOTE, DecoderWindow
from beatneat.audio.mood_calibration import MOOD_CONFIDENCE_BAR
from beatneat.audio.mood_detector import (
    CalibratedMoodDetector,
    installed_mood_model_root,
    load_calibrated_mood_detector,
)
from beatneat.audio.mood_profile import MOOD_PROFILE
from beatneat.audio.mood_signal import (
    ADDON_REQUIRED,
    MODEL_REVISION,
    MOOD_DECODER_UNAVAILABLE,
    WINDOW_SECONDS,
    MoodDecoderUnavailable,
    MoodNoAudioStream,
    decode_window,
    mood_addon_available,
)
from beatneat.audio.musical_tags import mood_tag_is_empty, read_musical_tags
from beatneat.audio.quality_analysis import resolve_ffmpeg
from beatneat.automation.tempo_key_operations import TempoKeyOperations
from beatneat.config import UserSettings
from beatneat.db.mood_observations import MoodObservations
from beatneat.db.repositories import InventoryRecord
from beatneat.db.tempo_key_batch_repository import measurement_failure_reason
from beatneat.domain.mood_measurements import MoodReading
from beatneat.domain.musical_tag_values import MOODS, MusicalTagValues
from beatneat.media_reads import read_slot


def _metrics(total: int, accepted: int, correct: int) -> dict[str, int | float]:
    return {
        "held_out": total,
        "accepted": accepted,
        "correct": correct,
        "accuracy": correct / accepted,
        "coverage": accepted / total,
    }


@dataclass(frozen=True, slots=True)
class MoodProfile:
    name: str

    def evidence(self) -> dict[str, object]:
        return {
            "corpus": "DEAM",
            "summary": (
                "83% accurate on the 59 of 201 test tracks that received a mood suggestion. "
                "Energy matched 134 of 142 suggestions. Feel matched 26 of 26 on its "
                "smaller, overlap-screened test set."
            ),
            "profile": self.name,
            "model_revision": MODEL_REVISION,
            "labels": list(MOODS),
            "confidence_bar": MOOD_CONFIDENCE_BAR,
            **_metrics(201, 59, 49),
            "energy": {"source": "CLAP", **_metrics(201, 142, 134)},
            "valence": {"source": "emoMusic and MusiCNN", **_metrics(87, 26, 26)},
            "mood": {
                "source": "Essentia MTG-Jamendo and five binary mood models",
                "2013_fma": _metrics(104, 35, 31),
                "2014_excluding_2013_artists": _metrics(87, 16, 11),
            },
        }


def mood_profile() -> MoodProfile:
    return MoodProfile(MOOD_PROFILE)


def mood_tool_name() -> str:
    return "Mood"


def require_mood_enabled() -> None:
    if not mood_addon_available():
        raise ValueError(ADDON_REQUIRED)


def mood_model_folder(settings: UserSettings) -> Path:
    if not settings.mood_model_directory:
        return installed_mood_model_root() / "clap"
    folder = Path(settings.mood_model_directory).expanduser()
    if not folder.is_absolute() or ".." in folder.parts or folder.drive.startswith("\\\\"):
        raise ValueError("Choose an absolute local folder for the mood model in Settings.")
    return folder


class MoodTagReadError(ValueError):
    """The existing tags could not be read safely."""


def current_mood(path: Path) -> dict[str, list[str]]:
    try:
        snapshot = tag_preservation.capture(path)
    except (ID3WriteError, MutagenError, OSError) as error:
        raise MoodTagReadError("The existing mood tag could not be read safely.") from error
    values = list(read_musical_tags(path, snapshot, include_mood=True).get("mood", ()))
    if not mood_tag_is_empty(snapshot) and not any(value.strip() for value in values):
        values.append("Unreadable mood tag")
    return {"mood": values} if values else {}


def mood_runtime(settings: UserSettings) -> tuple[str, tuple[Path, Path]]:
    """FFmpeg and the two model folders (CLAP, Essentia) a measurement loads, without loading
    them (0.8.64: each mood worker process loads its own)."""

    executable = resolve_ffmpeg(settings.ffmpeg_executable)
    if executable is None:
        raise ValueError(MOOD_DECODER_UNAVAILABLE)
    return executable, (mood_model_folder(settings), installed_mood_model_root() / "essentia")


def load_mood(settings: UserSettings) -> tuple[CalibratedMoodDetector, str]:
    executable, models = mood_runtime(settings)
    return load_calibrated_mood_detector(*models), executable


@dataclass(frozen=True, slots=True)
class MeasuredMood:
    report: dict[str, Any]
    reading: MoodReading | None = None
    source: SourceIdentity | None = None
    decoder_windows: tuple[DecoderWindow, ...] = ()
    revision: Revision | None = None


@read_slot()
def measure_mood(
    source: SourceIdentity | SourceRead,
    *,
    current: dict[str, list[str]],
    duration: float | None,
    detector: CalibratedMoodDetector,
    executable: str,
    is_cancelled: Callable[[], bool] | None = None,
) -> MeasuredMood:
    comparison: dict[str, object] = {"current": current, "proposed": {}}
    result: dict[str, Any] = {
        "path": str(source.path),
        "status": "unavailable",
        "tag_comparison": comparison,
    }
    occupied = any(value.strip() for value in current.get("mood", ()))
    if duration is None or not math.isfinite(duration) or duration < WINDOW_SECONDS:
        return MeasuredMood(
            result | {"status": "existing_mood" if occupied else "too_short_or_unknown"}
        )
    failure_kind = None
    places: list[DecoderWindow] = []
    try:
        pcm = decode_window(
            source.path,
            ffmpeg=executable,
            start=(duration - WINDOW_SECONDS) / 2,
            is_cancelled=is_cancelled,
            raise_for_no_audio=True,
            duration=duration,
            evidence=places,
        )
    except MoodNoAudioStream:
        pcm = None
        failure_kind = "no_audio"
    except MoodDecoderUnavailable as error:
        return MeasuredMood(result | {"reason": str(error)})
    if is_cancelled is not None and is_cancelled():
        return MeasuredMood(result | {"status": "cancelled"})
    if places:
        result["decoder_windows"] = [asdict(place) for place in places]
    if pcm is None:
        failure = {
            "status": "decode_failed",
            "reason": measurement_failure_reason("decode_failed", failure_kind),
        }
        if failure_kind is not None:
            failure["failure_kind"] = failure_kind
        return MeasuredMood(result | failure, decoder_windows=tuple(places))
    reading = detector.estimate(pcm)
    if is_cancelled is not None and is_cancelled():
        return MeasuredMood(result | {"status": "cancelled"})
    if isinstance(source, SourceRead):
        # Batch mood needs a full digest for durable Review. The guarded read supplied it
        # before decoding, so only the file's revision needs to be checked here.
        try:
            require_unchanged(source)
        except SourceChangedError:
            return MeasuredMood(result | {"status": "source_changed"})
        identity = SourceIdentity(
            source.path, source.size_bytes, source.modified_time_ns, source.sha256
        )
    else:
        if capture_source_identity(source.path) != source:
            return MeasuredMood(result | {"status": "source_changed"})
        identity = source
    comparison["source_identity"] = {
        "size_bytes": identity.size_bytes,
        "modified_time_ns": identity.modified_time_ns,
        "sha256_hex": identity.sha256_hex,
    }
    if occupied:
        status = "existing_mood"
    elif reading.mood is not None:
        comparison["proposed"] = {"mood": reading.mood}
        status = "measured"
    else:
        status = "abstained"
    report = result | {"status": status, **asdict(reading)}
    if any(place.skipped for place in places):
        report["decoder_note"] = DECODER_NOTE
    if (
        reading.energy.raw is None
        and reading.valence.raw is None
        and reading.mood_confidence is None
    ):
        return MeasuredMood(report, decoder_windows=tuple(places))
    return MeasuredMood(report, reading, identity, tuple(places))


class MoodOperations(TempoKeyOperations):
    """Use the same exact confirmation and recovery checks as other musical writes."""

    _preview_provider = "mood-tag-preview"
    _label = "mood"
    _stale = "Preview mood again to get an exact confirmation for this file."

    @staticmethod
    def _policies(settings: UserSettings) -> list[str]:
        require_mood_enabled()
        profile = mood_profile()
        return [str(mood_model_folder(settings)), settings.ffmpeg_executable, profile.name]

    _current_tags = staticmethod(current_mood)

    def _owns_values(self, values: MusicalTagValues) -> bool:
        return values.mood is not None

    def _measure(
        self, record: InventoryRecord, source: SourceIdentity, settings: UserSettings
    ) -> dict[str, Any]:
        require_mood_enabled()
        profile = mood_profile()
        current = current_mood(record.path)
        detector, executable = load_mood(settings)
        measured = measure_mood(
            source,
            current=current,
            duration=record.duration_seconds,
            detector=detector,
            executable=executable,
        )
        report = measured.report
        if report["status"] == "source_changed":
            raise ValueError("The audio file changed during measurement. Measure it again.")
        if measured.reading is not None:
            with self.service.session_factory.begin() as session:
                observation = MoodObservations(session).save(
                    record.id, source, profile=profile.name, reading=measured.reading
                )
            report = report | {"track_id": record.id, "review_id": observation.review_id}
        return report | {"evaluation": profile.evidence()}
