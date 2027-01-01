"""Run durable, CPU-bounded batch mood measurement without changing files.

0.8.64: mood measures several tracks at once, each worker process with its own models (the CLAP
and Essentia models run on one processor thread each). Measured on a test computer (16
physical cores, a network share): one process about 4,800 tracks an hour, two 8,400, four
14,400, eight 19,700; each worker holds about 1.5 GB. :func:`mood_processes` chooses the count:
at most the share's read lanes (Worker processes and Network share: files read at once), at most
:data:`MOOD_MAX_WORKERS`, and only as many as leave :data:`MOOD_FREE_BYTES` of memory free at
:data:`MOOD_WORKER_BYTES` each. Beside a tempo and key measurement it takes half the read lanes
(``tempo_key_batch.shared_read_processes``). The workers end with each run, so their memory is
given back.

0.8.64 review: on Pause, Cancel or the window's end no further track is handed to a worker, the
wait for a result looks at the run's stop request every :data:`RESULT_POLL_SECONDS`, and the
tracks a worker is measuring are told to stop (a stop file each worker looks at, so its FFmpeg is
ended by the worker itself; the file stays until each of those tracks is over) and given
:data:`STOP_WAIT_SECONDS`. A worker's own error ends the wait at once. A run that goes down to
one track at a time ends its workers first (their models with them), and the models it then
loads here count as one worker when it goes up again. Two mood runs at once never share workers:
the second has a pool of its own, so neither run's end stops the other's workers.
"""

from __future__ import annotations

import json
import threading
import weakref
from collections import Counter, deque
from collections.abc import Callable
from concurrent.futures import Future, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import suppress
from dataclasses import replace
from functools import partial
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import func, select

from beatneat.application.metadata_mutation import MetadataMutationError, checked_source_status
from beatneat.application.overnight_measure import SCHEDULE_NAME
from beatneat.application.parallel_work import (
    WorkerPool,
    available_memory,
    file_read_processes,
    read_slot,
    submit_read,
)
from beatneat.application.source_revision import (
    SourceChangedError,
    read_source,
    require_unchanged,
)
from beatneat.audio.mood_detector import load_calibrated_mood_detector
from beatneat.audio.mood_signal import MoodDecoderUnavailable
from beatneat.automation.measure_left_out import LEFT_OUT_ARGUMENT
from beatneat.automation.mood_operations import (
    MeasuredMood,
    MoodTagReadError,
    current_mood,
    load_mood,
    measure_mood,
    mood_model_folder,
    mood_profile,
    mood_runtime,
    require_mood_enabled,
)
from beatneat.automation.runs import SCHEDULED_BY
from beatneat.automation.tempo_key_batch import (
    _CHECKPOINT_TRACKS,
    _TAG_SUFFIXES,
    READ_LANES,
    BatchControls,
    TempoKeyBatchOperations,
    TempoKeyScope,
    _contains,
    _suffixes,
    admit_writes,
    checkpoint_issue,
    continuing_measurement,
    explain_track_failure,
    file_lock_kind,
    lane_holder,
    measurement_root,
    missing_measurement_folders,
    record_outcomes,
    require_reachable_root,
    retry_track_read,
    retryable_track_failure,
    stop_asked,
    stop_file_in,
    tell_to_stop,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.left_out_files import GONE, UNREACHABLE, LeftOut
from beatneat.db.models import InventoryRecordModel
from beatneat.db.mood_observations import MoodObservations, StaleMoodSource
from beatneat.db.tempo_key_batch_repository import (
    MOOD_BATCH_MEASURE as MOOD_BATCH_MEASURE,
)
from beatneat.db.tempo_key_batch_repository import (
    BatchTrack,
    MeasurementRestartRequired,
    TrackCheckpoint,
)
from beatneat.db.track_measurements import MOOD, MeasurementKind, MeasurementOutcome

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sqlalchemy.orm import Session

    from beatneat.audio.mood_detector import CalibratedMoodDetector
    from beatneat.automation.mood_operations import MoodProfile
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

# 0.8.64: the mood workers (see the module). Eight gave 4.1 times one; more gain little.
MOOD_MAX_WORKERS: Final = 8
# Each worker's models and runtime (1.47 GB at its peak, measured; rounded up).
MOOD_WORKER_BYTES: Final = 1_600_000_000
# The memory left free for everything else while the workers run.
MOOD_FREE_BYTES: Final = 8_000_000_000
# Its own pool, ended after each run (a pool of the right size each time: an idle worker that
# loaded the models would keep them). One mood run at a time uses it (:data:`_MOOD_POOL_USER`).
MOOD_POOL: Final = WorkerPool()
_MOOD_POOL_USER: Final = threading.Lock()
# 0.8.64 review: how often the wait for a worker's result looks at the run's stop request, and
# how long the tracks the workers are measuring get to stop when it comes.
RESULT_POLL_SECONDS: Final = 0.2
STOP_WAIT_SECONDS: Final = 5.0


def mood_processes(settings: object, *, available: int | None = None) -> int:
    """How many tracks mood measures at once (see the module); 1 measures in this process."""

    memory = available_memory() if available is None else available
    by_memory = (
        MOOD_MAX_WORKERS
        if memory is None
        else max(1, (memory - MOOD_FREE_BYTES) // MOOD_WORKER_BYTES)
    )
    return max(1, min(file_read_processes(settings), by_memory, MOOD_MAX_WORKERS))


def _bound_settings(settings: UserSettings, profile: MoodProfile) -> dict[str, object]:
    return {
        "model": str(mood_model_folder(settings)),
        "ffmpeg": settings.ffmpeg_executable,
        "profile": profile.name,
    }


class MoodBatchOperations(TempoKeyBatchOperations):
    _kind: MeasurementKind = MOOD

    def __init__(self, service: AutomationService) -> None:
        super().__init__(service, operation=MOOD_BATCH_MEASURE)

    def arguments_for_measurement(
        self, scope: TempoKeyScope, *, for_nightly: bool = False
    ) -> dict[str, object]:
        settings = self.service._settings()
        require_mood_enabled()
        self._query(scope, self._roots(settings))
        taken = self._roots(settings, continuing=for_nightly)
        left_out = self._left_out(scope, taken, for_nightly=for_nightly)
        return {
            "scope": scope.model_dump(mode="json"),
            "_mood_settings": _bound_settings(settings, mood_profile()),
            LEFT_OUT_ARGUMENT: left_out.document(),
        }

    def plan(self, scope: TempoKeyScope) -> dict[str, Any]:
        settings = self.service._settings()
        return self._plan(scope, settings, candidates_enabled=True) | self._not_measured(
            scope, self._roots(settings)
        )

    def _not_measured(self, scope: TempoKeyScope, roots: tuple[Path, ...]) -> dict[str, Any]:
        """The chosen files that no measurement reads, each with its reason. Only a selection
        names its files: a folder or an album holds what the Library knows."""

        if scope.paths is None:
            return {}
        with self.sessions() as session:
            chosen = [normalize_path(path) for path in scope.paths]
            names = func.json_each(json.dumps(chosen)).table_valued("value")
            song, rule = InventoryRecordModel, LeftOut.of(session)
            # Why the last scan left a file out; None: it is there, or BeatNeat removed it.
            states = {
                str(key): (str(status), rule.reason(path, status, message))
                for key, path, status, message in session.execute(
                    select(song.normalized_path, song.path, song.status, song.error_message).where(
                        song.normalized_path.in_(select(names.c.value))
                    )
                )
            }
            query = self._query(scope, roots, check_selection=False)
            measured = set(
                session.scalars(
                    select(InventoryRecordModel.normalized_path).where(
                        InventoryRecordModel.id.in_(query.where(_suffixes(_TAG_SUFFIXES)))
                    )
                )
            )
        left = []
        for path in dict.fromkeys(scope.paths):
            if (key := normalize_path(path)) in measured:
                continue
            status, lost = states.get(key, ("unavailable", None))
            if status == "unavailable":
                reason = {GONE: "gone", UNREACHABLE: "unavailable"}.get(str(lost), "not_in_library")
            elif path.suffix.lower() not in _TAG_SUFFIXES:
                reason = "unsupported_format"
            else:
                reason = "measured_already" if scope.unmeasured_only else "not_in_library"
            left.append({"path": str(path), "status": reason})
        return {"not_measured": left} if left else {}

    def measure(self, scope: TempoKeyScope, controls: BatchControls) -> dict[str, Any]:
        # T1013f: its commits (and the run's progress and end) under the writer permit.
        fence = admit_writes(self.service, controls)
        settings = self.service._settings()
        require_mood_enabled()
        profile = mood_profile()
        continuing = continuing_measurement(controls)
        saved = controls.arguments.get("_mood_settings")
        expected = _bound_settings(settings, profile)
        if continuing and isinstance(saved, dict) and isinstance(saved.get("ffmpeg"), str):
            # Continue uses the current decoder but still checks the original model and profile.
            expected["ffmpeg"] = saved["ffmpeg"]
        if saved != expected:
            raise MeasurementRestartRequired(
                "The local mood settings changed. Start a new measurement."
            )
        roots, missing = self._measurement_roots(settings, controls, continuing=continuing)
        waiting = Counter(dict.fromkeys(missing, 0))
        answered: set[Path] = set()
        query = self._measurement_query(
            scope, roots, missing, for_nightly=controls.arguments.get(SCHEDULED_BY) == SCHEDULE_NAME
        )
        never_taken = self._never_taken(scope, roots + missing, controls, continuing=continuing)
        run_id = controls.run_id
        self.store.prepare(
            run_id,
            controls.resumed_from,
            query,
            query.where(_suffixes(_TAG_SUFFIXES)),
            fence=fence,
        )
        counts = self.store.counts(run_id)
        completed = counts.completed_count
        excluded = counts.total - counts.potential_count
        controls.position_progress(excluded + completed, counts.total)
        stopped = controls.should_stop()
        if not stopped and completed < counts.potential_count:
            if not roots and missing:
                raise missing_measurement_folders(missing)
            pages = self._pending_pages(controls, waiting, _CHECKPOINT_TRACKS)
            # As many at once as memory and the share's read lanes allow, the memory's limit
            # chosen once per run (each change of the count loads the models again).
            measure = _MoodMeasurer(
                settings,
                roots,
                controls.should_stop,
                most=mood_processes(settings),
                scratch=self.service.paths.cache_dir,
            )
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
                            "The local mood checkpoint is incomplete. Start over."
                        )
                    processes = self._read_processes(settings, controls, most=measure.most)
                    if processes == 0:
                        stopped = True
                        break
                    completed, stopped = self._measure_segment(
                        run_id,
                        tracks,
                        measure(tracks, processes),
                        controls,
                        profile.name,
                        completed,
                        excluded,
                        counts.total,
                        waiting=waiting,
                        answered=answered,
                        roots=roots,
                        fence=fence,
                    )
                    stopped = stopped or controls.should_stop()
            except Exception:
                controls.position_progress(excluded + completed, counts.total)
                raise
            finally:
                try:
                    # Its workers end with it (their reads with them), then its lanes go.
                    measure.close()
                finally:
                    READ_LANES.release(lane_holder(controls))
        return self._summary(
            run_id,
            stopped=stopped,
            fence=fence,
            waiting=waiting,
            scheduled=controls.arguments.get("_scheduled_by") == SCHEDULE_NAME,
            roots=roots,
            answered=answered,
        ) | {**never_taken, **self._not_measured(scope, roots)}

    def _measure_segment(
        self,
        run_id: str,
        tracks: Sequence[BatchTrack],
        results: Iterator[MeasuredMood],
        controls: BatchControls,
        profile: str,
        completed: int,
        excluded: int,
        total: int,
        *,
        waiting: Counter[Path],
        answered: set[Path],
        roots: tuple[Path, ...],
        fence: Callable[[Any], bool] | None = None,
    ) -> tuple[int, bool]:
        """Checkpoint one segment of tracks in order; returns the tracks done and whether the
        measurement stopped."""

        stopped = False
        checkpoints = []
        page: list[tuple[BatchTrack, MeasuredMood]] = []
        observations: list[tuple[int, MeasuredMood]] = []
        outcomes: list[MeasurementOutcome] = []
        try:
            for track in tracks:
                if controls.should_stop():
                    stopped = True
                    break
                measurement = next(results, None)
                if measurement is None:
                    stopped = True
                    break
                item = measurement.report
                if item["status"] == "folder_away":
                    waiting[measurement_root(track.path, roots)] += 1
                    continue
                if item["status"] == "cancelled":
                    stopped = True
                    break
                page.append((track, measurement))
                completed += 1
                controls.position_progress(excluded + completed, total, str(track.path))
        finally:
            close = getattr(results, "close", None)
            if close is not None:
                close()
        for track, measurement in page:
            reported = Path(measurement.report["path"])
            issue = checkpoint_issue(track, reported, measurement.revision, roots)
            if issue == "folder_away":
                waiting[measurement_root(track.path, roots)] += 1
                completed -= 1
                continue
            if issue:
                measurement = MeasuredMood({"path": str(track.path), "status": issue})
            item = measurement.report
            if measurement.reading is not None and track.inventory_id is not None:
                item["track_id"] = track.inventory_id
                observations.append((track.inventory_id, measurement))
            status = item["status"]
            answered.add(measurement_root(track.path, roots))
            explain_track_failure(item)
            comparison = item.get("tag_comparison") or {}
            suggested = bool(comparison.get("proposed")) and status == "measured"
            checkpoints.append(
                TrackCheckpoint(
                    track.ordinal,
                    status,
                    json.dumps(item),
                    bool(comparison.get("proposed")),
                )
            )
            if track.inventory_id is not None:
                outcomes.append(
                    MeasurementOutcome(
                        track.inventory_id,
                        track.size_bytes,
                        track.modified_time_ns,
                        str(status),
                        has_suggestion=suggested,
                        path=track.path,
                        decoder_windows=measurement.decoder_windows,
                        failure_kind=item.get("failure_kind"),
                        returned_after_scan=track.awaiting_rescan
                        and measurement.revision is not None,
                    )
                )
        if len(checkpoints) != len(page):
            controls.position_progress(excluded + completed, total)
        self.store.save(
            run_id,
            checkpoints,
            project=partial(_project, profile, observations, run_id, outcomes),
            fence=fence,
        )
        return completed, stopped


class _MoodMeasurer:
    """Measure a segment's tracks in order: here with the models loaded in this process (one at
    a time), or in worker processes, each with its own models (see the module). ``most`` is the
    memory's limit of tracks at once; :meth:`close` ends the workers."""

    def __init__(
        self,
        settings: UserSettings,
        roots: Sequence[Path],
        should_stop: Callable[[], bool],
        *,
        most: int = MOOD_MAX_WORKERS,
        scratch: Path | None = None,
    ) -> None:
        self._settings = settings
        self._roots = tuple(roots)
        self._should_stop = should_stop
        self._scratch = scratch
        self.most = max(1, int(most))
        self._here: tuple[CalibratedMoodDetector, str] | None = None
        self._runtime: tuple[str, tuple[Path, Path]] | None = None
        self._pool: WorkerPool | None = None
        # Lets the shared pool go (once), at :meth:`close` or when the measurer is dropped.
        self._let_go: weakref.finalize[Any, Any] | None = None

    def __call__(self, tracks: Sequence[BatchTrack], processes: int) -> Iterator[MeasuredMood]:
        processes = min(processes, self.most)
        if processes <= 1:
            return self._in_this_process(tracks)
        if self._runtime is None:
            self._runtime = mood_runtime(self._settings)
        executable, models = self._runtime
        return measure_in_workers(
            tracks,
            self._roots,
            models,
            executable,
            processes,
            worker=_track_mood_in_worker,
            should_stop=self._should_stop,
            pool=self._workers(),
            scratch=self._scratch,
        )

    def _in_this_process(self, tracks: Sequence[BatchTrack]) -> Iterator[MeasuredMood]:
        if self._here is None:
            # One at a time from now on: the workers end first, their models with them. The
            # models loaded here stay with this process, so they count as one worker later.
            self._retire()
            self._here = load_mood(self._settings)
            self.most = max(1, self.most - 1)
        detector, executable = self._here
        for track in tracks:
            if self._should_stop():
                return
            with read_slot(self._should_stop) as acquired:
                if not acquired:
                    return
                result = _track_mood(track, self._roots, detector, executable, self._should_stop)
            yield result

    def _workers(self) -> WorkerPool:
        """The run's pool: :data:`MOOD_POOL` unless another mood run uses it."""

        if self._pool is None:
            if _MOOD_POOL_USER.acquire(blocking=False):
                self._let_go = weakref.finalize(self, _MOOD_POOL_USER.release)
                self._pool = MOOD_POOL
            else:
                self._pool = WorkerPool()
        return self._pool

    def _retire(self) -> None:
        pool = self._workers()
        if pool.size:
            pool.shutdown()

    def close(self) -> None:
        """End the run's workers and let the shared pool go."""

        pool, self._pool = self._pool, None
        try:
            if pool is not None:
                pool.shutdown()
        finally:
            let_go, self._let_go = self._let_go, None
            if let_go is not None:
                let_go()


def measure_in_workers(
    tracks: Sequence[BatchTrack],
    roots: tuple[Path, ...],
    models: tuple[Path, Path],
    executable: str,
    processes: int,
    *,
    worker: Callable[..., MeasuredMood],
    should_stop: Callable[[], bool] | None = None,
    pool: WorkerPool | None = None,
    scratch: Path | None = None,
) -> Iterator[MeasuredMood]:
    """``worker`` for each track in ``pool`` (:data:`MOOD_POOL` by default), at most
    ``processes`` at once, in order. A pool of another size ends first (its workers' models with
    it). Once ``should_stop`` answers True no further track is handed out and the results stop;
    the tracks being measured are told to stop (see the module)."""

    workers = MOOD_POOL if pool is None else pool
    stopping = should_stop or _never
    if workers.size not in (0, processes):
        workers.shutdown()
    executor = workers.acquire(processes)
    if executor is None:
        raise ValueError("Mood could not start its worker processes. Set Worker processes to 1.")
    stop_file = stop_file_in(scratch)
    measure = partial(
        worker, roots=roots, models=models, executable=executable, stop_file=str(stop_file)
    )
    pending: deque[Future[MeasuredMood]] = deque()
    broken = False
    try:
        following = iter(tracks)
        for track in islice(following, processes):
            if stopping():
                break
            future = submit_read(partial(executor.submit, measure, track), stopping)
            if future is None:
                return
            pending.append(future)
        while pending:
            result = _result(pending[0], stopping)
            if result is None:
                return
            pending.popleft()
            if not stopping():
                upcoming = next(following, None)
                if upcoming is not None:
                    future = submit_read(partial(executor.submit, measure, upcoming), stopping)
                    if future is None:
                        return
                    pending.append(future)
            yield result
    except BrokenProcessPool:
        broken = True
        raise
    finally:
        # Stopped early (Pause, the window's end): the tracks not started are dropped; the ones
        # being measured are told to stop.
        _wind_down(pending, stop_file)
        workers.release(executor, broken=broken)


def _never() -> bool:
    return False


def _result(future: Future[MeasuredMood], should_stop: Callable[[], bool]) -> MeasuredMood | None:
    """The future's result, or None once the run was asked to stop while waiting for it."""

    while True:
        try:
            return future.result(timeout=RESULT_POLL_SECONDS)
        except TimeoutError:
            if future.done():
                # T1013c: finished as the wait ended (its result), or the worker's own error
                # (raised again): its outcome either way, never the wait's.
                return future.result()
            if should_stop():
                return None


def _wind_down(pending: Sequence[Future[MeasuredMood]], stop_file: Path) -> None:
    """Drop the tracks not started; tell the ones being measured to stop (the stop file stays
    until each is over), and wait for them a little (:data:`STOP_WAIT_SECONDS`)."""

    running = [future for future in pending if not future.cancel() and not future.done()]
    tell_to_stop(running, stop_file, seconds=STOP_WAIT_SECONDS, wait_for=wait)


def _track_mood_in_worker(
    track: BatchTrack,
    *,
    roots: tuple[Path, ...],
    models: tuple[Path, Path],
    executable: str,
    stop_file: str | None = None,
) -> MeasuredMood:
    """One track in a mood worker, with the models this process loaded (once: the loaders keep
    them). It stops (its FFmpeg ended) once ``stop_file`` exists."""

    detector = load_calibrated_mood_detector(*models)
    return _track_mood(track, roots, detector, executable, partial(_stop_asked, stop_file))


def _stop_asked(stop_file: str | None) -> bool:
    return stop_asked(stop_file)


def _project(
    profile: str,
    measurements: Sequence[tuple[int, MeasuredMood]],
    run_id: str,
    outcomes: Sequence[MeasurementOutcome],
    session: Session,
) -> None:
    # 0.8.64: every track's outcome is its current mood measurement (db/track_measurements).
    record_outcomes(MOOD, run_id, outcomes, session)
    observations = MoodObservations(session)
    returned = {item.track_id for item in outcomes if item.returned_after_scan}
    for track_id, measurement in measurements:
        if measurement.source is not None and measurement.reading is not None:
            # Evidence in the run stays bound to its old bytes if the inventory moved on.
            with suppress(StaleMoodSource):
                observations.save(
                    track_id,
                    measurement.source,
                    profile=profile,
                    reading=measurement.reading,
                    returned_after_scan=track_id in returned,
                )


def _track_mood(
    track: BatchTrack,
    roots: Sequence[Path],
    detector: CalibratedMoodDetector,
    executable: str,
    cancelled: Callable[[], bool],
) -> MeasuredMood:
    return retry_track_read(
        partial(_track_mood_once, track, roots, detector, executable, cancelled),
        lambda item: (
            retryable_track_failure(item.report["status"], item.report.get("failure_kind"))
            and not any(window.forced_mp3 for window in item.decoder_windows)
        ),
        decoder_unavailable=MoodDecoderUnavailable,
        cancelled=cancelled,
        folder_away=(lambda: MeasuredMood({"path": str(track.path), "status": "folder_away"}))
        if len(roots) > 1
        else None,
    )


def _track_mood_once(
    track: BatchTrack,
    roots: Sequence[Path],
    detector: CalibratedMoodDetector,
    executable: str,
    cancelled: Callable[[], bool],
) -> MeasuredMood:
    path = track.path
    if cancelled():
        # A worker reached a track after the run was asked to stop: it reads nothing.
        return MeasuredMood({"path": str(path), "status": "cancelled"})
    result = {"path": str(path), "status": "source_changed"}
    if not track.current_inventory or not _contains(path, roots):
        return MeasuredMood(result)
    expected = (track.size_bytes, track.modified_time_ns)
    try:
        before = checked_source_status(path)
        if (before.st_size, before.st_mtime_ns) != expected:
            return MeasuredMood(result)
        identity = read_source(path)
        if (identity.size_bytes, identity.modified_time_ns) != expected:
            return MeasuredMood(result)
        measurement = measure_mood(
            identity,
            current=current_mood(path),
            duration=track.duration_seconds,
            detector=detector,
            executable=executable,
            is_cancelled=cancelled,
        )
        if measurement.report["status"] == "unavailable":
            raise MoodDecoderUnavailable(str(measurement.report["reason"]))
        if measurement.report["status"] in {"source_changed", "cancelled"}:
            return measurement
        if measurement.report["status"] == "decode_failed":
            require_reachable_root(path, roots)
            require_unchanged(identity)
            if kind := file_lock_kind(path):
                # Keep the forced-reader marker so a late lock can't start a third read.
                locked = measurement.report | {"status": "read_failed", "failure_kind": kind}
                explain_track_failure(locked)
                return MeasuredMood(locked, decoder_windows=measurement.decoder_windows)
        return replace(measurement, revision=identity.revision)
    except (FileNotFoundError, MetadataMutationError, SourceChangedError) as error:
        require_reachable_root(path, roots)
        if kind := file_lock_kind(path, error.__cause__):
            return MeasuredMood(result | {"status": "read_failed", "failure_kind": kind})
        return MeasuredMood(result)
    except MoodTagReadError as error:
        require_reachable_root(path, roots)
        if kind := file_lock_kind(path, error.__cause__):
            return MeasuredMood(result | {"status": "read_failed", "failure_kind": kind})
        status = "read_failed" if isinstance(error.__cause__, OSError) else "tag_read_failed"
        return MeasuredMood(result | {"status": status})
    except (OSError, ValueError) as error:
        require_reachable_root(path, roots)
        return MeasuredMood(
            result | {"status": "read_failed", "failure_kind": file_lock_kind(path, error)}
        )
