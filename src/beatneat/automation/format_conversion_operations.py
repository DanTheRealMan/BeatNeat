"""Count a scope, keep a reviewable conversion plan, and run it once."""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import func, or_, select, text

from beatneat.application import run_capacity
from beatneat.application.companion_files import is_audio_name
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.application.format_conversion_preview import (
    ConversionAlbumCopies,
    ConversionCandidate,
    ConversionLocation,
    ConversionPlacement,
    ConversionPreview,
    ConversionPreviewItem,
    TagNotes,
    preview_format_conversion,
)
from beatneat.application.format_conversion_transactions import (
    NEW_STAYS,
    ConversionStage,
    ConversionWork,
    FormatConversionTransactions,
    new_file_left,
    taken_back,
    was_interrupted,
    what_it_says,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.metadata_mutation import _assert_no_reparse_components
from beatneat.application.move_warnings import preview_moves
from beatneat.application.original_names import lists_beside
from beatneat.application.parallel_work import read_slot
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.playlist_file_transactions import PlaylistSwap, PlaylistUpdateBatch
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
from beatneat.application.playlists_left import (
    PLAYLISTS_LEFT,
    playlists_left_from,
    playlists_result,
)
from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
from beatneat.application.song_turns import SONG_IN_USE, SongTurns, song_turn
from beatneat.application.split_activity import is_split
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import FormatConversionCodec
from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags
from beatneat.audio.lossless_codec import FfmpegCodec, LosslessCodecCancelled
from beatneat.audio.loudness import measure_loudness
from beatneat.audio.media import SUPPORTED_MEDIA_SUFFIXES, is_hidden_or_staging_name
from beatneat.audio.unsupported_audio import UNSUPPORTED_AUDIO
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.folded_text import folded_text, text_key
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.inventory_scope import SavedFolder, library_files, library_filter, of_album
from beatneat.db.left_out_files import left_out_files
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_repair_journal import JournalEntry, RepairJournal
from beatneat.db.repositories import InventoryRepository, RootRepository, normalize_path
from beatneat.domain.chapters import lost_count, lost_text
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
CONVERSION_PILOT_THRESHOLD: Final = 1_000
CONVERSION_PILOT_SIZE: Final = 50
CONVERSION_PILOT_LOCATIONS: Final = frozenset(
    {ConversionLocation.BESIDE, ConversionLocation.REPLACE}
)
_PREVIEW_TTL: Final = timedelta(hours=1)
_NOT_REACHED: Final = "The conversion stopped before this file."
# An older scan never listed these: a Library choice of them also looks in the folders.
WALKED_SUFFIXES: Final = frozenset({".wav", ".wave", ".shn"})
_PATHS_AT_ONCE: Final = 400
_AUDIO_SUFFIXES: Final = frozenset({*SUPPORTED_MEDIA_SUFFIXES, *UNSUPPORTED_AUDIO})


class _Stopped(Exception):
    """Cancel came while the files were counted or looked at."""


class ConversionScope(BaseModel):
    """Exactly one selected-file, album, folder or filtered Library scope."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Path] | None = Field(None, min_length=1)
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
    convert_matching: bool = False
    legacy_wav_shn: bool = False
    pilot_first: bool = False


class _BoundConversion(BaseModel):
    room: run_capacity.Allowance | None = None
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
    # 0.9.10: a window that did not make the plan can plan its files again.
    placement: ConversionPlacement | None = None
    convert_matching: bool = False
    preview_nonce: str = Field(default_factory=lambda: uuid4().hex)


def _verified_plan(document: str, confirmation: str) -> _BoundConversion:
    if sha256(document.encode()).hexdigest() != confirmation:
        raise ValueError("The conversion preview expired or was already used. Preview again.")
    return _BoundConversion.model_validate_json(document)


class FormatConversionOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._sessions = service.session_factory

    def plan(
        self,
        request: FormatConversionRequest,
        *,
        is_cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Count candidate paths without reading audio, in all and by their extension."""

        del progress  # nobody knows the total before the count ends
        settings = self._service._settings()
        options, placement = self._selections(settings, request)
        document: dict[str, Any] = {}
        counts = self._inventory_counts(request, settings)
        if counts is None:
            counts = Counter()
            try:
                for candidate in self._candidates(request, settings, is_cancelled):
                    counts[candidate.path.suffix.casefold()] += 1
            except _Stopped:
                counts.clear()
                document["cancelled"] = True
        else:  # 0.9.10: the records of the last scan, so also what it could not reach
            with self._sessions() as session:
                document |= left_out_files(session).document()
        total = counts.total()
        same = (
            counts[options.target.suffix] if placement.location is ConversionLocation.BESIDE else 0
        )
        return {
            "total": total,
            "potential_count": total - same,
            "same_extension_count": same,
            "extensions": dict(sorted(counts.items())),
            "target": options.target.value,
            "location": placement.location.value,
            **document,
        }

    def preview(
        self,
        request: FormatConversionRequest,
        *,
        is_cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """The plan to confirm. Stopped between two files, it keeps nothing to confirm."""

        try:
            return self._preview(request, is_cancelled, progress or (lambda *_: None))
        except _Stopped:
            return {
                "cancelled": True,
                "confirmation_id": None,
                "items": [],
                "ready_count": 0,
                "total": 0,
                "same_extension_count": 0,
                "shown": 0,
            }

    def _preview(
        self,
        request: FormatConversionRequest,
        is_cancelled: Callable[[], bool],
        progress: Callable[[int, int, str], None],
    ) -> dict[str, Any]:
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
        later: list[str] = []
        known_noops = self._count_known_noops(request, settings, options, placement)
        skipped = known_noops or 0
        scope_rows = (
            self._candidates(request, settings, is_cancelled, progress)
            if known_noops is None
            else ()
        )
        for candidate in scope_rows:
            if _beside_noop(candidate.path, options, placement):
                skipped += 1
                continue
            if request.pilot_first and len(candidates) >= CONVERSION_PILOT_THRESHOLD:
                # Beyond the threshold only the first 50 need probes. The other names are
                # inputs to fresh previews, never part of this confirmation.
                later.append(str(candidate.path))
                continue
            candidates.append(candidate)
        pilot = None
        if later:
            pilot = {
                "remaining_paths": [
                    str(candidate.path) for candidate in candidates[CONVERSION_PILOT_SIZE:]
                ]
                + later,
                "unchanged_count": skipped,
            }
            candidates = candidates[:CONVERSION_PILOT_SIZE]
            skipped = 0

        def counted() -> Iterable[ConversionCandidate]:
            for number, candidate in enumerate(candidates):
                if is_cancelled():
                    raise _Stopped
                progress(number, len(candidates), candidate.path.name)
                yield candidate
            progress(len(candidates), len(candidates), "")

        def already(path: Path, audio: ConversionAudioPlan) -> bool:
            codec.check_source(path, audio, is_cancelled)
            return not request.convert_matching and _matches_quality(path, audio, request)

        def inspect(path: Path, audio: ConversionAudioPlan) -> TagNotes:
            codec.check_fingerprint(audio)
            return _tag_notes(path, audio)

        def leave_headroom(path: Path, audio: ConversionAudioPlan) -> ConversionAudioPlan:
            try:
                return codec.leave_headroom(path, audio, is_cancelled=is_cancelled)
            except LosslessCodecCancelled:
                raise _Stopped from None

        preview = preview_format_conversion(
            counted(),
            options,
            placement,
            probe=codec.probe,
            assess_recovery=self.preview_room,
            max_path_length=settings_max_path(settings),
            inspect_tags=inspect,
            already=already,
            leave_headroom=leave_headroom,
            intake_folders=settings.intake_folders,
        )
        root = self._recovery_root(settings)
        roots = (
            self._roots(settings) if placement.location is ConversionLocation.EXPORT_ONLY else ()
        )
        safe_items = tuple(_outside_reserved_folders(item, root, roots) for item in preview.items)
        ready = tuple(item for item in safe_items if item.status == "ready")
        if ready and root is None:
            raise ValueError("Choose a recovery folder in Settings before converting files.")
        playlists, capacity = self._review(ready, root, settings)
        edits = playlists.edits
        blocked_capacity = capacity or preview.recovery_assessment
        room = (
            run_capacity.proposal(root, capacity)
            if root is not None and capacity is not None
            else None
        )
        rows = [_item_document(item) for item in safe_items]
        _name_sidecars(safe_items, rows)
        _name_lists(safe_items, rows)
        album_groups = _ready_album_groups(preview, ready)
        confirmation = None
        if ready and root is not None:
            binding = _BoundConversion(
                room=room,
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
                placement=placement,
                convert_matching=request.convert_matching,
            )
            confirmation = self._retain(binding)
        document = {
            **run_capacity.confirmation_fields(confirmation, room),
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
            "already_count": sum(item.status == "already" for item in safe_items),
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

    def _review(
        self,
        ready: tuple[ConversionPreviewItem, ...],
        root: Path | None,
        settings: UserSettings,
        *,
        kept: Sequence[ConversionPreviewItem] | None = None,
    ) -> tuple[PlaylistReview, RecoveryCapacityAssessment | None]:
        """The playlists that follow the new files, and whether every original can be kept.
        ``kept``: only these originals are copied to recovery (0.9.11)."""

        moving = _playlist_successors(ready)
        playlists = (
            review_library_playlist_review(self._sessions, moving)
            if settings.playlist_files_follow_changes
            else PlaylistReview()
        )
        require_playlist_recovery_root(playlists.edits, root)
        if not ready or root is None:
            return playlists, None
        sizes = playlist_recovery_sizes(playlists.edits, moving)
        kept = ready if kept is None else kept
        capacity = self._capacity(
            root,
            len(kept) + len(sizes),
            sum(
                item.source_identity.size_bytes for item in kept if item.source_identity is not None
            )
            + sum(sizes),
            reserve=False,  # 0.8.64: a preview reserves nothing
        )
        return playlists, capacity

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
        binding, owner = self._claim(confirmation, controls)
        require_playlist_exception_confirmation(
            confirmation, binding.playlist_problems, playlist_exception_confirmation_id
        )
        transaction = FormatConversionTransactions(self._sessions)
        settings = self._service._settings()
        items = binding.preview.items
        codec = self._codec(binding.ffmpeg_executable, binding.fpcalc_executable)
        earlier = _Earlier(transaction, owner)
        pending = [item for item in items if earlier.result(item) is None]
        if changed := self._changed_settings(binding, settings, pending):
            raise ValueError(f"{changed} Make a new conversion preview.")
        album_copies = _album_copies(binding)
        moving = _playlist_successors(pending)
        if moving and settings.playlist_files_follow_changes:
            current_playlists = review_library_playlist_review(self._sessions, moving)
            # A run that goes on asks about the files that are left only: the others' playlists
            # may be right by now, and nothing may be new.
            known = binding.playlist_problems
            if (
                any(problem not in known for problem in current_playlists.problems)
                if len(pending) < len(items)
                else current_playlists.problems != known
            ):
                raise ValueError(
                    "The local playlist problems changed. Make a new conversion preview."
                )
            _require_reviewed_playlist_scope(binding.playlist_edits, current_playlists.edits)
        playlist_batch = PlaylistUpdateBatch(binding.playlist_edits, _playlist_successors(items))
        playlist_batch.went_on(earlier.playlist_steps())
        if pending:
            self._service._require_recovery_capacity(self._room(binding, pending))
        results: list[dict[str, Any]] = []
        workers = settings.conversion_workers
        unread = [entry for entry in earlier.converted() if not self._in_library(entry)]
        moved = {**moving, **_successors(unread)}

        def stage_tags(source: Path, stage: Path, audio: ConversionAudioPlan) -> None:
            self._stage_tags(source, stage, audio, binding)

        def stage_song(work: ConversionWork) -> ConversionStage:
            with read_slot():
                return transaction.stage(
                    work, options=binding.options, codec=codec, apply_tags=stage_tags
                )

        with (
            self._service._plex_playlists().scope(
                list(moved),
                operation_kind="library.convert_formats",
                successors={
                    source: target for source, target in moved.items() if target is not None
                },
            ) as plex,
            ThreadPoolExecutor(max_workers=workers, thread_name_prefix="convert-local") as local,
            ThreadPoolExecutor(max_workers=workers, thread_name_prefix="convert-share") as share,
            SongTurns() as turns,
        ):
            for entry in unread:
                # The program ended between this file's conversion and the Library's reading of it.
                self._project(entry, undo=False)
                for source, target in _successors([entry]).items():
                    plex.moved(source, target)
            for batch in batched(enumerate(items), workers):
                ordered: list[
                    tuple[ConversionPreviewItem, JournalEntry | Future[ConversionStage]]
                ] = []
                stopped = False
                try:
                    for index, item in batch:
                        previous = earlier.result(item)
                        if previous is not None:
                            ordered.append((item, previous))
                            continue
                        if controls.should_stop():
                            stopped = True
                            break
                        free = turns.take(item.source)
                        work = transaction.begin(
                            earlier.as_it_is(item),
                            recovery_root=binding.recovery_root,
                            run_id=owner,
                            operation_id=earlier.new_id(str(controls.run_id), index),
                            companions=(*item.lyrics_copies, *album_copies.get(item.source, ())),
                            playlist_bound=playlist_batch.affects(item.source),
                        )
                        if isinstance(work, JournalEntry):
                            ordered.append((item, work))
                            continue
                        if not free:
                            refused = ConversionStage(work, None, SONG_IN_USE)
                            ordered.append(
                                (item, transaction.discard_prepared(refused, SONG_IN_USE))
                            )
                            continue
                        pool = share if _network_stage(item, binding.recovery_root) else local
                        future = pool.submit(stage_song, work)
                        ordered.append((item, future))
                    while ordered:
                        item, work_result = ordered.pop(0)
                        if isinstance(work_result, Future):
                            outcome = transaction.publish(
                                work_result.result(),
                                playlist_batch=playlist_batch,
                            )
                            if outcome.state == "COMMITTED":
                                self._project(outcome, undo=False)
                                if (new_place := moving.get(item.source)) is not None:
                                    plex.moved(item.source, new_place)
                                playlist_batch.committed(transaction.playlists.swaps(outcome))
                        else:
                            outcome = work_result
                        turns.done(item.source)
                        row = _result_document(outcome, item)
                        compare_failed_conversion(settings, self._sessions, transaction, row)
                        results.append(row)
                        controls.position_progress(len(results), len(items), str(item.source))
                except Exception:
                    _put_away(transaction, ordered)
                    raise
                if stopped:
                    break

        return {
            "items": results,
            "completed_count": len(results),
            "total": len(items),
            "stopped": len(results) < len(items),
            "playlist_carry": plex.summary(),
        }

    def _room(
        self, binding: _BoundConversion, items: Sequence[ConversionPreviewItem], **options: bool
    ) -> RecoveryCapacityAssessment:
        """The room in the recovery folder that these files and their playlists need."""

        lists = playlist_recovery_sizes(binding.playlist_edits, _playlist_successors(items))
        songs = [item.source_identity.size_bytes for item in items if item.source_identity]
        with run_capacity.allowed_for_run(binding.room):
            return self._capacity(
                binding.recovery_root, len(items) + len(lists), sum(songs) + sum(lists), **options
            )

    def _changed_settings(
        self,
        binding: _BoundConversion,
        settings: UserSettings,
        items: Sequence[ConversionPreviewItem],
    ) -> str:
        """Which setting no longer fits the confirmed plan of these files; "" when all do."""

        if self._recovery_root(settings) != binding.recovery_root:
            return "The recovery folder changed."
        roots = self._roots(settings)
        if not all(any(item.source.is_relative_to(root) for root in roots) for item in items):
            return "A source folder is no longer available in the Library."
        copies = _album_copies(binding)
        if any(
            item.source in copies and is_manual_lane(item.source.parent, settings.intake_folders)
            for item in items
        ):
            return "A source is now in an intake folder."
        if (
            _playlist_successors(items)
            and (binding.playlist_edits or binding.playlist_problems)
            and not settings.playlist_files_follow_changes
        ):
            return "The playlist setting changed."
        return ""

    def continue_problem(self, confirmation: str) -> str | None:
        """0.9.10: why a conversion that stopped can't go on now; None when it can.

        Asked before the run that goes on is stored: a run is continued only once, so one that is
        refused at its start would take the Continue with it. Read-only."""

        with self._sessions() as session:
            row = session.execute(
                text(
                    "SELECT plan_document, claimed_run FROM format_conversion_plans "
                    "WHERE confirmation_id = :id AND claimed_run IS NOT NULL"
                ),
                {"id": confirmation},
            ).first()
        if row is None:
            return None  # the run says it itself
        binding = _verified_plan(row[0], confirmation)
        transaction = FormatConversionTransactions(self._sessions)
        last = _last_entries(transaction.journal.run_entries(str(row[1])))
        middle = {place for place, entry in last.items() if transaction.is_in_the_middle(entry)}
        left = [
            item
            for item in binding.preview.items
            if (place := _place(item.source)) in middle or _is_left(last.get(place))
        ]
        folders = {path.parent for item in left for path in (item.source, item.target) if path}
        try:
            transaction.require_drives(
                last.values(), [binding.recovery_root, *folders] if left else ()
            )
        except ValueError as error:
            return str(error)
        if changed := self._changed_settings(binding, self._service._settings(), left):
            return f"{changed} Change it back, or choose Cancel and plan the files that are left."
        if not left:
            return None
        room = self._room(binding, left, reserve=False)  # the run's own check reserves
        return None if room.allowed else room.message

    def undo(self, operation_id: str) -> dict[str, Any]:
        transaction = FormatConversionTransactions(self._sessions)
        original = transaction.journal.entry(operation_id)
        if original is None:
            raise ValueError("Unknown format conversion.")
        if is_split(original.started):
            raise ValueError("This song is from an album that was split. Undo the whole split.")
        source, target = Path(original.scope), Path(original.started["target"])
        replace_original = original.started["retire_source"] is True
        with song_turn(source, target):
            current = transaction.journal.entry(operation_id)
            if current is not None and current.state == "UNDONE":
                return (
                    _document(current)
                    | new_file_left(current)
                    | {
                        "already_undone": True,
                        "undone_count": 0,
                        "complete": False,
                    }
                )
            with self._service._plex_playlists().scope(
                [target],
                operation_kind="library.convert_formats.undo",
                successors={target: source},
                moving=replace_original and target != source,
            ) as plex:
                result = transaction.undo(
                    operation_id,
                    check_capacity=lambda root, count, size: (
                        self._service._require_recovery_capacity(self._capacity(root, count, size))
                    ),
                )
                if result.state == "UNDONE":
                    self._project(result, undo=True)
                    if replace_original and target != source:
                        plex.moved(target, source)
        found = _document(result) | new_file_left(result)
        if result.state == "UNDO_FAILED":
            compare_failed_conversion(self._service._settings(), self._sessions, transaction, found)
        if result.state == "UNDONE":
            playlists = transaction.playlists.swaps(result, undo=True, required=False).edits
            found |= playlists_result(
                playlists,
                playlists_left_from(result.outcome.get(PLAYLISTS_LEFT)),
            )
        if result.state == "FAILED":
            found["message"] = taken_back(result)
        found["undone_count"] = int(result.state == "UNDONE")
        found["complete"] = result.state == "UNDONE" and not (
            found.get("new_file_missed") or found.get(PLAYLISTS_LEFT)
        )
        return found

    def _project(self, entry: JournalEntry, *, undo: bool) -> None:
        source, target = Path(entry.scope), Path(entry.started["target"])
        replaced = entry.started["retire_source"] is True
        if entry.started["enter_library"] is not True:
            return
        if (
            source == target
            and entry.started.get("write_kind") == "audio_leveling"
            and entry.outcome.get("audio_payload_sha256")
        ):
            # A playback tag edit already followed the song in the journal transaction.
            # A second scan can replace its measured duration with a container estimate.
            # Still register a new, changed or pending file through the ordinary scan.
            with self._sessions() as session:
                known = InventoryRepository(session).get_by_path(source)
            if known and known.status == "ok":
                with suppress(OSError):
                    current = source.stat()
                    if (known.size_bytes, known.modified_time_ns) == (
                        current.st_size,
                        current.st_mtime_ns,
                    ):
                        return
        if undo:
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
        # 0.9.10: a song made quieter gets level tags in any case: players then play it as loud as
        # the others.
        if audio.headroom_db or (audio.verification != "identical_pcm" and tags.loudness):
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
                raise ValueError("Choose an output folder outside the recovery folder.")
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
        counts = self._inventory_counts(request, settings)
        return None if counts is None else counts.total()

    def _inventory_counts(
        self, request: FormatConversionRequest, settings: UserSettings
    ) -> Counter[str] | None:
        """The Library's files of the last scan by extension, from their names alone; None for a
        scope whose files are looked for."""

        suffixes = {f".{item.removeprefix('.').casefold()}" for item in request.scope.suffixes}
        if not request.scope.library or request.legacy_wav_shn or suffixes & WALKED_SUFFIXES:
            return None
        counts: Counter[str] = Counter()
        roots = tuple(normalize_path(root).rstrip("\\/") + os.sep for root in self._roots(settings))
        if not roots:
            return counts
        inventory = InventoryRecordModel
        name = func.lower(inventory.filename)
        query = select(inventory.normalized_path, inventory.filename)
        if suffixes:
            query = query.where(or_(*(name.endswith(item, autoescape=True) for item in suffixes)))
        with self._sessions() as session:
            query = query.where(*library_files(session))
            for path, filename in session.execute(query.execution_options(yield_per=4_000)):
                suffix = os.path.splitext(filename)[1].casefold()
                if (
                    suffix in _AUDIO_SUFFIXES
                    and str(path).startswith(roots)
                    and not is_hidden_or_staging_name(filename)
                ):
                    counts[suffix] += 1
        return counts

    def _candidates(
        self,
        request: FormatConversionRequest,
        settings: UserSettings,
        is_cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> Iterable[ConversionCandidate]:
        scope = request.scope
        roots = self._roots(settings)
        suffixes = {f".{suffix.removeprefix('.').casefold()}" for suffix in scope.suffixes}
        if request.legacy_wav_shn:
            suffixes = set(WALKED_SUFFIXES)
        seen: set[str] = set()
        inventory = InventoryRecordModel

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
            for path in _walk_paths(folder, is_cancelled):
                item = candidate(path)
                if item:
                    yield item
            return

        if scope.paths:
            model = InventoryRecordModel
            for start, batch in enumerate(batched(scope.paths, 500)):
                if is_cancelled():
                    raise _Stopped
                if progress and len(scope.paths) > 1_000:
                    progress(start * 500, len(scope.paths), batch[0].name)
                for path in batch:
                    if not path.is_absolute() or ".." in path.parts:
                        raise ValueError("Choose absolute track paths within the Library.")
                    if not any(path.is_relative_to(root) for root in roots):
                        raise ValueError("A selected track is outside the available Library roots.")
                keys = [normalize_path(path) for path in batch]
                with self._sessions() as session:
                    facts = {
                        key: (album_artist, artist, album)
                        for key, album_artist, artist, album in session.execute(
                            select(
                                model.normalized_path, model.album_artist, model.artist, model.album
                            ).where(model.normalized_path.in_(keys))
                        )
                    }
                for path, key in zip(batch, keys, strict=True):
                    if is_cancelled():
                        raise _Stopped
                    item = candidate(path, *facts.get(key, (None, None, None)))
                    if item:
                        yield item
            return

        query = select(inventory.path, inventory.album_artist, inventory.artist, inventory.album)
        if scope.album:
            query = query.where(of_album(inventory, scope.album))
            if scope.album_artist:
                query = query.where(
                    text_key(func.coalesce(inventory.album_artist, inventory.artist))
                    == folded_text(scope.album_artist)
                )
        with self._sessions() as session:
            saved = [
                SavedFolder.of(root.path, recursive=root.recursive)
                for root in library_filter(session).scope_roots
            ]
            query = query.where(*library_files(session))
            # The first pass visits even the names that won't need a probe. Give this
            # pass its own total. The next pass starts at zero with just the candidates.
            total = 0
            if progress and scope.library:
                total = session.scalar(query.with_only_columns(func.count(inventory.id))) or 0
            records = session.execute(
                query.order_by(inventory.id).execution_options(yield_per=1_000)
            )
            for index, (stored_path, album_artist, artist, album) in enumerate(records):
                if is_cancelled():
                    raise _Stopped
                path = Path(stored_path)
                if progress and total > 1_000 and index % 512 == 0:
                    progress(index, total, path.name)
                item = candidate(path, album_artist, artist, album)
                if item:
                    yield item
        if scope.library and suffixes & WALKED_SUFFIXES:
            # The original WAV/SHN preset works even for formats an older scan never inventoried.
            for library in roots:
                for path in _walk_paths(library, is_cancelled):
                    key = normalize_path(path)
                    if saved and not any(folder.holds(key) for folder in saved):
                        continue
                    item = candidate(path)
                    if item:
                        yield item

    def preview_room(self, root: Path, count: int, size: int) -> RecoveryCapacityAssessment:
        """Keep eligible tracks for the final check including all playlist copies."""
        first = self._capacity(root, count, size, reserve=False)
        room = run_capacity.offer(root, first)
        if not room:
            return first
        with run_capacity.allowed_for_run(room):
            return self._capacity(root, count, size, reserve=False)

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

    def _retain(self, binding: BaseModel) -> str:
        document = binding.model_dump_json()
        confirmation = sha256(document.encode()).hexdigest()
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
                {"id": confirmation, "plan": document, "now": now},
            )
        return confirmation

    def _in_library(self, entry: JournalEntry) -> bool:
        """Whether the Library knows this conversion: the new file, and that the original left."""

        if entry.started["enter_library"] is not True:
            return True
        source, target = Path(entry.scope), Path(entry.started["target"])
        with self._sessions() as session:
            inventory = InventoryRepository(session)
            new, old = inventory.get_by_path(target), inventory.get_by_path(source)
            return (new is not None and new.status != "unavailable") and (
                entry.started["retire_source"] is not True
                or source == target
                or old is None
                or old.status == "unavailable"
            )

    def _claim(self, confirmation: str, controls: Any) -> tuple[_BoundConversion, str]:
        """The confirmed plan, and the run it belongs to: its files stand in the journal under it.

        A plan belongs to the run that took it first, for good. A run that was interrupted goes
        on as a new one, which names the one before it (0.9.10): that one may use the plan, and no
        other."""

        run_id = str(controls.run_id)
        binding = self._take(confirmation, run_id)
        if binding is not None:
            return binding, run_id
        with self._sessions() as session:
            row = session.execute(
                text(
                    "SELECT plan_document, claimed_run FROM format_conversion_plans "
                    "WHERE confirmation_id = :id AND claimed_run IS NOT NULL"
                ),
                {"id": confirmation},
            ).first()
        if row is None or not self._goes_on(confirmation, str(row[1]), controls):
            raise ValueError("The conversion preview expired or was already used. Preview again.")
        return _verified_plan(row[0], confirmation), str(row[1])

    def _goes_on(self, confirmation: str, owner: str, controls: Any) -> bool:
        """Whether this run continues the plan's run: each run between them was interrupted, and
        none of them works any more. A run is continued only once (``automation/runs``)."""

        before, seen = getattr(controls, "resumed_from", None), set[str]()
        while isinstance(before, str) and before not in seen:
            seen.add(before)
            try:
                run = self._service.get_operation_run(before)
            except ValueError:  # its record is gone
                return False
            if (
                run.get("operation") != CONVERSION_EXECUTE
                or run.get("status") != "interrupted"
                or (run.get("arguments") or {}).get("confirmation_id") != confirmation
            ):
                return False
            if before == owner:
                return True
            before = (run.get("progress") or {}).get("resumed_from")
        return False

    def _take(self, confirmation: str, run_id: str) -> _BoundConversion | None:
        """Take the plan for this run; None when it is too old, or another run's."""

        with self._sessions.begin() as session:
            payload = session.execute(
                text(
                    "UPDATE format_conversion_plans SET claimed_run = :run "
                    "WHERE confirmation_id = :id AND (claimed_run = :run OR "
                    "(claimed_run IS NULL AND created_at >= :cutoff)) RETURNING plan_document"
                ),
                {"id": confirmation, "run": run_id, "cutoff": _cutoff()},
            ).scalar_one_or_none()
            return None if payload is None else _verified_plan(payload, confirmation)

    def _load(self, confirmation: str) -> _BoundConversion:
        """A plan that no run has taken yet."""

        with self._sessions() as session:
            row = session.execute(
                text(
                    "SELECT plan_document, claimed_run FROM format_conversion_plans "
                    "WHERE confirmation_id = :id AND created_at >= :cutoff"
                ),
                {"id": confirmation, "cutoff": _cutoff()},
            ).first()
        if row is None:
            raise ValueError("The conversion preview expired or was already used. Preview again.")
        if row[1] is not None:
            raise ValueError("This conversion preview has already been used.")
        return _verified_plan(row[0], confirmation)


def _place(source: Path | str) -> str:
    return os.path.normcase(str(source))


def _last_entries(entries: Iterable[JournalEntry]) -> dict[str, JournalEntry]:
    """What became of each file at last. A file that was taken back is converted again."""

    return {_place(entry.scope): entry for entry in entries}


def _is_left(entry: JournalEntry | None) -> bool:
    """Whether a run that goes on converts this file."""

    return entry is None or was_interrupted(entry)


def _album_copies(binding: _BoundConversion) -> dict[Path, tuple[Any, ...]]:
    """The pictures that go with an album, by the song that takes them along."""

    return {
        group.sources[0]: group.moves for group in binding.preview.album_copies if group.sources
    }


class _Earlier:
    """What a conversion did with its files before this run went on with it.

    ``owner``: the run its journal entries stand under. The files a stopped program left in the
    middle are settled first, as each start does: finished when the new file is in its place, taken
    back otherwise. Only a file that was taken back is converted again, under an id of its own; a
    file that was converted, undone or refused stays as it is."""

    def __init__(self, transaction: FormatConversionTransactions, owner: str) -> None:
        self._transaction = transaction
        self._entries = transaction.journal.run_entries(owner)
        self._ids = {entry.entry_id for entry in self._entries}
        self._last = {
            place: transaction.settle_before_going_on(entry)
            for place, entry in _last_entries(self._entries).items()
        }
        transaction.clear_hidden(self._entries)

    def _entry(self, item: ConversionPreviewItem) -> JournalEntry | None:
        return self._last.get(_place(item.source))

    def result(self, item: ConversionPreviewItem) -> JournalEntry | None:
        """What became of a file; None when it is still to be converted."""

        entry = self._entry(item)
        return None if _is_left(entry) else entry

    def playlist_steps(self) -> Iterator[PlaylistSwap]:
        """Every playlist file that this conversion wrote, and that an Undo or a start put back."""

        for entry in self._entries:
            for undo in (False, True):
                yield from self._transaction.playlists.swaps(entry, undo=undo, required=False)

    def converted(self) -> list[JournalEntry]:
        return [entry for entry in self._last.values() if entry.state == "COMMITTED"]

    def as_it_is(self, item: ConversionPreviewItem) -> ConversionPreviewItem:
        """The file as it is now. The one that was put back from its copy has the bytes the person
        confirmed, and another time."""

        entry = self._entry(item)
        now = None if entry is None else self._transaction.original_identity(entry)
        return item if now is None else replace(item, source_identity=now)

    def new_id(self, run_id: str, index: int) -> str:
        found = _entry_id(run_id, index)
        while found in self._ids:
            found = _entry_id(found, index)
        self._ids.add(found)
        return found


def _put_away(
    transaction: FormatConversionTransactions,
    left: Iterable[tuple[ConversionPreviewItem, JournalEntry | Future[ConversionStage]]],
) -> None:
    """The conversion ends with an error: the new files that were made ahead of it are taken away,
    and their originals stay. What can't be settled now is settled at the next start."""

    for _item, work in left:
        if isinstance(work, Future):
            with suppress(Exception):
                transaction.discard_prepared(work.result(), _NOT_REACHED)


def conversion_files(sessions: SessionFactory, confirmation: str) -> dict[str, Any]:
    """What the journal knows of the conversion of one confirmed plan (0.9.10): the run that took
    the plan ("" while none did), and by file the last thing that became of it. Read-only: what a
    window says about a conversion that failed, was interrupted or got no answer."""

    with sessions() as session:
        owner = session.execute(
            text("SELECT claimed_run FROM format_conversion_plans WHERE confirmation_id = :id"),
            {"id": confirmation},
        ).scalar_one_or_none()
    if owner is None:
        return {"run_id": "", "files": []}
    entries = RepairJournal(sessions, FORMAT_CONVERSION_SPEC).run_entries(str(owner))
    return {
        "run_id": str(owner),
        "files": [
            {
                "id": entry.entry_id,
                "scope": entry.scope,
                "state": entry.state,
                "message": what_it_says(entry),
                "size_bytes": entry.outcome.get("size"),
                # Only taken back because the program ended: a run that goes on converts it.
                "again": was_interrupted(entry),
                # Undo was refused or could not finish, and the new file is at its place.
                "stays": entry.outcome.get(NEW_STAYS) is True,
            }
            for entry in _last_entries(entries).values()
        ],
    }


def confirmed_conversion(sessions: SessionFactory, confirmation: str) -> dict[str, Any] | None:
    """The files of a confirmed plan as its preview listed them, for a window that did not make it
    (0.9.10); None when the plan is gone. Read-only."""

    with sessions() as session:
        payload = session.execute(
            text("SELECT plan_document FROM format_conversion_plans WHERE confirmation_id = :id"),
            {"id": confirmation},
        ).scalar_one_or_none()
    if payload is None:
        return None
    binding = _BoundConversion.model_validate_json(payload)
    return {
        "confirmation_id": confirmation,
        "items": [_item_document(item) for item in binding.preview.items],
        "target": binding.options.target.value,
        "album_copies": _ALBUM_DOCUMENT.dump_python(binding.preview.album_copies, mode="json"),
        "request": _asked(binding),
    }


def _asked(binding: _BoundConversion) -> dict[str, Any] | None:
    """What the plan asked for, without its files; None for a plan that an older version kept."""

    placement, options = binding.placement, binding.options
    if placement is None:
        return None
    return {
        "target": options.target.value,
        "quality": options.quality,
        "convert_matching": binding.convert_matching,
        "bitrate_kbps": options.bitrate_kbps,
        "mp3_preset": options.mp3_preset and options.mp3_preset.value,
        "sample_rate_cap_hz": options.sample_rate_cap_hz,
        "sample_bits_cap": options.sample_bits_cap,
        "location": placement.location.value,
        "output_root": placement.output_root and str(placement.output_root),
        "export_by_album": placement.export_by_album,
        "cover_max_dimension": binding.cover_max_dimension,
    }


_ITEM_DOCUMENT = TypeAdapter(ConversionPreviewItem)
_ALBUM_DOCUMENT = TypeAdapter(tuple)


def _name_sidecars(items: Sequence[ConversionPreviewItem], rows: list[dict[str, Any]]) -> None:
    """Say which checksum, info and cue files beside a WAV or SHN file stay where they are."""

    from beatneat.application.lossless_conversion import lossless_sidecars

    by_folder: dict[Path, list[str]] = {}
    for item, row in zip(items, rows, strict=True):
        if item.status != "ready" or item.source.suffix.casefold() not in WALKED_SUFFIXES:
            continue
        if item.source.parent not in by_folder:
            by_folder[item.source.parent] = lossless_sidecars(item.source)
        row["sidecars"] = by_folder[item.source.parent]


def _name_lists(items: Sequence[ConversionPreviewItem], rows: list[dict[str, Any]]) -> None:
    """Say which cue and checksum files beside a song will go on naming it after it is replaced."""

    folders: dict[Path, dict[str, frozenset[str]]] = {}
    for item, row in zip(items, rows, strict=True):
        if item.status != "ready" or not item.retire_source or item.target == item.source:
            continue
        folder = item.source.parent
        if folder not in folders:
            folders[folder] = lists_beside(folder)
        name = item.source.name.casefold()
        if found := [path for path, names in folders[folder].items() if name in names]:
            row["named_in"] = found


def _document(entry: JournalEntry) -> dict[str, Any]:
    return {
        **entry.document(),
        "message": what_it_says(entry),
        "size_bytes": entry.outcome.get("size"),
    }


def compare_failed_conversion(
    settings: UserSettings,
    sessions: SessionFactory,
    transaction: FormatConversionTransactions,
    row: dict[str, Any],
) -> None:
    """Only explain a refused file. Recovery and the journal's reason always take priority."""
    from beatneat.application.external_edits import changed_file

    operation = str(row.get("operation_id") or row.get("id"))
    if row.get("state") == "UNDO_FAILED":
        expected = transaction.changed_outputs.get(operation)
    elif row.get("state") == "FAILED":
        expected = transaction.changed_sources.get(operation)
    else:
        return
    if expected is not None:
        report = changed_file(settings, sessions, expected)
        if row.get("path", report["path"]) != report["path"]:
            row["changed_path"] = report["path"]
        for key, value in report.items():
            row.setdefault(key, value)


def _result_document(entry: JournalEntry, item: ConversionPreviewItem) -> dict[str, Any]:
    """What became of a file. One that was made quieter says by how much."""

    document = _document(entry)
    if entry.state == "COMMITTED" and item.audio is not None and item.audio.headroom_db:
        document["headroom_db"] = item.audio.headroom_db
        document["message"] = (
            f"{document['message']} {-item.audio.headroom_db:.1f} dB quieter, so it doesn't clip."
        ).strip()
    return document


def _item_document(item: ConversionPreviewItem) -> dict[str, Any]:
    result = cast(
        dict[str, Any], _ITEM_DOCUMENT.dump_python(item, mode="json", exclude={"chapters"})
    )
    if item.audio is not None:
        result["chapter_picture_bytes"] = item.chapters.picture_bytes
        if item.chapters.note:
            result["chapters_note"] = item.chapters.note
        result["verification"] = item.audio.verification_description
        result["quality_loss"] = item.audio.quality_loss
        result["quality_note"] = item.audio.quality_note
        result["tag_note"] = (
            "Copies " + ", ".join(item.tags_to_copy) + "."
            if item.tags_to_copy
            else "The new file will have no tags."
        )
        for count in filter(None, map(lost_count, item.unmapped_fields)):
            result["chapters_note"] = lost_text(count)
        if any(name.casefold() == "artists" for name in item.unmapped_fields):
            result["song_artists_note"] = (
                "The converted file will leave out the separate artist list (ARTISTS)."
            )
    return result


def _cutoff() -> int:
    """Plans made before this second are too old to confirm."""

    return int((datetime.now(UTC) - _PREVIEW_TTL).timestamp())


def _successors(entries: Iterable[JournalEntry]) -> dict[Path, Path]:
    """The originals that conversions of the journal replaced, each with its new file."""

    return {
        Path(entry.scope): Path(entry.started["target"])
        for entry in entries
        if entry.started["retire_source"] is True and entry.scope != entry.started["target"]
    }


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


def _tag_notes(path: Path, audio: ConversionAudioPlan) -> TagNotes:
    tags = read_conversion_tags(path, audio.target)
    loudness = None
    if audio.headroom_db or (tags.loudness and audio.verification != "identical_pcm"):
        loudness = "Measure new track loudness after conversion."
    return TagNotes(tags.unmapped, loudness, tags.names(), tags.chapter_preview(path, audio))


def _outside_reserved_folders(
    item: ConversionPreviewItem, recovery: Path | None, export_library_roots: tuple[Path, ...]
) -> ConversionPreviewItem:
    target = item.target
    if item.status == "ready" and target is not None:
        if recovery is not None and target.is_relative_to(recovery):
            return replace(
                item, status="unsupported", reason="Choose a path outside the recovery folder."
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


def _matches_quality(
    path: Path, audio: ConversionAudioPlan, request: FormatConversionRequest
) -> bool:
    """Keep default quality. Never infer an explicit VBR preset from file size."""
    from mutagen import MutagenError

    from beatneat.audio.quality_analysis import read_header

    if audio.sample_rate_hz != audio.source_sample_rate_hz or audio.dither:
        return False
    if audio.target.suffix != path.suffix.casefold() and path.suffix.casefold() not in {
        ".aif",
        ".aifc",
        ".wave",
        ".oga",
        ".ogg",
        ".mp4",
    }:
        return False
    try:
        header = read_header(path)
    except (OSError, ValueError, MutagenError):
        return False
    target = audio.target
    if header.codec != ("vorbis" if target == ConversionTarget.OGG_VORBIS else target.value):
        return False
    if target.lossless:
        return audio.verification == "identical_pcm"
    if request.bitrate_kbps is not None:
        return header.bitrate_kbps is not None and round(header.bitrate_kbps) == audio.bitrate_kbps
    if target == ConversionTarget.MP3:
        if audio.mp3_preset == Mp3Preset.CBR_320:
            return header.bitrate_mode == "cbr" and header.bitrate_kbps == 320
        if request.mp3_preset is not None:
            preset = "-V0" if request.mp3_preset == Mp3Preset.V0 else "-V2"
            return preset in (header.encoder_settings or "").replace(" ", "").split(".")[0]
    return request.quality is None


def _beside_noop(path: Path, options: ConversionOptions, placement: ConversionPlacement) -> bool:
    return placement.location is ConversionLocation.BESIDE and (
        path.suffix.casefold() == options.target.suffix
    )


def _walk_paths(root: Path, is_cancelled: Callable[[], bool]) -> Iterable[Path]:
    for directory, dirs, names in os.walk(root):
        if is_cancelled():
            raise _Stopped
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
