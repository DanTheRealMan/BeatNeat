"""Count, measure and bind exact Audio leveling changes."""

from __future__ import annotations

import math
import os
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from contextlib import suppress
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from mutagen import MutagenError
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import Select, false, func, or_, select
from sqlalchemy.sql.elements import ColumnElement

from beatneat.application.companion_files import path_present
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_file_identity,
    checked_source_status,
)
from beatneat.application.mutation_plan import PathIdentity, keep_artist_list_version
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.write_readiness import (
    damaged_source_refusal,
    media_write_refusal,
    planned_path_refusal,
    record_integrity,
)
from beatneat.audio.aac_global_gain import (
    AAC_GAIN_STEP_DB,
    AAC_SUFFIXES,
    AacGainCancelled,
    AacGainError,
    survey_aac_gain,
)
from beatneat.audio.format_conversion_codec import (
    plan_gain_conversion_audio,
    probe_conversion_source,
)
from beatneat.audio.format_conversion_tags import read_conversion_tags
from beatneat.audio.lossless_codec import FfmpegCodec, LosslessCodecError
from beatneat.audio.loudness import LoudnessMeasurement, combine_loudness, measure_loudness
from beatneat.audio.loudness_tags import read_loudness_tags, replaygain_write_format
from beatneat.audio.media import inspect_media, is_hidden_or_staging_name, is_library_media_path
from beatneat.audio.mp3_frame_gain import (
    MP3_GAIN_STEP_DB,
    Mp3FrameGainError,
    plan_mp3_frame_gain,
)
from beatneat.audio.quality_analysis import AnalysisCancelled
from beatneat.audio.wavpack_media import wavpack_path_change_refusal
from beatneat.automation.format_conversion_operations import ConversionScope
from beatneat.automation.loudness_operations import (
    _album_directory,
    _complete_album,
    _directory_media,
    _group_key,
    _membership,
)
from beatneat.config import UserSettings
from beatneat.db.audio_leveling_repository import AudioLevelingStore
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.audio_leveling import (
    AacGainChoice,
    GainMethod,
    LevelingGain,
    LevelingMethod,
    LevelingMode,
    LevelingOptions,
    LevelingTarget,
    PhysicalBothMode,
    plan_leveling_gain,
)
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

LEVELING_MEASURE: Final = "library.leveling.measure"
LEVELING_EXECUTE: Final = "library.leveling.execute"
MAX_LEVELING_TRACKS: Final = 20_000
_MAX_ALBUM_TRACKS: Final = 256
_LOSSLESS_NOTICE: Final = (
    "Lossless gain changes MP3 and AAC-LC audio in 1.5 dB steps and proves each change by "
    "decoding. HE-AAC and any AAC file that can't be checked exactly get playback tags only."
)
_AAC_TAGS_NOTICE: Final = (
    "Lossless gain changes MP3 audio in 1.5 dB steps. AAC files get playback tags only, as "
    "the AAC files with lossless gain setting chooses."
)
_AAC_SETTING_TAGS: Final = (
    "Tags only, because the AAC files with lossless gain setting is Tags only."
)
_ALBUM_KEEPS_BALANCE: Final = (
    "Tags only: another track in this album can't take lossless gain, so the album keeps its "
    "balance."
)
_TARGETS: Final = {
    "flac": ConversionTarget.FLAC,
    "alac": ConversionTarget.ALAC,
    "mp3": ConversionTarget.MP3,
    "aac": ConversionTarget.AAC,
    "opus": ConversionTarget.OPUS,
    "vorbis": ConversionTarget.OGG_VORBIS,
}
type AlbumKey = tuple[str, tuple[str, str]]


class LevelingScope(ConversionScope):
    """Exact selected files, or a queried album, folder or library scope."""


class LevelingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: LevelingScope
    method: LevelingMethod | None = None
    mode: LevelingMode | None = None
    target_lufs: LevelingTarget | None = None
    missing_only: bool | None = None
    allow_lossy_reencode: bool | None = None

    def options(
        self,
        settings: UserSettings,
        *,
        physical_both: PhysicalBothMode | None = None,
        aac_gain: AacGainChoice | None = None,
    ) -> LevelingOptions:
        return LevelingOptions(
            method=self.method or LevelingMethod(settings.audio_leveling_method),
            mode=self.mode or LevelingMode(settings.audio_leveling_mode),
            target_lufs=self.target_lufs or settings.audio_leveling_target_lufs,
            missing_only=(
                settings.audio_leveling_missing_only
                if self.missing_only is None
                else self.missing_only
            ),
            allow_lossy_reencode=(
                settings.audio_leveling_allow_lossy_reencode
                if self.allow_lossy_reencode is None
                else self.allow_lossy_reencode
            ),
            physical_both=physical_both or PhysicalBothMode(settings.audio_leveling_physical_both),
            aac_gain=aac_gain or AacGainChoice(settings.audio_leveling_aac_gain),
        )


class AacHeadroom(BaseModel):
    """How many gain steps every frame of a checked AAC-LC file follows, up and down."""

    model_config = ConfigDict(frozen=True)

    up: int
    down: int
    frames: int


class MeasuredLevel(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: Path
    album_key: AlbumKey | None = None
    status: Literal["measured", "blocked", "skipped"] = "blocked"
    reason: str | None = None
    identity: PathIdentity | None = None
    loudness: LoudnessMeasurement | None = None
    reencode_target: ConversionTarget | None = None
    source_audio: ConversionSourceAudio | None = None
    existing_tags: tuple[str, ...] = ()
    native_r128: bool = False
    # The lossless gain method: an AAC-LC file every frame of which was checked, or the plain
    # reason a file in its scope gets playback tags only.
    aac: AacHeadroom | None = None
    tags_only: str | None = None


class LevelingItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: Path
    target: Path | None = None
    status: Literal["ready", "blocked", "skipped"] = "blocked"
    reason: str | None = None
    identity: PathIdentity | None = None
    track_gain_db: float | None = None
    album_gain_db: float | None = None
    applied_gain_db: float | None = None
    true_peak_dbtp: float | None = None
    track_peak: float | None = None
    album_peak: float | None = None
    album_membership: str | None = None
    album_key: AlbumKey | None = None
    audio: ConversionSourceAudio | None = None
    reencode_target: ConversionTarget | None = None
    mp3_steps: int | None = None
    aac_steps: int | None = None
    gain_method: GainMethod | None = None
    native_r128: bool = False
    existing_tags: tuple[str, ...] = ()
    warning: str | None = None


class BoundLeveling(BaseModel):
    model_config = ConfigDict(frozen=True)

    options: LevelingOptions
    items: tuple[LevelingItem, ...]
    recovery_root: Path
    ffmpeg: str
    fpcalc: str
    keep_artist_list_version: bool = Field(default=False, strict=True)


_OPTIONS = TypeAdapter(LevelingOptions)


class AudioLevelingOperations:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.store = AudioLevelingStore(self.sessions)

    def plan(self, request: LevelingRequest) -> dict[str, Any]:
        settings = self.service._settings()
        options = request.options(settings)
        return self._count(request.scope, settings, options.method, options.aac_gain)

    def _count(
        self,
        scope: LevelingScope,
        settings: UserSettings,
        method: LevelingMethod,
        aac_gain: AacGainChoice,
    ) -> dict[str, Any]:
        query = self._scope(scope, settings).with_only_columns(
            InventoryRecordModel.path, InventoryRecordModel.filename
        )
        total = possible = 0
        with self.sessions() as session:
            for path, name in session.execute(query.execution_options(yield_per=4000)):
                if is_hidden_or_staging_name(name) or not is_library_media_path(path):
                    continue
                total += 1
                possible += _supports_method(Path(path), method)
        return {"total": total, "potential_count": possible, "notice": _notice(method, aac_gain)}

    def measure(self, request: LevelingRequest, controls: Any) -> dict[str, Any]:
        settings = self.service._settings()
        retained_both = controls.arguments.get("_physical_both")
        retained_aac = controls.arguments.get("_aac_gain")
        options = request.options(
            settings,
            physical_both=PhysicalBothMode(retained_both) if retained_both else None,
            aac_gain=AacGainChoice(retained_aac) if retained_aac else None,
        )
        count = self._count(request.scope, settings, options.method, options.aac_gain)
        total, possible = int(count["total"]), int(count["potential_count"])
        if possible > MAX_LEVELING_TRACKS:
            raise ValueError(
                f"Narrow the scope to at most {MAX_LEVELING_TRACKS:,} tracks for leveling."
            )
        ffmpeg_codec = FfmpegCodec(executable=settings.ffmpeg_executable)
        executable = ffmpeg_codec.availability().ffmpeg if possible else None
        if possible and executable is None:
            raise ValueError("Choose working FFmpeg and FFprobe executables in Settings.")
        run_id = str(controls.run_id)
        retained = self.store.measurements(run_id)
        completed = measured = 0
        stopped = False
        keys: list[str] = []
        if executable is not None:
            for row in self._eligible_rows(request.scope, settings, options):
                if controls.should_stop():
                    stopped = True
                    break
                key = row.normalized_path
                if key in retained:
                    result = MeasuredLevel.model_validate_json(retained[key])
                else:
                    try:
                        result = _measure_one(
                            row, options, ffmpeg_codec, executable, settings, controls
                        )
                    except AnalysisCancelled:
                        stopped = True
                        break
                    if controls.should_stop():
                        stopped = True
                        break
                    self.store.save_measurement(run_id, key, result.model_dump_json())
                keys.append(key)
                completed += 1
                measured += result.status == "measured"
                controls.position_progress(total - possible + completed, total, row.path)
        if not stopped:
            controls.position_progress(total, total)
        return {
            "total": total,
            "potential_count": possible,
            "measured": measured,
            "completed_count": completed,
            "stopped": stopped,
            "source_keys": keys,
            "options": asdict(options),
            "ffmpeg": executable or settings.ffmpeg_executable,
            "fpcalc": settings.fingerprint_executable,
            "notice": count["notice"],
        }

    def preview(self, measurement_run_id: str) -> dict[str, Any]:
        run = self.service.get_operation_run(measurement_run_id, items_limit=0)
        result = run.get("result")
        if (
            run.get("operation") != LEVELING_MEASURE
            or run.get("status") != "completed"
            or not isinstance(result, dict)
            or result.get("stopped") is True
        ):
            raise ValueError("Finish measuring the leveling scope before previewing changes.")
        options = _OPTIONS.validate_python(result["options"])
        documents = self.store.measurements(measurement_run_id)
        measured = [
            MeasuredLevel.model_validate_json(documents[key])
            for key in result["source_keys"]
            if key in documents
        ]
        if len(measured) != len(result["source_keys"]):
            raise ValueError("The measurements are unavailable. Measure the scope again.")
        settings = self.service._settings()
        options = _preview_choices(options, settings, measured)
        recovery = _recovery_root(settings)
        albums = self._album_results(measured, options) if options.uses_album_gain else {}
        tags_only = _tags_only_reasons(measured, options, albums)
        items = [
            _preview_one(
                row,
                options,
                albums.get(row.album_key) if row.album_key else None,
                settings,
                tags_only=tags_only.get(index),
            )
            for index, row in enumerate(measured)
        ]
        targets = Counter(
            normalize_path(item.target)
            for item in items
            if item.target is not None and item.status == "ready"
        )
        items = [
            item.model_copy(
                update={"status": "blocked", "reason": "More than one track uses this destination."}
            )
            if item.target is not None and targets[normalize_path(item.target)] > 1
            else item
            for item in items
        ]
        if options.method is not LevelingMethod.TAGS and options.uses_album_gain:
            items = _hold_incomplete_physical_albums(items)
        ready = tuple(item for item in items if item.status == "ready")
        confirmation = None
        if ready:
            if recovery is None:
                raise ValueError("Choose a managed recovery folder before previewing audio writes.")
            assessment = self.service._recovery_capacity(
                recovery,
                planned_file_count=len(ready),
                planned_bytes=sum(item.identity.size_bytes for item in ready if item.identity),
                reserve=False,
            )
            self.service._require_recovery_capacity(assessment)
            keep_version = any(keep_artist_list_version(item.source, settings) for item in ready)
            confirmation = self.store.retain_plan(
                BoundLeveling(
                    options=options,
                    items=ready,
                    recovery_root=recovery,
                    ffmpeg=str(result["ffmpeg"]),
                    fpcalc=str(result["fpcalc"]),
                    keep_artist_list_version=keep_version,
                ).model_dump_json(exclude=None if keep_version else {"keep_artist_list_version"})
            )
        return {
            "total": int(result["total"]),
            "ready_count": len(ready),
            "confirmation_id": confirmation,
            "items": [
                item.model_dump(
                    mode="json",
                    exclude={"identity", "audio", "album_membership", "existing_tags"},
                )
                for item in items
            ],
            "notice": _notice(options.method, options.aac_gain),
        }

    def arguments_for_measurement(self, request: LevelingRequest) -> dict[str, object]:
        options = request.options(self.service._settings())
        return {
            "request": {
                "scope": request.scope.model_dump(mode="json"),
                **{
                    name: value
                    for name, value in asdict(options).items()
                    if name not in {"physical_both", "aac_gain"}
                },
            },
            "_physical_both": options.physical_both.value,
            "_aac_gain": options.aac_gain.value,
        }

    def arguments_for_submit(self, confirmation_id: str) -> dict[str, object]:
        binding = BoundLeveling.model_validate_json(self.store.load_plan(confirmation_id))
        return {
            "confirmation_id": confirmation_id,
            "paths": [str(item.source) for item in binding.items],
        }

    def _scope(self, scope: LevelingScope, settings: UserSettings) -> Select[InventoryRecordModel]:
        model = InventoryRecordModel
        roots = self.roots(settings)
        query = select(model).where(model.status != "unavailable").order_by(model.normalized_path)
        if not roots:
            return query.where(false())
        root_ranges = [_under(model, normalize_path(root)) for root in roots]
        query = query.where(or_(*root_ranges))
        if scope.paths is not None:
            keys = {_absolute_key(path, roots) for path in scope.paths}
            query = query.where(model.normalized_path.in_(keys))
        elif scope.folder is not None:
            query = query.where(_under(model, _absolute_key(scope.folder, roots)))
        elif scope.album is not None:
            query = query.where(func.lower(model.album) == scope.album.lower())
            if scope.album_artist is not None:
                query = query.where(
                    func.lower(func.coalesce(model.album_artist, model.artist))
                    == scope.album_artist.lower()
                )
        if scope.suffixes:
            filename = func.lower(model.filename)
            query = query.where(
                or_(
                    *(
                        filename.endswith(f".{suffix.lstrip('.').casefold()}", autoescape=True)
                        for suffix in scope.suffixes
                    )
                )
            )
        return query

    def roots(self, settings: UserSettings) -> tuple[Path, ...]:
        with self.sessions() as session:
            return available_mutation_roots(RootRepository(session).list_roots(), settings)

    def _eligible_rows(
        self, scope: LevelingScope, settings: UserSettings, options: LevelingOptions
    ) -> Iterable[InventoryRecordModel]:
        query = self._scope(scope, settings)
        if options.method is LevelingMethod.MP3:
            filename = func.lower(InventoryRecordModel.filename)
            query = query.where(
                or_(*(filename.endswith(suffix) for suffix in sorted(_LOSSLESS_SUFFIXES)))
            )
        # Release the read snapshot before each measurement checkpoint writes to SQLite.
        with self.sessions() as session:
            rows = [
                row
                for row in session.scalars(query.execution_options(yield_per=1000))
                if not is_hidden_or_staging_name(row.filename)
                and is_library_media_path(row.path)
                and _supports_method(Path(row.path), options.method)
            ]
        if len(rows) > MAX_LEVELING_TRACKS:
            raise ValueError("The counted leveling scope grew. Count the scope again.")
        return rows

    def _album_results(
        self, measures: Sequence[MeasuredLevel], options: LevelingOptions
    ) -> dict[AlbumKey, tuple[LevelingGain, LoudnessMeasurement, str]]:
        groups: dict[AlbumKey, list[MeasuredLevel]] = defaultdict(list)
        for row in measures:
            if row.album_key is not None:
                groups[row.album_key].append(row)
        results = {}
        for key, members in groups.items():
            measurements = [row.loudness for row in members if row.loudness is not None]
            if len(measurements) != len(members):
                continue
            signature = self._verified_album(key, members)
            if signature is None:
                continue
            combined = combine_loudness(measurements)
            try:
                gain = _gain(options, combined)
            except ValueError:
                continue
            results[key] = gain, combined, signature
        return results

    def _verified_album(
        self, key: AlbumKey, members: Sequence[MeasuredLevel | LevelingItem]
    ) -> str | None:
        model = InventoryRecordModel
        query = select(model).where(_under(model, key[0]), model.status != "unavailable")
        with self.sessions() as session:
            local = [
                record
                for record in session.scalars(query.execution_options(yield_per=256))
                if normalize_path(_album_directory(record.path)) == key[0]
            ]
        group = [record for record in local if _group_key(record) == key]
        if not 2 <= len(group) <= _MAX_ALBUM_TRACKS or not _complete_album(group):
            return None
        if {row.normalized_path for row in group} != {
            normalize_path(row.source) for row in members
        }:
            return None
        try:
            live = _directory_media(Path(key[0]))
        except (OSError, ValueError):
            return None
        if not live <= {row.normalized_path for row in local}:
            return None
        return _membership(group)


def _notice(method: LevelingMethod, aac_gain: AacGainChoice) -> str | None:
    if method is not LevelingMethod.MP3:
        return None
    return _LOSSLESS_NOTICE if aac_gain is AacGainChoice.LOSSLESS_GAIN else _AAC_TAGS_NOTICE


def _recovery_root(settings: UserSettings) -> Path | None:
    value = settings.backup_directory
    return Path(value).expanduser().absolute() if value else None


def _absolute_key(path: Path, roots: Sequence[Path]) -> str:
    if (
        not path.is_absolute()
        or ".." in path.parts
        or not any(path.is_relative_to(root) for root in roots)
    ):
        raise ValueError("Choose paths within an available Library folder.")
    return normalize_path(path)


def _under(model: type[InventoryRecordModel], key: str) -> ColumnElement[bool]:
    prefix = key.rstrip("\\/") + os.sep
    limit = prefix[:-1] + chr(ord(prefix[-1]) + 1)
    return (model.normalized_path >= prefix) & (model.normalized_path < limit)


_LOSSLESS_SUFFIXES: Final = frozenset({".mp3", *AAC_SUFFIXES})


def _supports_method(path: Path, method: LevelingMethod) -> bool:
    if method is LevelingMethod.MP3:
        return path.suffix.casefold() in _LOSSLESS_SUFFIXES
    return method is LevelingMethod.REENCODE or replaygain_write_format(path) is not None


def _target_for_codec(
    path: Path, codec_name: str, audio: ConversionSourceAudio
) -> ConversionTarget:
    if codec_name.startswith("pcm_"):
        if path.suffix.casefold() in {".aiff", ".aif", ".aifc"}:
            return ConversionTarget.AIFF
        return ConversionTarget.WAV
    if codec_name in _TARGETS:
        return _TARGETS[codec_name]
    if audio.lossless:
        return ConversionTarget.FLAC if audio.channels <= 8 else ConversionTarget.WAV
    return ConversionTarget.AAC


def _measure_one(
    record: InventoryRecordModel,
    options: LevelingOptions,
    codec: FfmpegCodec,
    executable: str,
    settings: UserSettings,
    controls: Any,
) -> MeasuredLevel:
    path = Path(record.path)
    base = MeasuredLevel(source=path, album_key=_group_key(record))
    try:
        # 0.8.63: an outdated saved verdict is judged again in memory (record_integrity).
        if refusal := damaged_source_refusal(*record_integrity(record), path=path):
            return base.model_copy(update={"reason": refusal.message})
        if guard := wavpack_path_change_refusal(path):
            return base.model_copy(update={"reason": guard})
        checked_source_status(path)
        identity = capture_file_identity(path)
        if (identity.size_bytes, identity.modified_time_ns) != (
            record.size_bytes,
            record.modified_time_ns,
        ):
            return base.model_copy(update={"reason": "The file changed since the Library scan."})
        if options.method is not LevelingMethod.REENCODE and (
            refusal := media_write_refusal(
                path, content_mismatch_files=settings.content_mismatch_files
            )
        ):
            raise ValueError(refusal.message)
        if options.uses_album_gain:
            scanned = inspect_media(path)
            tags_at_measure = scanned.to_record()
            if scanned.status == "error" or any(
                tags_at_measure[field] != getattr(record, field)
                for field in (
                    "album",
                    "album_artist",
                    "artist",
                    "track_number",
                    "track_total",
                    "disc_number",
                    "disc_total",
                )
            ):
                raise ValueError(
                    "Album tags changed since the Library scan. Scan the folder again."
                )
        target = audio = None
        facts = codec.probe(path, local_audio_only=True)
        tags_only = None
        surveys_aac = False
        if options.method is LevelingMethod.MP3:
            if path.suffix.casefold() == ".mp3":
                if facts.codec_name != "mp3":
                    raise ValueError("Lossless MP3 gain needs MP3 audio in an MP3 file.")
            elif facts.codec_name != "aac":
                # Other audio in an M4A (ALAC, for example) stays out of a lossless gain run.
                return base.model_copy(
                    update={
                        "status": "skipped",
                        "reason": (
                            "Lossless gain works on MP3 and AAC audio, so this "
                            f"{facts.codec_name.upper()} file is left unchanged."
                        ),
                    }
                )
            elif options.aac_gain is AacGainChoice.TAGS_ONLY:
                tags_only = _AAC_SETTING_TAGS
            else:
                surveys_aac = True
        if options.method is LevelingMethod.REENCODE:
            audio = probe_conversion_source(path, codec)
            if not audio.lossless and not options.allow_lossy_reencode:
                raise ValueError("Lossy re-encoding loses quality. Enable it for this run first.")
            target = _target_for_codec(path, facts.codec_name, audio)
            tags = read_conversion_tags(path, target).loudness
        else:
            tags = read_loudness_tags(path, include_r128=True)
        if options.missing_only and tags:
            return base.model_copy(
                update={"status": "skipped", "reason": "This track already has loudness tags."}
            )
        loudness = measure_loudness(
            path, ffmpeg=executable, true_peak=True, is_cancelled=controls.should_stop
        )
        if not loudness.blocks:
            raise ValueError("The track has no measurable loudness above the meter gate.")
        aac = None
        if surveys_aac:
            aac, tags_only = _survey_aac(path, identity, controls)
        if capture_file_identity(path) != identity:
            raise ValueError("The file changed while it was being measured. Measure it again.")
        return base.model_copy(
            update={
                "status": "measured",
                "identity": identity,
                "loudness": loudness,
                "reencode_target": target,
                "source_audio": audio,
                "existing_tags": tuple(sorted(tags)),
                "native_r128": facts.codec_name == "opus" and options.target_lufs == -23,
                "aac": aac,
                "tags_only": tags_only,
            }
        )
    except (OSError, ValueError, MetadataMutationError, LosslessCodecError, MutagenError) as error:
        return base.model_copy(update={"reason": str(error)})


def _survey_aac(
    path: Path, identity: PathIdentity, controls: Any
) -> tuple[AacHeadroom | None, str | None]:
    """Check every AAC frame for lossless gain: its headroom, or why it gets tags only."""

    try:
        survey = survey_aac_gain(path, is_cancelled=controls.should_stop)
    except AacGainCancelled:
        raise AnalysisCancelled("The AAC check was cancelled.") from None
    except AacGainError as error:
        return None, f"Tags only: {error}"
    if survey.source_sha256 != identity.sha256_hex:
        raise ValueError("The file changed while it was being measured. Measure it again.")
    headroom = AacHeadroom(
        up=survey.headroom_up, down=survey.headroom_down, frames=survey.frame_count
    )
    return headroom, None


def _gain(options: LevelingOptions, loudness: LoudnessMeasurement) -> LevelingGain:
    # MP3 and AAC frame gain share one step (2^(1/4) in amplitude) and one rule: the step at or
    # below the target's gain.
    step = MP3_GAIN_STEP_DB if options.method is LevelingMethod.MP3 else None
    return plan_leveling_gain(options, loudness.integrated_lufs, loudness.peak, step_db=step)


_METHOD_GAIN: Final = {
    LevelingMethod.TAGS: GainMethod.TAGS,
    LevelingMethod.MP3: GainMethod.MP3_FRAME_GAIN,
    LevelingMethod.REENCODE: GainMethod.REENCODE,
}


def gain_method_of(item: LevelingItem, method: LevelingMethod) -> GainMethod:
    """How a confirmed file is leveled (a plan bound before per-file methods: its run's)."""

    return item.gain_method or _METHOD_GAIN[method]


def _preview_choices(
    options: LevelingOptions, settings: UserSettings, measured: Sequence[MeasuredLevel]
) -> LevelingOptions:
    """The measured options with the current settings a preview binds, where they still fit.

    Tags only for AAC files needs nothing a lossless gain measurement lacks, so a preview takes
    it at once. Lossless gain for AAC files measured as tags only, or a physical Both setting
    changed since measuring, needs a new measurement."""

    if options.writes_result_tags and (
        settings.audio_leveling_physical_both != options.physical_both.value
    ):
        raise ValueError(
            "The Leveling Both with audio gain setting changed since measuring. Measure again."
        )
    current = AacGainChoice(settings.audio_leveling_aac_gain)
    if options.method is not LevelingMethod.MP3 or current is options.aac_gain:
        return options
    if current is AacGainChoice.LOSSLESS_GAIN and any(
        row.source.suffix.casefold() in AAC_SUFFIXES for row in measured
    ):
        raise ValueError(
            "The AAC files with lossless gain setting changed since measuring. Measure again."
        )
    return replace(options, aac_gain=current)


def _tags_only_reasons(
    measured: Sequence[MeasuredLevel],
    options: LevelingOptions,
    albums: dict[AlbumKey, tuple[LevelingGain, LoudnessMeasurement, str]],
) -> dict[int, str]:
    """The files of a lossless gain run that get playback tags only, with the plain reason.

    A file gets tags only when it can't take the gain losslessly: HE-AAC, a file that can't be
    checked exactly, scale factors without room for the gain, or the AAC setting. An album's
    tracks share one gain, so then every track of that album gets tags only and the album keeps
    its balance."""

    if options.method is not LevelingMethod.MP3:
        return {}
    reasons = {index: row.tags_only for index, row in enumerate(measured) if row.tags_only}
    for index, row in enumerate(measured):
        if row.aac is None or row.loudness is None or index in reasons:
            continue
        if options.aac_gain is AacGainChoice.TAGS_ONLY:
            reasons[index] = _AAC_SETTING_TAGS
            continue
        album = albums.get(row.album_key) if row.album_key else None
        try:
            if options.uses_album_gain:
                if album is None:
                    continue
                gain = album[0]
            else:
                gain = _gain(options, row.loudness)
        except ValueError:
            continue
        steps = round(gain.gain_db / AAC_GAIN_STEP_DB)
        if not -row.aac.down <= steps <= row.aac.up:
            reasons[index] = (
                f"Tags only: the AAC scale factors allow +{row.aac.up} to -{row.aac.down} gain "
                f"steps, and the gain needs {steps:+d}."
            )
    if not options.uses_album_gain:
        return reasons
    held = {measured[index].album_key for index in reasons} - {None}
    for index, row in enumerate(measured):
        if index not in reasons and row.album_key in held:
            reasons[index] = _ALBUM_KEEPS_BALANCE
    return reasons


def _preview_tags_only(
    row: MeasuredLevel,
    options: LevelingOptions,
    album: tuple[LevelingGain, LoudnessMeasurement, str] | None,
    settings: UserSettings,
    reason: str,
) -> LevelingItem:
    """Preview one file of a lossless gain run as the Tags only method would, with ``reason``."""

    tag_options = replace(options, method=LevelingMethod.TAGS)
    tag_album = None
    if album is not None:
        _physical, meter, membership = album
        with suppress(ValueError):
            gain = plan_leveling_gain(tag_options, meter.integrated_lufs, meter.peak)
            tag_album = gain, meter, membership
    item = _preview_one(row, tag_options, tag_album, settings)
    if item.status != "ready":
        return item
    joined = " ".join(text for text in (reason, item.reason) if text)
    return item.model_copy(update={"gain_method": GainMethod.TAGS, "reason": joined})


def _preview_one(
    row: MeasuredLevel,
    options: LevelingOptions,
    album: tuple[LevelingGain, LoudnessMeasurement, str] | None,
    settings: UserSettings,
    *,
    tags_only: str | None = None,
) -> LevelingItem:
    item = LevelingItem(
        source=row.source,
        status="skipped" if row.status == "skipped" else "blocked",
        reason=row.reason,
        album_key=row.album_key,
    )
    if row.loudness is None or row.identity is None:
        return item
    if tags_only is not None:
        return _preview_tags_only(row, options, album, settings, tags_only)
    if album is None and (
        options.mode is LevelingMode.ALBUM
        or (options.uses_album_gain and options.method is not LevelingMethod.TAGS)
    ):
        return item.model_copy(update={"reason": "Select and measure every track in this album."})
    try:
        current = capture_file_identity(row.source)
        if current != row.identity:
            raise ValueError("The file changed after measurement. Measure it again.")
        aac = row.aac if options.method is LevelingMethod.MP3 else None
        track = _gain(options, row.loudness)
        album_gain, album_meter, membership = album if album else (None, None, None)
        album_peak = album_meter.peak if album_meter is not None else None
        physical = album_gain if options.uses_album_gain else track
        physical_db = physical.gain_db if physical is not None else None
        target = row.source
        warning = None
        steps = aac_steps = None
        gain_method = _METHOD_GAIN[options.method]
        if aac is not None and physical is not None:
            gain_method = GainMethod.AAC_FRAME_GAIN
            aac_steps = round(physical.gain_db / AAC_GAIN_STEP_DB)
            # A gain beyond the headroom already gave the file (or its album) tags only.
            if not -aac.down <= aac_steps <= aac.up:
                raise ValueError("The AAC scale factors have no room for this gain.")
        elif options.method is LevelingMethod.MP3 and physical is not None:
            steps = round(physical.gain_db / MP3_GAIN_STEP_DB)
            if steps:
                plan = plan_mp3_frame_gain(row.source, steps)
                if plan.source_sha256 != row.identity.sha256_hex:
                    raise ValueError("The MP3 changed after measurement. Measure it again.")
        if row.reencode_target is not None and row.source_audio is not None and physical:
            if physical.gain_db:
                target = row.source.with_suffix(row.reencode_target.suffix)
            plan_gain_conversion_audio(
                row.source_audio, ConversionOptions(row.reencode_target), gain_db=physical.gain_db
            )
            if not row.source_audio.lossless:
                warning = "This lossy re-encode loses audio quality."
        if (
            physical
            and physical_db == 0
            and options.method is not LevelingMethod.TAGS
            and not options.writes_result_tags
        ):
            return item.model_copy(update={"status": "skipped", "reason": "Already at the target."})
        if target != row.source:
            _assert_no_reparse_components(target)
            if path_present(target):
                raise ValueError("The proposed destination is already occupied.")
            warning = warning or "The original is kept in managed recovery for Undo."
        root = _recovery_root(settings)
        if root is not None:
            refusal = planned_path_refusal(
                row.source, target=target, backup_root=root, max_path=settings_max_path(settings)
            )
            if refusal is not None:
                raise ValueError(refusal.message)
        applied = physical_db if physical and options.method is not LevelingMethod.TAGS else None
        projected_peak = 20 * math.log10(row.loudness.peak) + (
            track.gain_db if physical_db is None else physical_db
        )
        if options.writes_result_tags and applied is not None and album_meter is not None:
            tag_options = replace(options, method=LevelingMethod.TAGS)
            amplitude = 10 ** (applied / 20)
            track = plan_leveling_gain(
                tag_options,
                row.loudness.integrated_lufs + applied,
                row.loudness.peak * amplitude,
            )
            album_gain = plan_leveling_gain(
                tag_options, album_meter.integrated_lufs + applied, album_meter.peak * amplitude
            )
        reason = None
        if options.writes_result_tags:
            reason = "Apply a shared album gain and measure fresh track and album tags."
        elif options.uses_album_gain and not album:
            reason = "Album tags are held until the full album is selected."
        elif row.existing_tags and applied is not None:
            reason = "Remove the old playback tags to keep players from applying the old gain."
        return item.model_copy(
            update={
                "status": "ready",
                "reason": reason,
                "target": target,
                "identity": row.identity,
                "track_gain_db": (
                    track.gain_db
                    if options.mode in {LevelingMode.TRACK, LevelingMode.BOTH}
                    else None
                ),
                "album_gain_db": album_gain.gain_db if album_gain is not None else None,
                "applied_gain_db": applied,
                "true_peak_dbtp": projected_peak,
                "track_peak": row.loudness.peak,
                "album_peak": album_peak,
                "album_membership": membership,
                "audio": row.source_audio,
                "reencode_target": row.reencode_target,
                "mp3_steps": steps,
                "aac_steps": aac_steps,
                "gain_method": gain_method,
                "native_r128": row.native_r128,
                "existing_tags": row.existing_tags,
                "warning": warning,
            }
        )
    except (OSError, ValueError, MetadataMutationError, Mp3FrameGainError) as error:
        return item.model_copy(update={"reason": str(error)})


def _hold_incomplete_physical_albums(items: Sequence[LevelingItem]) -> list[LevelingItem]:
    held = {item.album_key for item in items if item.status == "blocked"}
    return [
        item.model_copy(
            update={"status": "blocked", "reason": "Another track in this album is held."}
        )
        if item.album_key in held and item.status == "ready"
        else item
        for item in items
    ]
