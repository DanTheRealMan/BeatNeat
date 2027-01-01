"""Count and measure a frozen scope of library tracks without writing media."""

from __future__ import annotations

import json
import os
import socket
import struct
import tempfile
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence, Set
from concurrent.futures import Future, wait
from contextlib import closing, suppress
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol

from mutagen import MutagenError
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, case, false, func, or_, select, text
from sqlalchemy.sql.elements import ColumnElement

from beatneat.application.filesystem_safety import IN_USE_WINERRORS, file_in_use
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.measurement_decode import measurement_runner
from beatneat.application.measurement_revision import MeasurementRevision
from beatneat.application.metadata_mutation import MetadataMutationError, checked_source_status
from beatneat.application.overnight_measure import SCHEDULE_NAME
from beatneat.application.parallel_work import file_read_processes, ordered_map, read_slot
from beatneat.application.source_revision import Revision, SourceChangedError, source_revision
from beatneat.application.tempo_key_comparison import (
    key_tag,
    proposed_musical_tags,
    with_usual_tempo,
)
from beatneat.application.tool_run_activity import record_summary
from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.measurement_windows import DecoderWindow
from beatneat.audio.media import is_library_media_path
from beatneat.audio.musical_tags import musical_tag_write_format, read_musical_tags
from beatneat.audio.quality_analysis import (
    MEASUREMENT_DECODER_UNAVAILABLE,
    DecoderUnavailable,
    resolve_ffmpeg,
)
from beatneat.audio.tempo_signal import TempoKeyMeasurement, analyse_file, analysis_available
from beatneat.automation import run_owners
from beatneat.automation.format_conversion_operations import ConversionScope
from beatneat.automation.measure_left_out import LEFT_OUT_ARGUMENT, SongsLeftOut, songs_left_out
from beatneat.automation.runs import SCHEDULED_BY
from beatneat.automation.writer_permit import WriterPermit, WriterPermitRefused
from beatneat.db.folded_text import folded_text, text_key
from beatneat.db.inventory_scope import (
    ABSENT_AT_SCAN_REASONS,
    library_files,
    normalize_path,
    of_album,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.tempo_key_batch_repository import (
    BATCH_MEASURE,
    MOOD_BATCH_MEASURE,
    BatchTrack,
    MeasurementRestartRequired,
    SavedMeasurement,
    TempoKeyBatchRepository,
    TrackCheckpoint,
    measurement_failure_reason,
)
from beatneat.db.track_measurements import (
    MEASURABLE_SUFFIXES,
    MOOD,
    TEMPO_KEY,
    TEMPO_KEY_ALGORITHM_VERSION,
    MeasurementKind,
    MeasurementOutcome,
    TrackMeasurements,
    unmeasured,
)
from beatneat.db.writer_lease import _process_exists
from beatneat.domain.field_policies import Policy
from beatneat.domain.measurement_notes import RETAINED_NOTE

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

BATCH_PLAN: Final = "library.tempo_key.batch.plan"
# 0.8.64: the two measurements, which share the network share's read lanes while both run.
MEASURE_OPERATIONS: Final = {
    "tempo_key": BATCH_MEASURE,
    "mood": MOOD_BATCH_MEASURE,
}
BATCH_RESULTS: Final = "library.tempo_key.batch.results"
_CHECKPOINT_TRACKS: Final = 32
_DECODER_RETRY_WAIT_STEPS: Final = 5
_DECODER_RETRY_WAIT_INTERVAL: Final = 0.05
# 0.8.64 review: how long a measurement waits before it asks again for a read lane its peer holds.
LANE_WAIT_SECONDS: Final = 1.0
# 0.8.64 review: how long a stopped measurement waits for the reads it had handed to workers
# (each is told to stop: its FFmpeg ends within a second; a decode is bounded at 30 seconds). Its
# read lanes are let go only once those reads are over, even after this wait (T1013c).
READ_SETTLE_SECONDS: Final = 35.0
# The formats that can hold BPM and key tags (shared with the progress of the measurements).
_TAG_SUFFIXES: Final = MEASURABLE_SUFFIXES


class TempoKeyScope(ConversionScope):
    """Selected files, a folder tree, an album, or the library.

    ``unmeasured_only`` narrows the scope to missing or unresolved measurements of
    this kind. The schedule additionally revisits earlier tempo votes and defers
    complete failures and abstentions until the file or rule changes."""

    unmeasured_only: bool = False


class _BoundSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    bpm_policy: Policy
    key_policy: Policy
    ffmpeg: str

    @classmethod
    def from_settings(cls, settings: UserSettings) -> _BoundSettings:
        return cls(
            bpm_policy=settings.field_policy_bpm,
            key_policy=settings.field_policy_initial_key,
            ffmpeg=settings.ffmpeg_executable,
        )

    def can_suggest(self, current: Mapping[str, tuple[str, ...]]) -> bool:
        return _can_suggest(self.bpm_policy, current.get("bpm", ())) or _can_suggest(
            self.key_policy, current.get("initial_key", ())
        )


class BatchControls(Protocol):
    run_id: str
    arguments: dict[str, Any]
    segment: int
    resumed_from: str | None

    def should_stop(self) -> bool: ...

    def position_progress(self, done: int, total: int, current: str = "") -> None: ...


def continuing_measurement(controls: BatchControls) -> bool:
    """Identify a later segment of this run or a continuation with a new run ID."""

    return controls.segment > 1 or controls.resumed_from is not None


class TempoKeyBatchOperations:
    # 0.8.64: the kind of current measurement this batch records and ``unmeasured_only`` reads.
    _kind: MeasurementKind = TEMPO_KEY

    def __init__(self, service: AutomationService, *, operation: str = BATCH_MEASURE) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.store = TempoKeyBatchRepository(self.sessions, operation=operation)

    def arguments_for_measurement(
        self, scope: TempoKeyScope, *, for_nightly: bool = False
    ) -> dict[str, object]:
        settings = self.service._settings()
        self._query(scope, self._roots(settings))
        taken = self._roots(settings, continuing=for_nightly)
        left_out = self._left_out(scope, taken, for_nightly=for_nightly)
        return {
            "scope": scope.model_dump(mode="json"),
            "_tempo_key_settings": _BoundSettings.from_settings(settings).model_dump(),
            LEFT_OUT_ARGUMENT: left_out.document(),
        }

    def _left_out(
        self, scope: TempoKeyScope, roots: tuple[Path, ...], *, for_nightly: bool = False
    ) -> SongsLeftOut:
        """0.9.10: the songs of the scope that a measurement of ``roots`` does not take."""

        kind = self._kind if scope.unmeasured_only else None
        with self.sessions() as session:
            return songs_left_out(
                session, scope, roots, where=_still_open(kind, for_nightly=for_nightly)
            )

    def _never_taken(
        self,
        scope: TempoKeyScope,
        roots: tuple[Path, ...],
        controls: BatchControls,
        *,
        continuing: bool,
    ) -> dict[str, int]:
        """These songs for the result of a run. A continued run goes on with the songs that were
        chosen at its start, so it keeps the numbers of then. Earlier versions kept none."""

        if continuing:
            left_out = SongsLeftOut.kept(controls.arguments)
            return left_out.document() if left_out is not None else {}
        for_nightly = controls.arguments.get(SCHEDULED_BY) == SCHEDULE_NAME
        return self._left_out(scope, roots, for_nightly=for_nightly).document()

    def _query(
        self,
        scope: TempoKeyScope,
        roots: tuple[Path, ...],
        *,
        check_selection: bool = True,
        for_nightly: bool = False,
    ) -> Select[int]:
        with self.sessions() as session:
            library = library_files(session)
        return _scope_query(
            scope,
            roots,
            library,
            check_selection=check_selection,
            unmeasured_kind=self._kind if scope.unmeasured_only else None,
            for_nightly=for_nightly,
        )

    def _other_running(self) -> bool:
        """Whether the other measurement (mood beside tempo and key, or the reverse) has a run
        queued or running now."""

        other = MEASURE_OPERATIONS[MOOD if self._kind == TEMPO_KEY else TEMPO_KEY]
        return measurement_running(self.sessions, other)

    def _read_processes(
        self, settings: UserSettings, controls: BatchControls, *, most: int | None = None
    ) -> int:
        """The files the next segment reads at once, drawn from the read lanes shared with the
        other measurement (:data:`READ_LANES`), waiting while its peer holds them all; 0 when the
        run was asked to stop meanwhile."""

        # T1013d: while the lanes are held by reads still finishing (a stopped segment's, of
        # this run or the other measurement), the run says so (its ``waiting_for``).
        waiting = getattr(controls, "waiting", None)
        said = 0
        try:
            while True:
                processes = shared_read_processes(
                    settings,
                    self._kind,
                    other_running=self._other_running(),
                    holder=lane_holder(controls),
                    most=most,
                )
                if processes > 0 or controls.should_stop():
                    return processes
                finishing = READ_LANES.finishing()
                if waiting is not None and finishing != said:
                    said = finishing
                    waiting(finishing_note(finishing) if finishing else None)
                time.sleep(LANE_WAIT_SECONDS)
        finally:
            if waiting is not None and said:
                waiting(None)

    def plan(self, scope: TempoKeyScope) -> dict[str, Any]:
        settings = self.service._settings()
        return self._plan(
            scope,
            settings,
            candidates_enabled=_BoundSettings.from_settings(settings).can_suggest({}),
            show_current=True,
        )

    def plan_nightly(self, scope: TempoKeyScope) -> dict[str, Any]:
        """Count the schedule's next pass, which reads even protected tempo and key tags."""

        return self._plan(
            scope, self.service._settings(), candidates_enabled=True, for_nightly=True
        )

    def _plan(
        self,
        scope: TempoKeyScope,
        settings: UserSettings,
        *,
        candidates_enabled: bool,
        for_nightly: bool = False,
        show_current: bool = False,
    ) -> dict[str, Any]:
        roots = self._roots(settings)
        query = self._query(scope, roots, for_nightly=for_nightly)
        left_out = self._left_out(scope, roots, for_nightly=for_nightly)
        # Both numbers in one pass: the second pass took as long as the first (0.9.10).
        can_be_tagged = case((_suffixes(_TAG_SUFFIXES), 1))
        counts = query.with_only_columns(func.count(), func.count(can_be_tagged))
        with self.sessions() as session:
            total, possible = session.execute(counts).one()
            document: dict[str, Any] = {
                "total": total,
                "potential_count": possible if candidates_enabled else 0,
                **left_out.document(),
            }
            if show_current and scope.paths is not None and len(scope.paths) == 1:
                current = TrackMeasurements(session).tempo_for_path(scope.paths[0])
                if current is not None:
                    confidence = None
                    if current.bpm is not None and current.bpm_windows_agreeing is not None:
                        confidence = "lower" if current.bpm_windows_agreeing == 1 else "supported"
                    document["current_measurement"] = {
                        "bpm": current.bpm,
                        "initial_key": current.initial_key,
                        "windows_read": current.windows_measured,
                        "bpm_agreements": current.bpm_windows_agreeing,
                        "key_agreements": current.key_windows_agreeing,
                        "bpm_confidence": confidence,
                    }
                    if current.retained_bpm is not None:
                        document["current_measurement"]["retained_bpm"] = current.retained_bpm
                    if current.retained_initial_key is not None:
                        document["current_measurement"]["retained_initial_key"] = (
                            current.retained_initial_key
                        )
                    _mark_retained(document["current_measurement"])
        return document

    def measure(self, scope: TempoKeyScope, controls: BatchControls) -> dict[str, Any]:
        fence = admit_writes(self.service, controls)
        settings = self.service._settings()
        bound = _BoundSettings.model_validate(controls.arguments.get("_tempo_key_settings"))
        continuing = continuing_measurement(controls)
        roots, missing = self._measurement_roots(settings, controls, continuing=continuing)
        waiting = Counter(dict.fromkeys(missing, 0))
        answered: set[Path] = set()
        # Only the first segment uses this query. Continuing a durable scope never recaptures it.
        for_nightly = controls.arguments.get(SCHEDULED_BY) == SCHEDULE_NAME
        query = self._measurement_query(scope, roots, missing, for_nightly=for_nightly)
        candidates = _candidate_query(query, enabled=for_nightly or bound.can_suggest({}))
        never_taken = self._never_taken(scope, roots + missing, controls, continuing=continuing)
        run_id = controls.run_id
        self.store.prepare(run_id, controls.resumed_from, query, candidates, fence=fence)
        counts = self.store.counts(run_id)
        completed = counts.completed_count
        excluded = counts.total - counts.potential_count
        controls.position_progress(excluded + completed, counts.total)
        stopped = controls.should_stop()
        if not stopped and completed < counts.potential_count:
            if not roots and missing:
                raise missing_measurement_folders(missing)
            pages = self._pending_pages(controls, waiting, _CHECKPOINT_TRACKS)
            if not analysis_available():
                raise ValueError(
                    "Tempo and key needs the audio-analysis add-on. "
                    "Open Add or remove add-ons in Settings."
                )
            executable = resolve_ffmpeg(settings.ffmpeg_executable if continuing else bound.ffmpeg)
            if executable is None:
                raise ValueError(
                    "Choose a working FFmpeg executable before measuring tempo and key."
                )
            # T1013c: the reads still out in workers when a segment stopped; the run's lanes are
            # let go once they are over (they may outlive the run's own end).
            reads: list[Future[Any]] = []
            saved = completed
            try:
                while completed < counts.potential_count and not stopped:
                    tracks = next(pages, [])
                    if not tracks:
                        if controls.should_stop():
                            stopped = True
                            break
                        if waiting.total() == counts.potential_count - completed:
                            break
                        raise MeasurementRestartRequired(
                            "The tempo and key checkpoint is incomplete. Start over."
                        )
                    # 0.8.64: drawn again for each checkpoint, so the lanes a mood measurement
                    # beside it held come back when it ends.
                    processes = self._read_processes(settings, controls)
                    if processes == 0:
                        stopped = True
                        break
                    checkpoints: list[TrackCheckpoint] = []
                    outcomes: list[MeasurementOutcome] = []
                    page: list[tuple[BatchTrack, _MeasurementResult]] = []
                    with closing(
                        _measure_tracks(
                            tracks,
                            roots,
                            bound,
                            executable,
                            processes,
                            controls.should_stop,
                            reads=reads,
                        )
                    ) as results:
                        for track, item in zip(tracks, results, strict=False):
                            if item.status == "folder_away":
                                waiting[measurement_root(track.path, roots)] += 1
                                continue
                            if item.status == "cancelled":
                                stopped = True
                                break
                            page.append((track, item))
                            completed += 1
                            controls.position_progress(
                                excluded + completed, counts.total, str(track.path)
                            )
                            if controls.should_stop():
                                stopped = True
                                break
                    for track, item in page:
                        issue = checkpoint_issue(track, item.path, item.revision, roots)
                        if issue == "folder_away":
                            waiting[measurement_root(track.path, roots)] += 1
                            completed -= 1
                            continue
                        if issue:
                            item = _MeasurementResult(track.path, issue)
                        answered.add(measurement_root(track.path, roots))
                        checkpoint = item.checkpoint(track.ordinal)
                        checkpoints.append(checkpoint)
                        if track.inventory_id is not None:
                            outcomes.append(
                                MeasurementOutcome(
                                    track.inventory_id,
                                    track.size_bytes,
                                    track.modified_time_ns,
                                    item.status,
                                    item.bpm,
                                    key_tag(item.initial_key),
                                    checkpoint.has_suggestion,
                                    track.path,
                                    algorithm_version=item.algorithm_version,
                                    windows_measured=item.windows_read,
                                    bpm_windows_agreeing=item.bpm_agreements,
                                    key_windows_agreeing=item.key_agreements,
                                    decoder_windows=item.decoder_windows,
                                    failure_kind=item.failure_kind,
                                    returned_after_scan=track.awaiting_rescan
                                    and item.revision is not None,
                                )
                            )
                    if len(checkpoints) != len(page):
                        controls.position_progress(excluded + completed, counts.total)
                    self.store.save(
                        run_id,
                        checkpoints,
                        project=partial(record_outcomes, TEMPO_KEY, run_id, outcomes),
                        fence=fence,
                    )
                    saved = completed
                    stopped = stopped or controls.should_stop()
            except Exception:
                controls.position_progress(excluded + saved, counts.total)
                raise
            finally:
                READ_LANES.release(lane_holder(controls), after=reads)
        return (
            self._summary(
                run_id,
                stopped=stopped,
                fence=fence,
                waiting=waiting,
                scheduled=controls.arguments.get("_scheduled_by") == SCHEDULE_NAME,
                roots=roots,
                answered=answered,
            )
            | never_taken
        )

    def _summary(
        self,
        run_id: str,
        *,
        stopped: bool,
        fence: Callable[[Any], bool],
        waiting: Counter[Path],
        scheduled: bool,
        roots: tuple[Path, ...],
        answered: Set[Path],
    ) -> dict[str, Any]:
        """``answered``: the folders a song of this segment was read from. When songs of every one
        of them wait, the storage went while the run read: it ends with that reason. A folder of
        which the run has no song (the Plex folder above the Library, one measured before) says
        nothing about that. With nothing read at all, every folder that answers counts."""

        counts = self.store.counts(run_id)
        missing = tuple(root for root, count in waiting.items() if count or scheduled)
        if (
            not stopped
            and waiting.total()
            and (
                all(waiting[root] for root in (answered or roots))
                or (not scheduled and not counts.completed_count)
            )
        ):
            raise missing_measurement_folders(missing)
        result = {**asdict(counts), "stopped": stopped}
        if self._kind == TEMPO_KEY:
            retained = self.store.retained_count(run_id)
            if retained:
                result["retained_count"] = retained
        notes = []
        for field, reason in (
            ("source_changed_count", "that changed or went missing"),
            ("unavailable_count", "because the decoder was unavailable"),
        ):
            count = result[field]
            if count:
                noun = "file" if count == 1 else "files"
                notes.append(f"{count:,} {noun} {reason}")
            else:
                result.pop(field)
        if missing:
            result["missing_folders"] = [str(root) for root in missing]
            result["waiting_count"] = waiting.total()
            if not scheduled and not stopped:
                # The server continues the run once these folders answer. The folders themselves,
                # not their drive: a drive can answer while the folder is still missing.
                result.update(
                    paused=True,
                    stopped=True,
                    stop_reason="source_unreachable",
                    unreachable={"roots": [str(root) for root in missing]},
                )
        if notes or missing:
            result["left_out_note"] = " ".join(
                [
                    *(f"Left out {note}." for note in notes),
                    *(_waiting_note(root, waiting[root]) for root in missing),
                    *(["Reconnect or scan, then Continue."] if result.get("paused") else []),
                ]
            )
        if counts.unreadable_count:
            count = counts.unreadable_count
            noun = "file" if count == 1 else "files"
            result["unreadable_note"] = (
                f"{count:,} {noun} had measurement failures. "
                "Open the measurement results to see them."
            )
            notes.insert(0, result["unreadable_note"])
        if not result["stopped"] and (notes or missing):
            label = "Tempo and key" if self._kind == TEMPO_KEY else "Mood"
            summary = " ".join(
                result[key] for key in ("unreadable_note", "left_out_note") if key in result
            )
            record_summary(
                self.sessions,
                tool=label,
                title=f"{label} measurement finished",
                summary=summary.rstrip("."),
                entries=(),
                fence=fence,
            )
        return result

    def results(
        self, run_id: str, *, offset: int = 0, limit: int = 100, suggestions_only: bool = False
    ) -> dict[str, Any]:
        if offset < 0 or not 1 <= limit <= 256:
            raise ValueError("Use a non-negative results offset and a page size from 1 to 256.")
        counts = self.store.counts(run_id)
        total = counts.suggestion_count if suggestions_only else counts.completed_count
        items = (
            self.store.page(run_id, offset=offset, limit=limit, suggestions_only=suggestions_only)
            if offset < total
            else []
        )
        return {
            "run_id": run_id,
            "offset": offset,
            "total": total,
            "suggestion_count": counts.suggestion_count,
            "unreadable_count": counts.unreadable_count,
            "items": [_measurement_document(item) for item in items],
        }

    def _measurement_roots(
        self,
        settings: UserSettings,
        controls: BatchControls,
        *,
        continuing: bool,
    ) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
        for_nightly = controls.arguments.get("_scheduled_by") == SCHEDULE_NAME
        # The nightly measurement waits for a folder that is away, so it takes its songs too.
        candidates = self._roots(settings, continuing=continuing or for_nightly)
        if not for_nightly and len(candidates) <= 1:
            return candidates, ()
        missing = tuple(root for root in candidates if not _reachable_folder(root))
        return tuple(root for root in candidates if root not in missing), missing

    def _measurement_query(
        self,
        scope: TempoKeyScope,
        roots: tuple[Path, ...],
        missing: tuple[Path, ...],
        *,
        for_nightly: bool,
    ) -> Select[int]:
        # Snapshot the whole run once, even when a disk is away. Its rows stay pending.
        return self._query(scope, roots + missing, check_selection=False, for_nightly=for_nightly)

    def _pending_pages(
        self, controls: BatchControls, waiting: Counter[Path], size: int
    ) -> Iterator[list[BatchTrack]]:
        # The count done is no longer an ordinal. A resumed run can have gaps before
        # its first completed track. Walk the original ordinals once per segment.
        initial = set(waiting)
        for attempt in range(2):
            after = 0
            while tracks := self.store.pending(controls.run_id, after=after, limit=size):
                after = tracks[-1].ordinal
                if waiting:
                    if controls.should_stop():
                        return
                    available = []
                    for track in tracks:
                        folder = next((p for p in waiting if track.path.is_relative_to(p)), None)
                        if folder is None:
                            available.append(track)
                        elif not attempt or folder not in initial:
                            waiting[folder] += 1
                    tracks = available
                if tracks:
                    yield tracks
            if attempt or controls.should_stop():
                return
            # One last look at a folder lost during this pass. A recovered one
            # contributes only its unrecorded tracks, in their original order.
            back = [root for root in waiting if root not in initial and _reachable_folder(root)]
            if not back:
                return
            for root in back:
                del waiting[root]
            initial = set(waiting)

    def _roots(self, settings: UserSettings, *, continuing: bool = False) -> tuple[Path, ...]:
        with self.sessions() as session:
            configured = RootRepository(session).list_roots()
        available = available_mutation_roots(configured, settings)
        if not continuing:
            return available
        # A saved measurement only reads its original paths. A scan during an outage can
        # leave their configured root marked unavailable after the share returns.
        return tuple(dict.fromkeys((*available, *(root.path.absolute() for root in configured))))


def _contains(path: Path, roots: Sequence[Path]) -> bool:
    return (
        path.is_absolute()
        and ".." not in path.parts
        and any(path.is_relative_to(root) and path != root for root in roots)
    )


def stop_asked(stop_file: str | None) -> bool:
    """0.8.64: whether work in a worker process was told to stop (its stop file exists)."""

    return stop_file is not None and os.path.exists(stop_file)


def stop_file_in(scratch: Path | None) -> Path:
    """A new stop file's path (the file is made only when the work is told to stop)."""

    return (scratch or Path(tempfile.gettempdir())) / f"beatneat-stop-{uuid.uuid4().hex}"


def tell_to_stop(
    running: Sequence[Future[Any]],
    stop_file: Path,
    *,
    seconds: float,
    wait_for: Callable[..., Any] = wait,
) -> None:
    """0.8.64: tell the work in ``running`` to stop and wait for it up to ``seconds``. The stop
    file stays until every one of them has finished (a worker still loading or reading when the
    wait ends sees it once it gets there), then goes."""

    if not running:
        return
    with suppress(OSError):
        stop_file.parent.mkdir(parents=True, exist_ok=True)
        stop_file.touch()
    lock = threading.Lock()
    left = [len(running)]

    def finished(_future: Future[Any]) -> None:
        with lock:
            left[0] -= 1
            last = left[0] == 0
        if last:
            with suppress(OSError):
                stop_file.unlink(missing_ok=True)

    for future in running:
        future.add_done_callback(finished)
    wait_for(list(running), timeout=seconds)


def measurement_running(sessions: Any, operation: str) -> bool:
    """Whether ``operation`` has a run queued or running now. T1013c: a run whose process on
    this computer has ended counts as interrupted (as its run document says), so a crashed run
    never holds back the other measurement until a restart's recovery marks it. T1013d/T1013e:
    it counts only while its owner owns it (``automation/run_owners.owns``, the decision the
    lease holder's recovery uses too): one of this process's run managers, else the writer lease
    the run's segment runs under is the current one (a reused process number, a former writer
    or a program on another computer that stopped does not count)."""

    with sessions() as session:
        owners = session.execute(
            text(
                "SELECT owner, owner_process_id, CASE WHEN json_valid(progress_document) "
                "THEN json_extract(progress_document, '$.writer') END "
                "FROM operation_runs WHERE operation = :operation "
                "AND status IN ('queued', 'running')"
            ),
            {"operation": operation},
        ).all()
        lease = session.execute(text(run_owners.LEASE_SQL)).first() if owners else None
    host = socket.gethostname()
    return any(
        run_owners.owner_live(
            None if owner is None else str(owner),
            None if process_id is None else int(process_id),
            lease=lease,
            process_exists=_process_exists,
            host=host,
            writer=writer if isinstance(writer, str) else None,
        )
        for owner, process_id, writer in owners
    )


def finishing_note(count: int) -> dict[str, Any]:
    """T1013d: a run's ``waiting_for`` while its read lanes are held by reads still finishing."""

    return {
        "reason": "reads_finishing",
        "count": count,
        "message": f"{count:,} read{'' if count == 1 else 's'} still finishing",
    }


def admit_writes(
    service: AutomationService,
    controls: object,
    refusal: str = "Batch measurement needs the inventory writer to be available.",
) -> Callable[[Any], bool]:
    """0.8.64 review (T1013f): the writer permit a measurement's segment commits under, taken as
    it starts (``automation/writer_permit``, as a plugin run's), or a refusal when this process
    may not write. The run's progress and end are written under it too (``write_under``).
    Returns its fence, the first statement of each commit (``WriterPermit.holds_lease_in``):
    once the lease is another process's, nothing more of the segment is saved
    (``TempoKeyBatchRepository.save`` refuses) and the run is the writer's to recover."""

    permit = WriterPermit.admit(service)
    if permit is None:
        # T1013h: its own refusal: the run ends interrupted, not failed (``automation/runs``).
        raise WriterPermitRefused(refusal)
    bind = getattr(controls, "write_under", None)
    if callable(bind):
        bind(permit)
    return permit.holds_lease_in


def lane_holder(controls: object) -> str:
    """T1013c: whom a measurement's read lanes are held by: its run's segment (a Continue of the
    run is a new segment, and it waits for the reads the earlier one left out)."""

    return f"{getattr(controls, 'run_id', '')}:{getattr(controls, 'segment', 1)}"


@dataclass(frozen=True, slots=True)
class _LaneGrant:
    kind: str
    count: int
    capacity: int


class ReadLanes:
    """0.8.64: the share's read lanes as one budget for the measurements of this process (both
    run in the process that writes). Each draw replaces its holder's earlier one and is held
    until the holder draws again or lets go (:meth:`release`, when its run's segment ends, or
    once the reads it left out in workers are over): a grant is retired only so, never because a
    look at the runs missed its holder. A measurement never reads with lanes another run still
    holds, of either kind: it is given what is left (0: it waits), the other kind gives back its
    excess at its next draw (each checkpoint), and runs of the same kind take turns, in the
    order they first asked: a later one is given nothing while an earlier one still reads or
    waits."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # In the order the holders first asked (a draw again keeps its place).
        self._held: dict[str, _LaneGrant] = {}
        # T1013d: the reads each let-go holder still waits for (its grant stays meanwhile).
        self._finishing: dict[str, int] = {}

    def draw(
        self,
        holder: str,
        kind: str,
        lanes: int,
        *,
        other_running: bool,
        most: int | None = None,
        hold: bool = True,
    ) -> int:
        """The files ``holder`` (a run's segment, of ``kind``) reads at once now: all the lanes
        while the other measurement has no run, else its share (half for mood, the rest for
        tempo and key), never more than the lanes every other holder's grant leaves, nor more
        than ``most``; nothing while a holder of the same kind that asked earlier still reads
        or waits. ``other_running`` (a look at the stored runs) is a hint: a grant of the other
        kind here counts as running too. ``hold`` False only answers (nothing is held)."""

        lanes = max(1, int(lanes))
        capacity = lanes if most is None else max(0, int(most))
        with self._lock:
            others = [grant for key, grant in self._held.items() if key != holder]
            earlier = list(self._held)
            if holder in self._held:
                earlier = earlier[: earlier.index(holder)]
            waits = any(self._held[key].kind == kind for key in earlier)
            peer = next((grant for grant in others if grant.kind != kind), None)
            share = lanes
            if other_running or peer is not None:
                mood = lanes // 2
                share = mood if kind == MOOD else lanes - mood
                if peer is not None:
                    # A peer limited by its model memory cannot use its whole share.
                    share = max(share, lanes - peer.capacity)
            taken = sum(grant.count for grant in others)
            granted = 0 if waits else max(0, min(share, capacity, lanes - taken))
            if hold:
                self._held[holder] = _LaneGrant(kind, granted, capacity)
            return granted

    def release(self, holder: str, *, after: Sequence[Future[Any]] = ()) -> None:
        """Let ``holder``'s grant go: now, or (T1013c) once every read in ``after`` (those it
        left out in worker processes when it stopped) is over, however long that takes."""

        running = [future for future in after if not future.done()]
        if not running:
            with self._lock:
                self._held.pop(holder, None)
                self._finishing.pop(holder, None)
            return
        left = [len(running)]
        with self._lock:
            self._finishing[holder] = len(running)

        def finished(_future: Future[Any]) -> None:
            with self._lock:
                left[0] -= 1
                if left[0] == 0:
                    self._held.pop(holder, None)
                    self._finishing.pop(holder, None)
                elif holder in self._finishing:
                    self._finishing[holder] = left[0]

        for future in running:
            future.add_done_callback(finished)

    def finishing(self) -> int:
        """T1013d: how many reads let-go holders still wait for (their lanes stay taken until
        they are over, or until the program exits)."""

        with self._lock:
            return sum(self._finishing.values())

    def clear(self) -> None:
        with self._lock:
            self._held.clear()
            self._finishing.clear()


READ_LANES: Final = ReadLanes()


def shared_read_processes(
    settings: object,
    kind: str,
    *,
    other_running: bool,
    holder: str | None = None,
    most: int | None = None,
) -> int:
    """0.8.64: the files one measurement reads at once, drawn from the share's read lanes
    (``file_read_processes``: Worker processes and Network share: files read at once), which
    tempo and key and mood share while both run (:class:`ReadLanes`): together they never read
    more files at once than the lanes allow. With one lane, mood waits for tempo and key. A
    measurement draws as its run (``holder``) and holds the grant until it draws again or its run
    ends; without a holder this only answers."""

    return READ_LANES.draw(
        holder or kind,
        kind,
        file_read_processes(settings),
        other_running=other_running,
        most=most,
        hold=holder is not None,
    )


def record_outcomes(
    kind: MeasurementKind,
    run_id: str,
    outcomes: Sequence[MeasurementOutcome],
    session: Session,
) -> None:
    """0.8.64: keep each track's outcome as its current measurement, in the checkpoint's own
    transaction (a track whose inventory record moved on meanwhile is skipped)."""

    TrackMeasurements(session).save(kind, outcomes, run_id=run_id)


def checkpoint_issue(
    track: BatchTrack, read_path: Path, revision: Revision | None, roots: Sequence[Path]
) -> str | None:
    """Recheck the worker's source after the other reads in this page have settled.

    Keep filesystem I/O outside the writer transaction. A lost folder must leave its
    track pending, while a replaced song must inherit neither votes nor decoder errors.
    """
    if read_path != track.path:
        return "source_changed"
    if revision is None:
        return None  # No source reading, e.g. an unsupported format or a failed open.
    try:
        if revision[:2] != (track.size_bytes, track.modified_time_ns) or (
            source_revision(track.path) != revision
        ):
            return "source_changed"
    except (OSError, MetadataMutationError, SourceChangedError) as error:
        if not _reachable_folder(measurement_root(track.path, roots)):
            return "folder_away"
        return "read_failed" if file_lock_kind(track.path, error) else "source_changed"
    return None


def _scope_query(
    scope: ConversionScope,
    roots: tuple[Path, ...],
    library: Sequence[ColumnElement[bool]],
    *,
    check_selection: bool = True,
    unmeasured_kind: MeasurementKind | None = None,
    for_nightly: bool = False,
    not_found_too: bool = False,
) -> Select[int]:
    """The scope's tracks. ``library`` says which files are your library's (``library_files``): a
    run over the whole library or an album takes no other (0.9.10), a chosen song or folder only
    has to be in ``roots``. ``not_found_too``: also the ones the last scan did not find (never a
    file BeatNeat removed or renamed itself), to say how many are left out."""

    model = InventoryRecordModel
    here = model.status != "unavailable"
    if not_found_too:
        reason = model.error_message
        here = or_(here, reason.is_(None), reason.in_(("", *ABSENT_AT_SCAN_REASONS)))
    query = select(model.id).where(
        here,
        ~model.filename.startswith(".", autoescape=True),
        _suffixes(SUPPORTED_MEDIA_SUFFIXES),
        _inside(roots),
    )
    if scope.paths is not None:
        if check_selection and any(not _contains(path, roots) for path in scope.paths):
            raise ValueError("Choose tracks inside an available Library folder.")
        keys = {normalize_path(path) for path in scope.paths if _contains(path, roots)}
        chosen = func.json_each(json.dumps(sorted(keys))).table_valued("value")
        query = query.where(model.normalized_path.in_(select(chosen.c.value)))
    elif scope.folder is not None:
        if scope.folder not in roots and not _contains(scope.folder, roots):
            if check_selection:
                raise ValueError("Choose a folder inside your available Library folders.")
            return query.where(false())
        query = query.where(_under(normalize_path(scope.folder)))
    else:
        query = query.where(*library)
    if scope.album is not None:
        query = query.where(of_album(model, scope.album))
        if scope.album_artist is not None:
            query = query.where(
                text_key(func.coalesce(model.album_artist, model.artist))
                == folded_text(scope.album_artist)
            )
    if scope.suffixes:
        query = query.where(_suffixes(tuple(f".{s.lstrip('.').lower()}" for s in scope.suffixes)))
    return query.where(*_still_open(unmeasured_kind, for_nightly=for_nightly))


def _still_open(
    kind: MeasurementKind | None, *, for_nightly: bool
) -> tuple[ColumnElement[bool], ...]:
    """Only the tracks without a current measurement of ``kind`` (None: every track)."""

    if kind is None:
        return ()
    model = InventoryRecordModel
    return (unmeasured(model, (kind,), current_tempo_rule=for_nightly, unattended=for_nightly),)


def _inside(roots: Sequence[Path]) -> ColumnElement[bool]:
    return or_(*(_under(normalize_path(root)) for root in roots)) if roots else false()


def _under(key: str) -> ColumnElement[bool]:
    prefix = key.rstrip("\\/") + os.sep
    limit = prefix[:-1] + chr(ord(os.sep) + 1)
    column = InventoryRecordModel.normalized_path
    return (column >= prefix) & (column < limit)


def _suffixes(suffixes: Sequence[str] | frozenset[str]) -> ColumnElement[bool]:
    """A file name that ends with one of these. One comparison for each length: a LIKE for each
    suffix took seven times as long (0.9.10)."""

    name = InventoryRecordModel.filename
    by_length: dict[int, list[str]] = {}
    for suffix in sorted(suffixes):
        by_length.setdefault(len(suffix), []).append(suffix)
    most_first = sorted(by_length.items(), key=lambda group: -len(group[1]))
    return or_(*(func.lower(func.substr(name, -length)).in_(group) for length, group in most_first))


def _candidate_query(scope: Select[int], *, enabled: bool) -> Select[int] | None:
    return scope.where(_suffixes(_TAG_SUFFIXES)) if enabled else None


def _can_suggest(policy: Policy, current: tuple[str, ...]) -> bool:
    if not current:
        return policy in {"propose", "fill_if_empty"}
    return policy == "propose" and len(current) == 1 and bool(current[0].strip())


@dataclass(frozen=True, slots=True)
class _MeasurementResult:
    path: Path
    status: str
    bpm: float | None = None
    initial_key: str | None = None
    analysed_seconds: float = 0.0
    tag_comparison: dict[str, object] | None = None
    windows_read: int | None = None
    bpm_agreements: int | None = None
    key_agreements: int | None = None
    bpm_confidence: str | None = None
    failure_kind: str | None = None
    decoder_windows: tuple[DecoderWindow, ...] = ()
    decoder_note: str | None = None
    revision: Revision | None = None

    @property
    def algorithm_version(self) -> int:
        return TEMPO_KEY_ALGORITHM_VERSION if self.windows_read is not None else 1

    def checkpoint(self, ordinal: int) -> TrackCheckpoint:
        suggestion = bool(self.tag_comparison and self.tag_comparison.get("proposed"))
        document = {**asdict(self), "path": str(self.path)}
        document.pop("revision")
        if not self.decoder_windows:
            document.pop("decoder_windows")
        if self.decoder_note is None:
            document.pop("decoder_note")
        if self.failure_kind is None:
            document.pop("failure_kind")
        voted = self.windows_read is not None
        if voted:
            document["algorithm_version"] = self.algorithm_version
        else:
            for name in ("windows_read", "bpm_agreements", "key_agreements", "bpm_confidence"):
                del document[name]
        explain_track_failure(document)
        conclusive = voted or (
            self.status == "decode_failed"
            and self.decoder_windows
            and not any(window.timed_out or window.interrupted for window in self.decoder_windows)
        )
        return TrackCheckpoint(
            ordinal,
            self.status,
            json.dumps(document),
            suggestion,
            retain_bpm=bool(conclusive and self.bpm is None),
            retain_key=bool(conclusive and key_tag(self.initial_key) is None),
        )


def explain_track_failure(document: dict[str, Any]) -> None:
    reason = measurement_failure_reason(document.get("status", ""), document.get("failure_kind"))
    if reason is not None:
        document["reason"] = reason


def _mark_retained(document: dict[str, Any]) -> None:
    if document.get("retained_bpm") is not None or document.get("retained_initial_key") is not None:
        document["retained_note"] = RETAINED_NOTE


def _measurement_document(saved: SavedMeasurement) -> dict[str, Any]:
    document = with_usual_tempo(json.loads(saved.document))
    _mark_retained(document)
    reason = measurement_failure_reason(
        document.get("status", ""),
        document.get("failure_kind"),
        empty=saved.empty,
        scan_failed=saved.scan_failed,
        fingerprint_failure_kind=saved.fingerprint_failure_kind,
    )
    if reason is not None:
        document["reason"] = reason
    return document


def _measure_tracks(
    tracks: Sequence[BatchTrack],
    roots: tuple[Path, ...],
    settings: _BoundSettings,
    ffmpeg: str,
    processes: int,
    should_stop: Callable[[], bool],
    *,
    reads: list[Future[Any]] | None = None,
) -> Generator[_MeasurementResult]:
    measure = partial(_measure_track, roots=roots, settings=settings, ffmpeg=ffmpeg)
    if processes <= 1 or len(tracks) < 2:
        for track in tracks:
            if should_stop():
                break
            with read_slot(should_stop) as acquired:
                if not acquired:
                    return
                result = measure(track, is_cancelled=should_stop)
            yield result
    elif not should_stop():
        # On Pause or Stop no further read is handed to a worker (the map looks before each one
        # and while it waits for one), no more results are committed, and the reads already
        # handed out are told to stop and waited for a while (``_stop_reads``); they go into
        # ``reads``, whose end lets the run's read lanes go.
        stop_file = stop_file_in(None)
        yield from ordered_map(
            partial(measure, stop_file=str(stop_file)),
            tracks,
            processes=processes,
            chunk_size=1,
            window=processes,
            shared_reads=True,
            minimum_items=2,
            pause=pause_for_gui,
            on_close=partial(_stop_reads, stop_file=stop_file, reads=reads),
            on_worker_loss=lambda track, _reason: _MeasurementResult(
                track.path, "read_failed", failure_kind="worker_stopped"
            ),
            should_stop=should_stop,
        )


def _stop_reads(
    running: list[Future[Any]], *, stop_file: Path, reads: list[Future[Any]] | None
) -> None:
    """T1013c: the reads still out when a segment stopped: kept in ``reads`` (the run's lanes
    wait for them), told to stop, and waited for up to :data:`READ_SETTLE_SECONDS`. T1013e
    (ruling): one still out after that keeps its lanes until it ends or the program exits (its
    worker is never ended by force: that would leave its decoder running); the run waiting for
    them says so (:func:`finishing_note`)."""

    if reads is not None:
        reads.extend(running)
    tell_to_stop(running, stop_file, seconds=READ_SETTLE_SECONDS)


def _measure_track(
    track: BatchTrack,
    *,
    roots: tuple[Path, ...],
    settings: _BoundSettings,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
    stop_file: str | None = None,
) -> _MeasurementResult:
    if is_cancelled is None and stop_file is not None:
        # In a worker: the run's stop request is its stop file.
        is_cancelled = partial(stop_asked, stop_file)
    return retry_track_read(
        partial(
            _measure_track_once,
            track,
            roots=roots,
            settings=settings,
            ffmpeg=ffmpeg,
            is_cancelled=is_cancelled,
        ),
        lambda item: (
            retryable_track_failure(item.status, item.failure_kind)
            and not any(window.forced_mp3 for window in item.decoder_windows)
        ),
        decoder_unavailable=DecoderUnavailable,
        cancelled=is_cancelled,
        folder_away=(lambda: _MeasurementResult(track.path, "folder_away"))
        if len(roots) > 1
        else None,
    )


def _measure_track_once(
    track: BatchTrack,
    *,
    roots: tuple[Path, ...],
    settings: _BoundSettings,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None,
) -> _MeasurementResult:
    source = track.path
    if is_cancelled is not None and is_cancelled():
        return _MeasurementResult(source, "cancelled")
    if not track.current_inventory or not _contains(source, roots):
        return _MeasurementResult(source, "source_changed")
    if not is_library_media_path(source) or musical_tag_write_format(source) is None:
        return _MeasurementResult(source, "unsupported_format")
    try:
        before = source_revision(source)
        if before[:2] != (track.size_bytes, track.modified_time_ns):
            return _MeasurementResult(source, "source_changed")
        try:
            tags = _read_track_tags(source)
        except _UnreadableTrackTags:
            # A mislabeled container can still supply readable audio. Keep this diagnostic
            # independent of tag proposals and recheck the source before reporting a failure.
            require_reachable_root(source, roots)
            if kind := file_lock_kind(source):
                return _MeasurementResult(source, "read_failed", failure_kind=kind)
            decoded = _decode(source, ffmpeg, is_cancelled)
            if decoded.status == "cancelled":
                return _MeasurementResult(source, "cancelled")
            require_reachable_root(source, roots)
            if source_revision(source) != before:
                return _MeasurementResult(source, "source_changed")
            if kind := file_lock_kind(source):
                return _MeasurementResult(
                    source,
                    "read_failed",
                    failure_kind=kind,
                    decoder_windows=decoded.decoder_windows,
                )
            status = "decode_failed" if decoded.status == "decode_failed" else "tag_read_failed"
            return _MeasurementResult(
                source,
                status,
                failure_kind=decoded.failure_kind,
                decoder_windows=decoded.decoder_windows,
                revision=before,
            )
        with measurement_runner(
            source, ffmpeg=ffmpeg, expected=before, is_cancelled=is_cancelled
        ) as runner:
            result = analyse_file(
                source,
                ffmpeg=ffmpeg,
                is_cancelled=is_cancelled,
                duration_seconds=track.duration_seconds,
                runner=runner,
            )
        if result.status == "cancelled":
            return _MeasurementResult(source, "cancelled")
        if is_cancelled is not None and is_cancelled():
            # A pause can race a completed vote. The runner skips its final check on
            # cancellation, so revalidate before checkpointing that finished result.
            if result.status not in {"measured", "insufficient_signal"}:
                return _MeasurementResult(source, "cancelled")
            if source_revision(source) != before:
                return _MeasurementResult(source, "source_changed")
        if result.status == "unavailable":
            raise DecoderUnavailable(MEASUREMENT_DECODER_UNAVAILABLE)
        if result.status == "decode_failed" and (kind := file_lock_kind(source)):
            # A late lock changes the diagnosis, not how many attempts were made.
            return _MeasurementResult(
                source, "read_failed", failure_kind=kind, decoder_windows=result.decoder_windows
            )
    except (FileNotFoundError, MetadataMutationError, SourceChangedError) as error:
        require_reachable_root(source, roots)
        if kind := file_lock_kind(source, error.__cause__):
            return _MeasurementResult(source, "read_failed", failure_kind=kind)
        return _MeasurementResult(source, "source_changed")
    except OSError as error:
        require_reachable_root(source, roots)
        return _MeasurementResult(source, "read_failed", failure_kind=file_lock_kind(source, error))

    comparison: dict[str, object] = {
        "current": {field: list(values) for field, values in tags.items()},
        "proposed": {},
    }
    if result.pcm_sha256:
        try:
            proof = MeasurementRevision(before, result.pcm_sha256)
        except ValueError:
            return _MeasurementResult(source, "read_failed")
        comparison["measurement_revision"] = proof.document()
        comparison["proposed"] = proposed_musical_tags(
            tags, result, bpm_policy=settings.bpm_policy, key_policy=settings.key_policy
        )
    windows = result.windows_read
    if not windows:
        return _MeasurementResult(
            source,
            result.status,
            result.bpm,
            result.initial_key,
            result.analysed_seconds,
            comparison,
            failure_kind=result.failure_kind,
            decoder_windows=result.decoder_windows,
            decoder_note=result.decoder_note,
            revision=before,
        )
    bpm_agreements = result.bpm_agreements
    key_agreements = result.key_agreements
    if (
        windows != len(result.pcm_sha256)
        or not 1 <= windows <= windows + result.windows_failed <= 3
        or not 0 <= bpm_agreements <= windows
        or not 0 <= key_agreements <= windows
        or (result.bpm is None) != (bpm_agreements == 0)
        or (key_tag(result.initial_key) is None) != (key_agreements == 0)
        or result.status not in {"measured", "insufficient_signal"}
    ):
        return _MeasurementResult(source, "read_failed")
    return _MeasurementResult(
        source,
        result.status,
        result.bpm,
        result.initial_key,
        result.analysed_seconds,
        comparison,
        windows_read=windows,
        bpm_agreements=bpm_agreements,
        key_agreements=key_agreements,
        bpm_confidence=result.bpm_confidence,
        failure_kind=result.failure_kind,
        decoder_windows=result.decoder_windows,
        decoder_note=result.decoder_note,
        revision=before,
    )


def _decode(path: Path, ffmpeg: str, cancelled: Callable[[], bool] | None) -> TempoKeyMeasurement:
    decoded = analyse_file(path, ffmpeg=ffmpeg, is_cancelled=cancelled)
    if decoded.status == "unavailable":
        raise DecoderUnavailable(MEASUREMENT_DECODER_UNAVAILABLE)
    return decoded


class _UnreadableTrackTags(ValueError):
    """The per-file tag reader could not interpret this container."""


def _read_track_tags(path: Path) -> dict[str, tuple[str, ...]]:
    try:
        return read_musical_tags(path)
    except (MutagenError, ID3WriteError, EOFError, ValueError, struct.error) as error:
        raise _UnreadableTrackTags from error


class _MeasurementFolderUnavailable(OSError):
    """A registered folder could not be reached while attempting a track read."""


def missing_measurement_folders(folders: Sequence[Path]) -> _MeasurementFolderUnavailable:
    return _MeasurementFolderUnavailable(
        "The library folder isn't reachable yet. Reconnect or scan, then Continue. "
        + ", ".join(map(str, folders))
    )


def _waiting_note(root: Path, count: int) -> str:
    if not count:
        return f"Skipped unavailable Library folder {root}."
    songs = "1 song waits" if count == 1 else f"{count:,} songs wait"
    return f"{songs} because {root} wasn't reachable."


def file_lock_kind(path: Path, error: BaseException | None = None) -> str | None:
    if getattr(error, "winerror", None) in IN_USE_WINERRORS:
        return "file_in_use"
    try:
        checked_source_status(path)
    except (MetadataMutationError, OSError):
        return None
    return "file_in_use" if file_in_use(path) else None


def retryable_track_failure(status: str, failure_kind: str | None) -> bool:
    return (
        status in {"decode_failed", "read_failed", "tag_read_failed"} and failure_kind != "no_audio"
    )


def retry_track_read[T](
    attempt: Callable[[], T],
    failed: Callable[[T], bool],
    *,
    decoder_unavailable: type[Exception],
    cancelled: Callable[[], bool] | None,
    folder_away: Callable[[], T] | None = None,
) -> T:
    """Retry one suspect reading. Each attempt checks the stop request and source again."""

    try:
        result = attempt()
    except _MeasurementFolderUnavailable:
        if folder_away is not None:
            return folder_away()
    except decoder_unavailable:
        for _ in range(_DECODER_RETRY_WAIT_STEPS):
            if cancelled is not None and cancelled():
                break
            time.sleep(_DECODER_RETRY_WAIT_INTERVAL)
    else:
        if not failed(result):
            return result
    # A bad first reading can be followed by a folder outage on the retry.
    try:
        return attempt()
    except _MeasurementFolderUnavailable:
        if folder_away is not None:
            return folder_away()
        raise


def _reachable_folder(root: Path) -> bool:
    try:
        return root.is_dir()
    except OSError:
        return False


def measurement_root(path: Path, roots: Sequence[Path]) -> Path:
    return max((root for root in roots if path.is_relative_to(root)), key=lambda p: len(p.parts))


def require_reachable_root(path: Path, roots: Sequence[Path]) -> None:
    """Distinguish a missing file from a missing library folder after a failed read."""
    root = measurement_root(path, roots)
    if not _reachable_folder(root):
        raise _MeasurementFolderUnavailable(
            "The library folder isn't reachable yet. Reconnect or scan, then Continue."
        )


__all__ = [
    "BATCH_MEASURE",
    "BATCH_PLAN",
    "BATCH_RESULTS",
    "LANE_WAIT_SECONDS",
    "READ_LANES",
    "READ_SETTLE_SECONDS",
    "BatchControls",
    "ReadLanes",
    "TempoKeyBatchOperations",
    "TempoKeyScope",
    "admit_writes",
    "lane_holder",
    "measurement_running",
    "record_outcomes",
    "stop_asked",
    "stop_file_in",
    "tell_to_stop",
]
