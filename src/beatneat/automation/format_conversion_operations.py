"""Count a scope, keep a reviewable conversion plan, and run it once."""

from __future__ import annotations

import os
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import func, select, text

from beatneat.application.companion_files import is_audio_name
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.application.format_conversion_preview import (
    ConversionAlbumCopies,
    ConversionCandidate,
    ConversionLocation,
    ConversionPlacement,
    ConversionPreview,
    ConversionPreviewItem,
    preview_format_conversion,
)
from beatneat.application.format_conversion_transactions import (
    ConversionStage,
    FormatConversionTransactions,
    taken_back,
    what_it_says,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.metadata_mutation import _assert_no_reparse_components
from beatneat.application.move_warnings import preview_moves
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.playlist_file_transactions import PlaylistUpdateBatch
from beatneat.application.playlist_file_updates import (
    PlaylistEdit,
    PlaylistProblem,
    PlaylistReview,
    playlist_exception_preview_fields,
    playlist_recovery_sizes,
    require_playlist_exception_confirmation,
    require_playlist_recovery_root,
    review_library_playlist_review,
)
from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import FormatConversionCodec
from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.loudness import measure_loudness
from beatneat.audio.media import is_hidden_or_staging_name
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.format_conversion import (
    ConversionAudioPlan,
    ConversionOptions,
    ConversionTarget,
    Mp3Preset,
)
from beatneat.domain.loudness import LoudnessTags

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

CONVERSION_EXECUTE: Final = "library.convert_formats.execute"
_MAX_READY: Final = 10_000
MAX_EXPLICIT_SCOPE_TRACKS: Final = 10_000
CONVERSION_PILOT_THRESHOLD: Final = 1_000
CONVERSION_PILOT_SIZE: Final = 50
CONVERSION_PILOT_LOCATIONS: Final = frozenset(
    {ConversionLocation.BESIDE, ConversionLocation.REPLACE}
)
_PREVIEW_TTL: Final = timedelta(hours=1)


class ConversionScope(BaseModel):
    """Exactly one selected-file, album, folder or filtered Library scope."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(None, min_length=1, max_length=MAX_EXPLICIT_SCOPE_TRACKS)
    folder: Path | None = None
    album: str | None = Field(None, min_length=1, max_length=1024)
    album_artist: str | None = Field(None, min_length=1, max_length=1024)
    library: bool = False
    suffixes: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def check_selection(self) -> ConversionScope:
        if (
            sum(
                (
                    self.paths is not None,
                    self.folder is not None,
                    self.album is not None,
                    self.library,
                )
            )
            != 1
        ):
            raise ValueError("Choose selected tracks, an album, a folder or the Library.")
        if self.album_artist and not self.album:
            raise ValueError("Choose an album before filtering by album artist.")
        if any(
            not suffix.removeprefix(".").isascii()
            or not suffix.removeprefix(".").isalnum()
            or len(suffix) > 8
            for suffix in self.suffixes
        ):
            raise ValueError("Choose file extensions such as wav, shn or ape.")
        return self


class FormatConversionRequest(BaseModel):
    """Validated arguments shared by every conversion transport."""

    model_config = ConfigDict(extra="forbid")
    scope: ConversionScope
    target: ConversionTarget = ConversionTarget.FLAC
    quality: int | float | None = None
    bitrate_kbps: int | None = None
    mp3_preset: Mp3Preset | None = None
    sample_rate_cap_hz: int | None = None
    sample_bits_cap: int | None = None
    location: ConversionLocation | None = None
    output_root: Path | None = None
    export_by_album: bool | None = None
    cover_max_dimension: int | None = Field(None, ge=0, le=10_000)
    legacy_wav_shn: bool = False
    pilot_first: bool = False


class _BoundConversion(BaseModel):
    model_config = ConfigDict(frozen=True)
    options: ConversionOptions
    preview: ConversionPreview
    recovery_root: Path
    ffmpeg_executable: str
    fpcalc_executable: str
    cover_max_dimension: int
    loudness_reference_lufs: float
    playlist_edits: tuple[PlaylistEdit, ...] = ()
    playlist_problems: tuple[PlaylistProblem, ...] = ()


class FormatConversionOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._sessions = service.session_factory

    def plan(self, request: FormatConversionRequest) -> dict[str, Any]:
        """Count candidate paths without reading audio."""
        settings = self._service._settings()
        options, placement = self._selections(settings, request)
        known_noops = self._count_known_noops(request, settings, options, placement)
        total, possible = known_noops or 0, 0
        if known_noops is None:
            for candidate in self._candidates(request, settings):
                total += 1
                possible += not _beside_noop(candidate.path, options, placement)
        return {
            "total": total,
            "potential_count": possible,
            "same_extension_count": total - possible,
            "target": options.target.value,
            "location": placement.location.value,
        }

    def preview(self, request: FormatConversionRequest) -> dict[str, Any]:
        settings = self._service._settings()
        options, placement = self._selections(settings, request)
        if request.pilot_first and (
            placement.location not in CONVERSION_PILOT_LOCATIONS
            or request.scope.album is not None
            or request.legacy_wav_shn
        ):
            raise ValueError(
                "Choose beside or replace original for a pilot of independent tracks. "
                "Album scopes, cross-folder copies and the WAV and SHN preset use a single preview."
            )
        codec = self._codec(settings.ffmpeg_executable, settings.fingerprint_executable)
        candidates: list[ConversionCandidate] = []
        known_noops = self._count_known_noops(request, settings, options, placement)
        skipped = known_noops or 0
        scope_rows = self._candidates(request, settings) if known_noops is None else ()
        for candidate in scope_rows:
            if _beside_noop(candidate.path, options, placement):
                skipped += 1
                continue
            if len(candidates) >= _MAX_READY:
                raise ValueError("Narrow the selection to at most 10,000 possible conversions.")
            candidates.append(candidate)
        pilot = None
        if request.pilot_first and len(candidates) > CONVERSION_PILOT_THRESHOLD:
            pilot = {
                "remaining_paths": [
                    str(candidate.path) for candidate in candidates[CONVERSION_PILOT_SIZE:]
                ],
                "unchanged_count": skipped,
            }
            candidates = candidates[:CONVERSION_PILOT_SIZE]
            skipped = 0
        preview = preview_format_conversion(
            candidates,
            options,
            placement,
            probe=codec.probe,
            assess_recovery=self._capacity,
            max_path_length=settings_max_path(settings),
            inspect_tags=_tag_notes,
            intake_folders=settings.intake_folders,
        )
        root = self._recovery_root(settings)
        roots = (
            self._roots(settings) if placement.location is ConversionLocation.EXPORT_ONLY else ()
        )
        safe_items = tuple(_outside_reserved_folders(item, root, roots) for item in preview.items)
        ready = tuple(item for item in safe_items if item.status == "ready")
        if ready and root is None:
            raise ValueError("Choose managed recovery in Settings before converting files.")
        moving = _playlist_successors(ready)
        playlists = (
            review_library_playlist_review(self._sessions, moving)
            if settings.playlist_files_follow_changes
            else PlaylistReview()
        )
        edits = playlists.edits
        require_playlist_recovery_root(edits, root)
        playlist_sizes = playlist_recovery_sizes(edits, moving)
        blocked_capacity = preview.recovery_assessment
        if ready and root is not None:
            blocked_capacity = self._capacity(
                root,
                len(ready) + len(playlist_sizes),
                sum(
                    item.source_identity.size_bytes
                    for item in ready
                    if item.source_identity is not None
                )
                + sum(playlist_sizes),
                reserve=False,  # 0.8.64: a preview reserves nothing
            )
            self._service._require_recovery_capacity(blocked_capacity)
        rows = [_item_document(item) for item in safe_items]
        if request.legacy_wav_shn:
            from beatneat.application.lossless_conversion import lossless_sidecars

            by_folder: dict[Path, list[str]] = {}
            for item, row in zip(safe_items, rows, strict=True):
                if item.status != "ready":
                    continue
                if item.source.parent not in by_folder:
                    by_folder[item.source.parent] = lossless_sidecars(item.source)
                row["sidecars"] = by_folder[item.source.parent]
        album_groups = _ready_album_groups(preview, ready)
        confirmation = None
        if ready and root is not None:
            binding = _BoundConversion(
                options=options,
                preview=ConversionPreview(ready, album_groups, None),
                recovery_root=root,
                ffmpeg_executable=settings.ffmpeg_executable,
                fpcalc_executable=settings.fingerprint_executable,
                cover_max_dimension=(
                    settings.conversion_cover_max_dimension
                    if request.cover_max_dimension is None
                    else request.cover_max_dimension
                ),
                loudness_reference_lufs=settings.loudness_tags_reference_lufs,
                playlist_edits=edits,
                playlist_problems=playlists.problems,
            )
            confirmation = self._retain(binding)
        document = {
            "confirmation_id": confirmation,
            **preview_moves(
                settings,
                (
                    (item.source, item.target)
                    for item in ready
                    if item.retire_source and item.target is not None
                ),
            ),
            "items": rows,
            "ready_count": len(ready),
            "total": len(preview.items) + skipped,
            "same_extension_count": skipped,
            "shown": len(rows),
            "target": options.target.value,
            "location": placement.location.value,
            "album_copies": _ALBUM_DOCUMENT.dump_python(album_groups, mode="json"),
            "playlist_edits": [edit.document() for edit in edits],
            **playlist_exception_preview_fields(
                confirmation or "", playlists.problems, playlists.notes
            ),
            "recovery_capacity": None if blocked_capacity is None else asdict(blocked_capacity),
        }
        if pilot is not None:
            document["pilot"] = pilot
        return document

    def arguments_for_submit(
        self, confirmation: str, playlist_exception_confirmation_id: str | None = None
    ) -> dict[str, object]:
        binding = self._load(confirmation)
        require_playlist_exception_confirmation(
            confirmation, binding.playlist_problems, playlist_exception_confirmation_id
        )
        return {
            "confirmation_id": confirmation,
            "paths": [str(item.source) for item in binding.preview.items],
            **(
                {"playlist_exception_confirmation_id": playlist_exception_confirmation_id}
                if playlist_exception_confirmation_id is not None
                else {}
            ),
        }

    def execute(
        self,
        confirmation: str,
        controls: Any,
        *,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        run_id = str(controls.run_id)
        binding = self._load(confirmation, run_id=run_id)
        require_playlist_exception_confirmation(
            confirmation, binding.playlist_problems, playlist_exception_confirmation_id
        )
        transaction = FormatConversionTransactions(self._sessions)
        settings = self._service._settings()
        if self._recovery_root(settings) != binding.recovery_root:
            raise ValueError("The managed recovery folder changed. Make a new preview.")
        items = binding.preview.items
        codec = self._codec(binding.ffmpeg_executable, binding.fpcalc_executable)
        roots = self._roots(settings)
        for item in items:
            if not any(item.source.is_relative_to(root) for root in roots):
                raise ValueError("A source folder is no longer available in the Library.")
        existing = {entry.entry_id: entry for entry in transaction.journal.run_entries(run_id)}
        pending = [
            item for index, item in enumerate(items) if _entry_id(run_id, index) not in existing
        ]
        album_copies = {
            group.sources[0]: group.moves for group in binding.preview.album_copies if group.sources
        }
        if any(
            item.source in album_copies
            and is_manual_lane(item.source.parent, settings.intake_folders)
            for item in pending
        ):
            raise ValueError("A source is now in an intake folder. Preview the conversion again.")
        moving = _playlist_successors(pending)
        if (
            moving
            and (binding.playlist_edits or binding.playlist_problems)
            and not settings.playlist_files_follow_changes
        ):
            raise ValueError("The playlist setting changed. Make a new conversion preview.")
        if moving and settings.playlist_files_follow_changes:
            current_playlists = review_library_playlist_review(self._sessions, moving)
            if current_playlists.problems != binding.playlist_problems:
                raise ValueError(
                    "The local playlist problems changed. Make a new conversion preview."
                )
            _require_reviewed_playlist_scope(binding.playlist_edits, current_playlists.edits)
        playlist_batch = PlaylistUpdateBatch(binding.playlist_edits, _playlist_successors(items))
        if pending:
            playlist_sizes = playlist_recovery_sizes(binding.playlist_edits, moving)
            self._service._require_recovery_capacity(
                self._capacity(
                    binding.recovery_root,
                    len(pending) + len(playlist_sizes),
                    sum(
                        item.source_identity.size_bytes
                        for item in pending
                        if item.source_identity is not None
                    )
                    + sum(playlist_sizes),
                )
            )
        results: list[dict[str, Any]] = []
        workers = settings.conversion_workers

        def stage_tags(source: Path, stage: Path, audio: ConversionAudioPlan) -> None:
            self._stage_tags(source, stage, audio, binding)

        with (
            self._service._plex_playlists().scope(
                list(moving),
                operation_kind="library.convert_formats",
                successors={
                    source: target for source, target in moving.items() if target is not None
                },
            ) as plex,
            ThreadPoolExecutor(max_workers=workers, thread_name_prefix="convert-local") as local,
            ThreadPoolExecutor(max_workers=workers, thread_name_prefix="convert-share") as share,
        ):
            for batch in batched(enumerate(items), workers):
                ordered: list[
                    tuple[ConversionPreviewItem, JournalEntry | Future[ConversionStage]]
                ] = []
                stopped = False
                for index, item in batch:
                    operation_id = _entry_id(run_id, index)
                    previous = existing.get(operation_id)
                    if previous is not None:
                        # What the interrupted run left in the middle of this file, first.
                        ordered.append((item, transaction.settle(previous)))
                        continue
                    if controls.should_stop():
                        stopped = True
                        break
                    work = transaction.begin(
                        item,
                        recovery_root=binding.recovery_root,
                        run_id=run_id,
                        operation_id=operation_id,
                        companions=(*item.lyrics_copies, *album_copies.get(item.source, ())),
                        playlist_bound=playlist_batch.affects(item.source),
                    )
                    if isinstance(work, JournalEntry):
                        ordered.append((item, work))
                        continue
                    lane = share if _network_stage(item, binding.recovery_root) else local
                    future = lane.submit(
                        transaction.stage,
                        work,
                        options=binding.options,
                        codec=codec,
                        apply_tags=stage_tags,
                    )
                    ordered.append((item, future))
                for item, work_result in ordered:
                    if isinstance(work_result, Future):
                        outcome = transaction.publish(
                            work_result.result(),
                            playlist_batch=playlist_batch,
                        )
                        if outcome.state == "COMMITTED":
                            self._project(outcome, undo=False)
                            if (target := moving.get(item.source)) is not None:
                                plex.moved(item.source, target)
                    else:
                        outcome = work_result
                    if outcome.state == "COMMITTED":
                        playlist_batch.committed(transaction.playlists.swaps(outcome))
                    results.append(_document(outcome))
                    controls.position_progress(len(results), len(items), str(item.source))
                if stopped:
                    break

        return {
            "items": results,
            "completed_count": len(results),
            "total": len(items),
            "stopped": len(results) < len(items),
            "playlist_carry": plex.summary(),
        }

    def undo(self, operation_id: str) -> dict[str, Any]:
        transaction = FormatConversionTransactions(self._sessions)
        original = transaction.journal.entry(operation_id)
        if original is None:
            raise ValueError("Unknown format conversion.")
        source, target = Path(original.scope), Path(original.started["target"])
        replace_original = original.started["retire_source"] is True
        with self._service._plex_playlists().scope(
            [target],
            operation_kind="library.convert_formats.undo",
            successors={target: source},
            moving=replace_original and target != source,
        ) as plex:
            result = transaction.undo(
                operation_id,
                check_capacity=lambda root, count, size: self._service._require_recovery_capacity(
                    self._capacity(root, count, size)
                ),
            )
            if result.state in {"UNDONE", "FAILED"}:
                self._project(result, undo=True)
                if result.state == "UNDONE" and replace_original and target != source:
                    plex.moved(target, source)
        found = _document(result)
        if result.state == "FAILED":  # 0.9.9: it never got into place, and is taken back now
            found["message"] = taken_back(result)
        return found

    def _project(self, entry: JournalEntry, *, undo: bool) -> None:
        source, target = Path(entry.scope), Path(entry.started["target"])
        replaced = entry.started["retire_source"] is True
        if entry.started["enter_library"] is not True:
            return
        if undo:
            if target != source:
                self._service._retire_converted_file(target, "format_conversion_undone")
            if replaced:
                self._service._register_converted_file(source)
        else:
            self._service._register_converted_file(target)
            if replaced and target != source:
                self._service._retire_converted_file(source, "format_conversion_replaced")

    def _stage_tags(
        self, source: Path, stage: Path, audio: ConversionAudioPlan, binding: _BoundConversion
    ) -> None:
        tags = read_conversion_tags(source, audio.target)
        loudness = None
        if audio.verification != "identical_pcm" and tags.loudness:
            executable = FfmpegCodec(executable=binding.ffmpeg_executable).availability().ffmpeg
            if executable is None:
                raise ValueError("FFmpeg is required to measure the converted audio's loudness.")
            measurement = measure_loudness(stage, ffmpeg=executable, true_peak=True)
            measured = LoudnessTags.measured(
                measurement.integrated_lufs,
                measurement.peak,
                reference_lufs=binding.loudness_reference_lufs,
            ).document()
            loudness = {key: (value,) for key, value in measured.items()}
        write_conversion_tags(
            stage,
            tags,
            audio.target,
            cover_max_dimension=binding.cover_max_dimension or None,
            loudness=loudness,
        )

    @staticmethod
    def _codec(ffmpeg: str, fpcalc: str) -> FormatConversionCodec:
        return FormatConversionCodec(
            codec=FfmpegCodec(executable=ffmpeg),
            fingerprints=ChromaprintAdapter(executable=fpcalc),
        )

    def _roots(self, settings: UserSettings) -> tuple[Path, ...]:
        with self._sessions() as session:
            roots = available_mutation_roots(RootRepository(session).list_roots(), settings)
        return tuple(sorted(roots, key=lambda path: -len(path.parts)))

    def _selections(
        self, settings: UserSettings, request: FormatConversionRequest
    ) -> tuple[ConversionOptions, ConversionPlacement]:
        location = request.location or ConversionLocation(settings.conversion_location)
        target = request.target
        quality = (
            settings.flac_compression_level
            if request.quality is None and target is ConversionTarget.FLAC
            else request.quality
        )
        if request.legacy_wav_shn:
            if not settings.lossless_conversion_enabled:
                raise ValueError("Enable the WAV and SHN preset in Settings.")
            target = ConversionTarget.FLAC
            location = (
                ConversionLocation.REPLACE
                if settings.lossless_conversion_replace_originals
                else ConversionLocation.BESIDE
            )
            quality = settings.flac_compression_level
        if request.output_root is not None:
            _assert_no_reparse_components(request.output_root)
            root = request.output_root
            recovery_root = self._recovery_root(settings)
            if recovery_root is not None and root.is_relative_to(recovery_root):
                raise ValueError("Choose an output folder outside managed recovery.")
            if location is ConversionLocation.EXPORT_ONLY and any(
                root.is_relative_to(library) for library in self._roots(settings)
            ):
                raise ValueError("Choose an export folder outside the Library.")
        return (
            ConversionOptions(
                target,
                quality,
                request.bitrate_kbps,
                request.mp3_preset,
                request.sample_rate_cap_hz,
                request.sample_bits_cap,
            ),
            ConversionPlacement(
                location,
                request.output_root,
                (
                    request.export_by_album
                    if request.export_by_album is not None
                    else (
                        location is ConversionLocation.EXPORT_ONLY
                        and settings.conversion_export_by_album
                    )
                ),
                self._recovery_root(settings) if location is ConversionLocation.REPLACE else None,
            ),
        )

    def _count_known_noops(
        self,
        request: FormatConversionRequest,
        settings: UserSettings,
        options: ConversionOptions,
        placement: ConversionPlacement,
    ) -> int | None:
        # An exact-extension Library filter needs only inventory names and root keys.
        suffix = options.target.suffix
        if (
            not request.scope.library
            or request.legacy_wav_shn
            or placement.location is not ConversionLocation.BESIDE
            or suffix == ".wav"
            or {f".{item.removeprefix('.').casefold()}" for item in request.scope.suffixes}
            != {suffix}
        ):
            return None
        roots = tuple(normalize_path(root).rstrip("\\/") + os.sep for root in self._roots(settings))
        if not roots:
            return 0
        inventory = InventoryRecordModel
        query = select(inventory.normalized_path, inventory.filename).where(
            inventory.status != "unavailable",
            func.lower(inventory.filename).endswith(suffix, autoescape=True),
        )
        with self._sessions() as session:
            rows = session.execute(query.execution_options(yield_per=4_000))
            return sum(
                1
                for path, name in rows
                if str(path).startswith(roots) and not is_hidden_or_staging_name(name)
            )

    def _candidates(
        self, request: FormatConversionRequest, settings: UserSettings
    ) -> Iterable[ConversionCandidate]:
        scope = request.scope
        roots = self._roots(settings)
        suffixes = {f".{suffix.removeprefix('.').casefold()}" for suffix in scope.suffixes}
        if request.legacy_wav_shn:
            suffixes = {".wav", ".wave", ".shn"}
        seen: set[str] = set()

        def candidate(
            path: Path,
            album_artist: str | None = None,
            artist: str | None = None,
            album: str | None = None,
        ) -> ConversionCandidate | None:
            root = next((root for root in roots if path.is_relative_to(root)), None)
            key = normalize_path(path)
            if (
                root is None
                or key in seen
                or not is_audio_name(path)
                or is_hidden_or_staging_name(path.name)
                or (suffixes and path.suffix.casefold() not in suffixes)
            ):
                return None
            seen.add(key)
            return ConversionCandidate(path, root, album_artist, artist, album)

        if scope.folder is not None:
            folder = scope.folder
            if (
                not folder.is_absolute()
                or ".." in folder.parts
                or not any(folder.is_relative_to(root) for root in roots)
            ):
                raise ValueError("Choose a folder inside an available Library root.")
            _assert_no_reparse_components(folder)
            for path in _walk_paths(folder):
                item = candidate(path)
                if item:
                    yield item
            return

        if scope.paths:
            with self._sessions() as session:
                for path in scope.paths:
                    if not path.is_absolute() or ".." in path.parts:
                        raise ValueError("Choose absolute track paths within the Library.")
                    if not any(path.is_relative_to(root) for root in roots):
                        raise ValueError("A selected track is outside the available Library roots.")
                    record = session.execute(
                        select(InventoryRecordModel).where(
                            InventoryRecordModel.normalized_path == normalize_path(path)
                        )
                    ).scalar_one_or_none()
                    item = candidate(
                        path,
                        record.album_artist if record else None,
                        record.artist if record else None,
                        record.album if record else None,
                    )
                    if item:
                        yield item
            return

        inventory = InventoryRecordModel
        query = select(
            inventory.path, inventory.album_artist, inventory.artist, inventory.album
        ).where(inventory.status != "unavailable")
        if scope.album:
            query = query.where(func.lower(inventory.album) == scope.album.lower())
            if scope.album_artist:
                query = query.where(
                    func.lower(func.coalesce(inventory.album_artist, inventory.artist))
                    == scope.album_artist.lower()
                )
        with self._sessions() as session:
            for stored_path, album_artist, artist, album in session.execute(
                query.order_by(inventory.id).execution_options(yield_per=1_000)
            ):
                item = candidate(Path(stored_path), album_artist, artist, album)
                if item:
                    yield item
        if scope.library and suffixes & {".wav", ".wave", ".shn"}:
            # The original WAV/SHN preset works even for formats an older scan never inventoried.
            for library in roots:
                for path in _walk_paths(library):
                    item = candidate(path)
                    if item:
                        yield item

    def _capacity(
        self, root: Path, count: int, size: int, *, reserve: bool = True
    ) -> RecoveryCapacityAssessment:
        return self._service._recovery_capacity(
            root, planned_file_count=count, planned_bytes=size, reserve=reserve
        )

    @staticmethod
    def _recovery_root(settings: UserSettings) -> Path | None:
        value = settings.backup_directory
        return Path(value).expanduser().absolute() if value else None

    def _retain(self, binding: _BoundConversion) -> str:
        confirmation = uuid4().hex + uuid4().hex
        now = int(datetime.now(UTC).timestamp())
        with self._sessions.begin() as session:
            session.execute(
                text(
                    "DELETE FROM format_conversion_plans "
                    "WHERE claimed_run IS NULL AND created_at < :expire"
                ),
                {"expire": now - int(_PREVIEW_TTL.total_seconds())},
            )
            session.execute(
                text(
                    "INSERT INTO format_conversion_plans "
                    "(confirmation_id, plan_document, created_at) "
                    "VALUES (:id, :plan, :now)"
                ),
                {"id": confirmation, "plan": binding.model_dump_json(), "now": now},
            )
        return confirmation

    def _load(self, confirmation: str, *, run_id: str | None = None) -> _BoundConversion:
        cutoff = int((datetime.now(UTC) - _PREVIEW_TTL).timestamp())
        with self._sessions.begin() as session:
            if run_id is None:
                row = session.execute(
                    text(
                        "SELECT plan_document, claimed_run FROM format_conversion_plans "
                        "WHERE confirmation_id = :id AND created_at >= :cutoff"
                    ),
                    {"id": confirmation, "cutoff": cutoff},
                ).first()
                if row is not None and row[1] is not None:
                    raise ValueError("This conversion preview has already been used.")
                payload = None if row is None else row[0]
            else:
                payload = session.execute(
                    text(
                        "UPDATE format_conversion_plans SET claimed_run = :run "
                        "WHERE confirmation_id = :id AND (claimed_run = :run OR "
                        "(claimed_run IS NULL AND created_at >= :cutoff)) RETURNING plan_document"
                    ),
                    {"id": confirmation, "run": run_id, "cutoff": cutoff},
                ).scalar_one_or_none()
        if payload is None:
            raise ValueError("The conversion preview expired or was already used. Preview again.")
        return _BoundConversion.model_validate_json(payload)


_ITEM_DOCUMENT = TypeAdapter(ConversionPreviewItem)
_ALBUM_DOCUMENT = TypeAdapter(tuple)


def _document(entry: JournalEntry) -> dict[str, Any]:
    return {**entry.document(), "message": what_it_says(entry)}


def _item_document(item: ConversionPreviewItem) -> dict[str, Any]:
    result = cast(dict[str, Any], _ITEM_DOCUMENT.dump_python(item, mode="json"))
    if item.audio is not None:
        result["verification"] = item.audio.verification_description
        result["tag_note"] = (
            "Copies " + ", ".join(item.tags_to_copy) + "."
            if item.tags_to_copy
            else "The new file will have no tags."
        )
        if any(name.casefold() == "artists" for name in item.unmapped_fields):
            result["song_artists_note"] = (
                "The converted file will leave out the separate artist list (ARTISTS)."
            )
    return result


def _playlist_successors(
    items: Iterable[ConversionPreviewItem],
) -> dict[Path, Path | None]:
    return {
        item.source: item.target
        for item in items
        if item.retire_source and item.target is not None and item.target != item.source
    }


def _require_reviewed_playlist_scope(
    reviewed: tuple[PlaylistEdit, ...], current: tuple[PlaylistEdit, ...]
) -> None:
    before = {
        edit.path: {(entry.before, entry.after) for entry in edit.entries} for edit in reviewed
    }
    for edit in current:
        now = {(entry.before, entry.after) for entry in edit.entries}
        if not now.issubset(before.get(edit.path, set())):
            raise ValueError("Additional playlist entries need a fresh conversion preview.")


def _tag_notes(
    path: Path, audio: ConversionAudioPlan
) -> tuple[tuple[str, ...], str | None, tuple[str, ...]]:
    tags = read_conversion_tags(path, audio.target)
    loudness = None
    if tags.loudness and audio.verification != "identical_pcm":
        loudness = "Measure new track loudness after conversion."
    return tags.unmapped, loudness, tags.names()


def _outside_reserved_folders(
    item: ConversionPreviewItem, recovery: Path | None, export_library_roots: tuple[Path, ...]
) -> ConversionPreviewItem:
    target = item.target
    if item.status == "ready" and target is not None:
        if recovery is not None and target.is_relative_to(recovery):
            return replace(
                item, status="unsupported", reason="Choose a path outside managed recovery."
            )
        if any(target.is_relative_to(root) for root in export_library_roots):
            return replace(
                item, status="unsupported", reason="Choose an export path outside the Library."
            )
    return item


def _ready_album_groups(
    preview: ConversionPreview, ready: tuple[ConversionPreviewItem, ...]
) -> tuple[ConversionAlbumCopies, ...]:
    sources = {item.source for item in ready}
    return tuple(
        replace(group, sources=owners)
        for group in preview.album_copies
        if (owners := tuple(path for path in group.sources if path in sources))
    )


def _beside_noop(path: Path, options: ConversionOptions, placement: ConversionPlacement) -> bool:
    return placement.location is ConversionLocation.BESIDE and (
        path.suffix.casefold() == options.target.suffix
    )


def _walk_paths(root: Path) -> Iterable[Path]:
    for directory, dirs, names in os.walk(root):
        dirs[:] = sorted(
            name
            for name in dirs
            if not name.startswith(".")
            and not (Path(directory) / name).is_junction()
            and not (Path(directory) / name).is_symlink()
        )
        for name in sorted(names):
            yield Path(directory) / name


def _network_stage(item: ConversionPreviewItem, recovery: Path) -> bool:
    return any(
        path is not None and is_network_path(path) for path in (item.source, item.target, recovery)
    )


def _entry_id(run_id: str, index: int) -> str:
    import hashlib

    return hashlib.sha256(f"{run_id}:{index}".encode("ascii")).hexdigest()[:32]
