"""Execute and undo only the exact audio leveling changes a caller confirmed."""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application import run_capacity
from beatneat.application.format_conversion_transactions import (
    ConversionStage,
    FormatConversionTransactions,
    StageAudioProof,
    StagePreparation,
    StageVerifier,
    new_file_left,
    taken_back,
    what_it_says,
)
from beatneat.application.mutation_plan import keep_artist_list_version
from beatneat.application.song_turns import SONG_IN_USE, SongTurns, song_turn
from beatneat.audio.aac_global_gain import (
    AAC_SUFFIXES,
    AacGainError,
    plan_aac_gain,
    verify_aac_gain,
    write_aac_gain_copy,
)
from beatneat.audio.decoded_audio import decode_audio
from beatneat.audio.format_conversion_codec import (
    conversion_encoding,
    plan_gain_conversion_audio,
    verify_leveling_true_peak,
)
from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags
from beatneat.audio.format_conversion_verification import ConversionVerificationError
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.loudness import LoudnessMeasurement, combine_loudness, measure_loudness
from beatneat.audio.loudness_tags import replaygain_write_format, stage_loudness_copy
from beatneat.audio.mp3_frame_gain import (
    Mp3FrameGainError,
    plan_mp3_frame_gain,
    verify_mp3_frame_gain,
    write_mp3_frame_gain_copy,
)
from beatneat.automation.audio_leveling_operations import (
    AlbumKey,
    BoundLeveling,
    LevelingItem,
    _gain,
    _recovery_root,
    gain_method_of,
)
from beatneat.automation.format_conversion_operations import FormatConversionOperations
from beatneat.automation.loudness_operations import _digest
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.repositories import normalize_path
from beatneat.domain.audio_leveling import (
    GainMethod,
    LevelingMethod,
)
from beatneat.domain.format_conversion import ConversionOptions
from beatneat.domain.loudness import (
    ALBUM_GAIN,
    ALBUM_MEMBERSHIP,
    ALBUM_PEAK,
    ALBUM_TAGS,
    R128_ALBUM_GAIN,
    R128_TRACK_GAIN,
    TAG_NAMES,
    TRACK_GAIN,
    TRACK_PEAK,
    TRACK_TAGS,
    LoudnessTags,
    r128_gain_text,
)
from beatneat.media_reads import read_slot

if TYPE_CHECKING:
    from beatneat.automation.audio_leveling_operations import AudioLevelingOperations

type LevelingGroup = list[tuple[int, LevelingItem]]


def execute_leveling(
    operations: AudioLevelingOperations, confirmation: str, controls: Any
) -> dict[str, Any]:
    run_id = str(controls.run_id)
    binding = BoundLeveling.model_validate_json(
        operations.store.load_plan(confirmation, run_id=run_id)
    )
    settings = operations.service._settings()
    if _recovery_root(settings) != binding.recovery_root:
        raise ValueError("The managed recovery folder changed. Make a new preview.")
    if binding.keep_artist_list_version != any(
        keep_artist_list_version(item.source, settings) for item in binding.items
    ):
        raise ValueError("The separate artist setting changed. Make a new preview.")
    if binding.options.writes_result_tags and (
        settings.audio_leveling_physical_both != binding.options.physical_both.value
    ):
        raise ValueError("The Leveling Both with audio gain setting changed. Measure again.")
    if (
        binding.options.method is LevelingMethod.MP3
        and settings.audio_leveling_aac_gain != binding.options.aac_gain.value
        and any(item.source.suffix.casefold() in AAC_SUFFIXES for item in binding.items)
    ):
        raise ValueError(
            "The AAC files with lossless gain setting changed. Make a new preview; for Lossless "
            "gain, measure again first."
        )
    roots = operations.roots(settings)
    if any(
        item.target is None
        or not any(item.source.is_relative_to(root) for root in roots)
        or item.target.parent != item.source.parent
        for item in binding.items
    ):
        raise ValueError("A confirmed audio path is outside the available Library roots.")

    transaction = FormatConversionTransactions(operations.sessions)
    existing = {entry.entry_id: entry for entry in transaction.journal.run_entries(run_id)}
    todo = [
        item
        for position, item in enumerate(binding.items)
        if _entry_id(run_id, position) not in existing
    ]
    if todo:
        with run_capacity.allowed_for_run(binding.room):
            operations.service._require_recovery_capacity(
                operations.service._recovery_capacity(
                    binding.recovery_root,
                    planned_file_count=len(todo),
                    planned_bytes=sum(item.identity.size_bytes for item in todo if item.identity),
                )
            )
    groups = _groups(binding.items, binding)
    results = _LevelingWriter(operations, binding, transaction, run_id, existing, controls).run(
        groups
    )
    return {
        "items": results,
        "completed_count": len(results),
        "total": len(binding.items),
        "stopped": len(results) < len(binding.items),
    }


def undo_leveling(operations: AudioLevelingOperations, operation_id: str) -> dict[str, Any]:
    transaction = FormatConversionTransactions(operations.sessions)
    entry = transaction.journal.entry(operation_id)
    if entry is None or entry.started.get("write_kind") != "audio_leveling":
        raise ValueError("Choose a recorded audio leveling write to undo.")
    source, target = Path(entry.scope), Path(entry.started["target"])
    service = operations.service
    with (
        song_turn(source, target),
        service._plex_playlists().scope(
            [target],
            operation_kind="library.leveling.undo",
            successors={target: source},
            moving=source != target,
        ) as plex,
    ):
        outcome = transaction.undo(
            operation_id,
            check_capacity=lambda root, count, size: _require_capacity(
                operations, root, count, size
            ),
        )
        if outcome.state in {"UNDONE", "FAILED"}:
            FormatConversionOperations(service)._project(outcome, undo=True)
            if outcome.state == "UNDONE" and source != target:
                plex.moved(target, source)
    found = _receipt(outcome)
    if outcome.state == "FAILED":  # 0.9.9: it never got into place, and is taken back now
        found["message"] = taken_back(outcome)
    return found


class _LevelingWriter:
    def __init__(
        self,
        operations: AudioLevelingOperations,
        binding: BoundLeveling,
        transaction: FormatConversionTransactions,
        run_id: str,
        existing: dict[str, JournalEntry],
        controls: Any,
    ) -> None:
        self.operations = operations
        self.binding = binding
        self.transaction = transaction
        self.run_id = run_id
        self.existing = existing
        self.controls = controls
        self.codec = FfmpegCodec(executable=binding.ffmpeg)
        self.converter = FormatConversionOperations._codec(binding.ffmpeg, binding.fpcalc)
        self.result_loudness: dict[Path, LoudnessMeasurement] = {}

    def run(self, groups: Sequence[LevelingGroup]) -> list[dict[str, Any]]:
        service = self.operations.service
        moves = {
            item.source: item.target
            for position, item in (pair for group in groups for pair in group)
            if item.target is not None
            and item.target != item.source
            and _entry_id(self.run_id, position) not in self.existing
        }
        result = []
        with service._plex_playlists().scope(
            list(moves), operation_kind="library.leveling", successors=moves
        ) as plex:
            for group in groups:
                if self.controls.should_stop():
                    break
                with SongTurns() as turns:
                    if turns.take(*(item.source for _, item in group)):
                        outcomes = self._execute_group(group)
                    else:
                        outcomes = [_held(item, SONG_IN_USE) for _, item in group]
                for item, outcome in zip((item for _, item in group), outcomes, strict=True):
                    if outcome["state"] == "COMMITTED" and item.source in moves:
                        plex.moved(item.source, moves[item.source])
                    # Name how each file was leveled, as its preview row did.
                    result.append({**outcome, "gain_method": self._method(item).value})
                    self.controls.position_progress(
                        len(result), len(self.binding.items), str(item.source)
                    )
        return result

    def _execute_group(self, group: LevelingGroup) -> list[dict[str, Any]]:
        operation_ids = tuple(_entry_id(self.run_id, position) for position, _ in group)
        album_id = operation_ids[0] if len(operation_ids) > 1 else None
        previous = [self.existing.get(identifier) for identifier in operation_ids]
        if album_id is not None and self.transaction.album_store.album_batch(album_id) is not None:
            return [_receipt(entry) for entry in self.transaction.settle_leveling_album(album_id)]
        if any(entry is not None for entry in previous):
            complete = all(entry is not None and entry.state == "COMMITTED" for entry in previous)
            if complete:
                return [_receipt(entry) for entry in previous if entry is not None]
            settled = self._rollback([entry for entry in previous if entry is not None])
            by_path = {entry.scope: entry for entry in settled}
            return [
                _receipt(by_path[str(item.source)])
                if str(item.source) in by_path
                else _held(item, "Measure the interrupted album again before writing its tracks.")
                for _, item in group
            ]

        items = [item for _, item in group]
        first = items[0]
        if first.album_key is not None and first.album_membership is not None:
            current = self.operations._verified_album(first.album_key, items)
            if current != first.album_membership:
                return [
                    _held(item, "Album membership changed. Measure the full album again.")
                    for item in items
                ]

        staged = []
        for position, item in group:
            if item.identity is None or item.target is None:
                raise ValueError(
                    "The confirmed file lacks an exact source identity or destination."
                )
            work = self.transaction.begin_leveling(
                item.identity,
                item.target,
                recovery_root=self.binding.recovery_root,
                run_id=self.run_id,
                operation_id=_entry_id(self.run_id, position),
            )
            if isinstance(work, JournalEntry):
                raise ValueError("The leveling write was started concurrently.")
            staged.append(self.transaction.stage_prepared(work, partial(self._prepare, item=item)))
        if any(stage.error is not None or stage.proof is None for stage in staged):
            return self._discard_group(staged)
        # A lossless gain run's tags-only files were tagged while staged; an album is either
        # tags only or gained as a whole.
        physical = [self._method(item) is not GainMethod.TAGS for item in items]
        if self.binding.options.writes_result_tags and all(physical):
            staged = self._tag_result_group(staged, items)
        elif self.binding.options.writes_result_tags and any(physical):
            return self._discard_group(
                staged, "An album mixes audio gain and tags only. Make a new preview."
            )
        elif self.binding.options.method in {LevelingMethod.MP3, LevelingMethod.REENCODE}:
            staged = [
                self.transaction.retag_prepared(stage, self._tag_stage(item, None, TAG_NAMES))
                if item.existing_tags
                and gained
                and (self.binding.options.method is LevelingMethod.MP3 or item.applied_gain_db == 0)
                else stage
                for stage, item, gained in zip(staged, items, physical, strict=True)
            ]
        if any(stage.error is not None for stage in staged):
            return self._discard_group(staged)
        if (
            first.album_key is not None
            and first.album_membership is not None
            and self.operations._verified_album(first.album_key, items) != first.album_membership
        ):
            return self._discard_group(
                staged, "Album membership changed during staging. Measure the full album again."
            )

        if album_id is not None:
            try:
                self.transaction.register_leveling_album(album_id, operation_ids, stages=staged)
            except (OSError, ValueError) as error:
                return self._discard_group(staged, str(error))
        published: list[JournalEntry] = []
        for stage in staged:
            entry = self.transaction.publish(stage)
            published.append(entry)
            if entry.state != "COMMITTED":
                if album_id is not None:
                    return [
                        _receipt(result)
                        for result in self.transaction.settle_leveling_album(album_id, abort=True)
                    ]
                published.extend(
                    self.transaction.discard_prepared(
                        other, "Audio leveling was held because another track could not be written."
                    )
                    for other in staged[len(published) :]
                )
                return [_receipt(result) for result in self._rollback(published)]
        if album_id is not None:
            published = list(self.transaction.settle_leveling_album(album_id))
        projector = FormatConversionOperations(self.operations.service)
        for entry in published:
            projector._project(entry, undo=False)
        return [_receipt(entry) for entry in published]

    def _discard_group(
        self,
        staged: Sequence[ConversionStage],
        reason: str = "Audio leveling was held because another track failed.",
    ) -> list[dict[str, Any]]:
        self.result_loudness.clear()
        return [
            _receipt(self.transaction.discard_prepared(stage, stage.error or reason))
            for stage in staged
        ]

    def _rollback(self, entries: Sequence[JournalEntry]) -> list[JournalEntry]:
        return [
            self.transaction.undo(
                entry.entry_id,
                check_capacity=lambda root, count, size: _require_capacity(
                    self.operations, root, count, size
                ),
            )
            if entry.state == "COMMITTED"
            else entry
            for entry in entries
        ]

    def _method(self, item: LevelingItem) -> GainMethod:
        return gain_method_of(item, self.binding.options.method)

    def _prepare(self, backup: Path, stage: Path, item: LevelingItem) -> StageVerifier:
        method = self._method(item)
        if method is GainMethod.TAGS:
            tags, clear = _planned_tags(item, allow_r128=item.native_r128)
            return self._tag_stage(item, tags, clear)(backup, stage)
        if method is GainMethod.MP3_FRAME_GAIN:
            return self._prepare_mp3(backup, stage, item)
        if method is GainMethod.AAC_FRAME_GAIN:
            return self._prepare_aac(backup, stage, item)
        return self._prepare_reencode(backup, stage, item)

    def _prepare_aac(self, backup: Path, stage: Path, item: LevelingItem) -> StageVerifier:
        steps = item.aac_steps
        if steps is None or item.identity is None:
            raise ValueError("The confirmed AAC gain step is missing.")
        try:
            if steps == 0:
                _copy_stage(backup, stage)
                return lambda: self._verify_physical_copy(backup, stage, item)
            plan = plan_aac_gain(backup, steps)
            if plan.source_sha256 != item.identity.sha256_hex:
                raise AacGainError("The recovery copy is not the measured AAC file.")
            write_aac_gain_copy(backup, stage, plan)
        except AacGainError as error:
            raise ConversionVerificationError(str(error)) from error

        def verify() -> StageAudioProof:
            try:
                result = verify_aac_gain(backup, stage, plan, ffmpeg=self.binding.ffmpeg)
            except AacGainError as error:
                raise ConversionVerificationError(str(error)) from error
            peak = verify_leveling_true_peak(stage, ffmpeg=self.binding.ffmpeg)
            self._remember_output(stage, item)
            return StageAudioProof("verified_aac_global_gain", result.output_pcm_sha256, peak)

        return verify

    def _prepare_mp3(self, backup: Path, stage: Path, item: LevelingItem) -> StageVerifier:
        steps = item.mp3_steps
        if steps is None:
            raise ValueError("The confirmed MP3 gain step is missing.")
        try:
            if steps == 0:
                _copy_stage(backup, stage)
                return lambda: self._verify_physical_copy(backup, stage, item)
            plan = plan_mp3_frame_gain(backup, steps)
            write_mp3_frame_gain_copy(backup, stage, plan)
        except Mp3FrameGainError as error:
            raise ConversionVerificationError(str(error)) from error

        def verify() -> StageAudioProof:
            try:
                result = verify_mp3_frame_gain(backup, stage, plan, ffmpeg=self.binding.ffmpeg)
            except Mp3FrameGainError as error:
                raise ConversionVerificationError(str(error)) from error
            peak = verify_leveling_true_peak(stage, ffmpeg=self.binding.ffmpeg)
            self._remember_output(stage, item)
            return StageAudioProof("verified_mp3_frame_gain", result.output_pcm_sha256, peak)

        return verify

    def _prepare_reencode(self, backup: Path, stage: Path, item: LevelingItem) -> StageVerifier:
        gain, target = item.applied_gain_db, item.reencode_target
        if gain is None or target is None or item.audio is None or item.identity is None:
            raise ValueError("The confirmed re-encoding parameters are incomplete.")
        if gain == 0 and item.target == item.source:
            _copy_stage(backup, stage)
            return lambda: self._verify_physical_copy(backup, stage, item)
        options = ConversionOptions(target)
        recipe = conversion_encoding(
            backup,
            stage,
            self.converter.probe(backup),
            options,
            source_sha256=item.identity.sha256_hex,
            gain_db=gain,
        )
        if recipe.plan != plan_gain_conversion_audio(item.audio, options, gain_db=gain):
            raise ValueError("The proven re-encoding recipe changed since preview.")
        self.converter.encode(recipe, input_path=backup)
        tags = read_conversion_tags(backup, target)
        write_conversion_tags(stage, tags, target, loudness={})

        def verify() -> StageAudioProof:
            checked = self.converter.verify(backup, stage, recipe)
            self._remember_output(stage, item)
            return StageAudioProof(
                checked.method, checked.output_pcm_sha256, checked.output_true_peak_dbtp
            )

        return verify

    def _verify_physical_copy(
        self, backup: Path, stage: Path, item: LevelingItem
    ) -> StageAudioProof:
        proof = _verify_exact_pcm(self.codec, self.binding.ffmpeg, backup, stage)
        peak = verify_leveling_true_peak(stage, ffmpeg=self.binding.ffmpeg)
        self._remember_output(stage, item)
        return replace(proof, output_true_peak_dbtp=peak)

    def _remember_output(self, stage: Path, item: LevelingItem) -> None:
        if self.binding.options.writes_result_tags:
            self.result_loudness[item.source] = measure_loudness(
                stage, ffmpeg=self.binding.ffmpeg, true_peak=True
            )

    def _tag_result_group(
        self, staged: list[ConversionStage], items: list[LevelingItem]
    ) -> list[ConversionStage]:
        try:
            combined = combine_loudness(self.result_loudness[item.source] for item in items)
            # The ReplayGain values describe the staged album after applying its audio gain.
            tag_options = replace(self.binding.options, method=LevelingMethod.TAGS)
            gain = _gain(tag_options, combined)
            membership = _digest(
                sorted(normalize_path(item.target) for item in items if item.target)
            )
            updated = []
            for stage, item in zip(staged, items, strict=True):
                output = self.result_loudness[item.source]
                track = _gain(tag_options, output)
                tags, clear = _planned_tags(
                    item.model_copy(
                        update={
                            "track_gain_db": track.gain_db,
                            "track_peak": output.peak,
                            "album_gain_db": gain.gain_db,
                            "album_peak": combined.peak,
                            "album_membership": membership,
                        }
                    ),
                    allow_r128=item.native_r128,
                )
                updated.append(
                    self.transaction.retag_prepared(stage, self._tag_stage(item, tags, clear))
                )
            # Before the next album, retain neither its decoded measurements nor membership.
            return updated
        except ValueError as error:
            return [replace(stage, error=str(error)) for stage in staged]
        finally:
            self.result_loudness.clear()

    def _tag_stage(
        self, item: LevelingItem, tags: LoudnessTags | None, clear: frozenset[str]
    ) -> StagePreparation:
        def prepare(source: Path, target: Path) -> StageVerifier:
            if replaygain_write_format(source) is not None:
                stage_loudness_copy(
                    source,
                    target,
                    tags,
                    clear=clear,
                    keep_artist_list_version=self.binding.keep_artist_list_version,
                )
            elif item.reencode_target is not None and tags is not None:
                _copy_stage(source, target)
                output_tags = read_conversion_tags(source, item.reencode_target)
                write_conversion_tags(
                    target,
                    output_tags,
                    item.reencode_target,
                    loudness={key: (value,) for key, value in tags.items},
                )
            else:
                raise ValueError("This file does not support a verified loudness tag write.")
            return lambda: _verify_exact_pcm(self.codec, self.binding.ffmpeg, source, target)

        return prepare


def _planned_tags(
    item: LevelingItem, *, allow_r128: bool = False
) -> tuple[LoudnessTags, frozenset[str]]:
    values = {}
    clear: set[str] = set()
    if item.track_gain_db is not None and item.track_peak is not None:
        clear.update((*TRACK_TAGS, R128_TRACK_GAIN))
        if allow_r128:
            values[R128_TRACK_GAIN] = r128_gain_text(item.track_gain_db)
        else:
            values[TRACK_GAIN] = f"{item.track_gain_db:+.2f} dB"
            values[TRACK_PEAK] = f"{item.track_peak:.6f}"
    if item.album_gain_db is not None and item.album_peak is not None:
        clear.update((*ALBUM_TAGS, R128_ALBUM_GAIN))
        if allow_r128:
            values[R128_ALBUM_GAIN] = r128_gain_text(item.album_gain_db)
        else:
            values[ALBUM_GAIN] = f"{item.album_gain_db:+.2f} dB"
            values[ALBUM_PEAK] = f"{item.album_peak:.6f}"
        if item.album_membership is not None:
            values[ALBUM_MEMBERSHIP] = item.album_membership
    return LoudnessTags.from_document(values), frozenset(clear)


def _verify_exact_pcm(
    codec: FfmpegCodec, executable: str, source: Path, stage: Path
) -> StageAudioProof:
    reference = codec.probe(source, local_audio_only=True)
    output = codec.probe(stage, local_audio_only=True)
    if (reference.codec_name, reference.sample_rate, reference.channels) != (
        output.codec_name,
        output.sample_rate,
        output.channels,
    ):
        raise ConversionVerificationError("The loudness tags changed the source audio format.")
    decodes = [
        decode_audio(
            path,
            ffmpeg=executable,
            sample_format="f32le",
            channels=reference.channels,
            sample_rate=reference.sample_rate,
            local_audio_only=True,
        )
        for path in (source, stage)
    ]
    original, written = decodes
    if (
        not original.clean
        or not written.clean
        or (original.sha256, original.byte_count) != (written.sha256, written.byte_count)
    ):
        raise ConversionVerificationError("The loudness tags changed the fully decoded audio.")
    return StageAudioProof("identical_pcm", written.sha256)


@read_slot()
def _copy_stage(source: Path, target: Path) -> None:
    with source.open("rb") as reader, target.open("xb") as writer:
        shutil.copyfileobj(reader, writer)


def _groups(items: Sequence[LevelingItem], binding: BoundLeveling) -> list[LevelingGroup]:
    groups: dict[AlbumKey | int, LevelingGroup] = {}
    for position, item in enumerate(items):
        key = (
            item.album_key
            if binding.options.uses_album_gain and item.album_membership and item.album_key
            else position
        )
        groups.setdefault(key, []).append((position, item))
    return list(groups.values())


def _entry_id(run_id: str, position: int) -> str:
    return hashlib.sha256(f"{run_id}/audio-leveling/{position}".encode()).hexdigest()[:32]


def _require_capacity(
    operations: AudioLevelingOperations, root: Path, count: int, size: int
) -> None:
    operations.service._require_recovery_capacity(
        operations.service._recovery_capacity(root, planned_file_count=count, planned_bytes=size)
    )


def _receipt(entry: JournalEntry) -> dict[str, Any]:
    messages = {
        "COMMITTED": "Audio leveling is verified and complete.",
        "UNDONE": "Restored the original file and its tags.",
    }
    left = new_file_left(entry)
    said = messages.get(entry.state) or what_it_says(entry)
    return {
        **entry.document(),
        **left,
        "operation_id": entry.entry_id,
        "message": f"{said} {left['new_file_note']}" if left else said,
    }


def _held(item: LevelingItem, message: str) -> dict[str, Any]:
    return {"scope": str(item.source), "state": "FAILED", "message": message}
