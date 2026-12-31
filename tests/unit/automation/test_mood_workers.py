"""Mood measured in worker processes, and the read lanes it shares with tempo and key (0.8.64)."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.mood_worker_fixture import (
    child_worker,
    fixture_worker,
    held_read,
    stopping_read,
    stopping_worker,
)

from beatneat.application import parallel_work
from beatneat.application.parallel_work import WorkerPool, ordered_map
from beatneat.automation import mood_batch, tempo_key_batch
from beatneat.automation.measure_left_out import SongsLeftOut
from beatneat.automation.mood_batch import (
    MOOD_FREE_BYTES,
    MOOD_MAX_WORKERS,
    MOOD_POOL,
    MOOD_WORKER_BYTES,
    STOP_WAIT_SECONDS,
    measure_in_workers,
    mood_processes,
)
from beatneat.automation.mood_operations import MeasuredMood
from beatneat.automation.tempo_key_batch import (
    READ_LANES,
    READ_SETTLE_SECONDS,
    ReadLanes,
    TempoKeyScope,
    shared_read_processes,
    tell_to_stop,
)
from beatneat.config import UserSettings
from beatneat.db.tempo_key_batch_repository import BatchCounts, BatchTrack

GB = 1_000_000_000


@pytest.fixture(autouse=True)
def _fresh_lanes() -> Iterator[None]:
    READ_LANES.clear()
    yield
    READ_LANES.clear()


def _until(condition: Callable[[], bool], seconds: float = 60.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return condition()


@pytest.mark.parametrize(
    ("lanes", "available", "expected"),
    [
        (8, 22 * GB, 8),  # eight, leaving more than 8 GB free
        (8, 12 * GB, 2),  # 4 GB to spare: two workers of 1.6 GB
        (8, 6 * GB, 1),  # under the 8 GB to leave free: one, in this process
        (3, 64 * GB, 3),  # Worker processes or the share's lanes say three
        (16, 64 * GB, MOOD_MAX_WORKERS),  # more gain little
        (8, None, 8),  # memory unknown: the lanes and the cap decide
        (1, 64 * GB, 1),
    ],
)
def test_the_worker_count_follows_the_lanes_the_memory_and_the_cap(
    monkeypatch: pytest.MonkeyPatch, lanes: int, available: int | None, expected: int
) -> None:
    monkeypatch.setattr(mood_batch, "file_read_processes", lambda _settings: lanes)
    monkeypatch.setattr(mood_batch, "available_memory", lambda: available)
    assert mood_processes(SimpleNamespace()) == expected
    assert MOOD_FREE_BYTES == 8 * GB and MOOD_WORKER_BYTES == 1.6 * GB


@pytest.mark.parametrize(
    ("lanes", "tempo", "mood"),
    [(8, 4, 4), (5, 3, 2), (2, 1, 1), (1, 1, 0)],
)
def test_the_read_lanes_are_shared_while_both_measurements_run(
    monkeypatch: pytest.MonkeyPatch, lanes: int, tempo: int, mood: int
) -> None:
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: lanes)
    settings = SimpleNamespace()

    def draw(kind: str, holder: str, *, other_running: bool) -> int:
        return shared_read_processes(settings, kind, other_running=other_running, holder=holder)

    # Alone, each takes every lane; it lets them go when its run ends.
    assert draw("tempo_key", "tempo-run", other_running=False) == lanes
    READ_LANES.release("tempo-run")
    assert draw("mood", "mood-run", other_running=False) == lanes
    READ_LANES.release("mood-run")
    # Together, half for mood and the rest for tempo and key; with one lane mood waits (0).
    assert draw("tempo_key", "tempo-run", other_running=True) == tempo
    assert draw("mood", "mood-run", other_running=True) == mood
    assert tempo + mood <= lanes


def test_a_memory_limited_mood_run_returns_its_unused_read_capacity() -> None:
    lanes = tempo_key_batch.ReadLanes()
    assert lanes.draw("mood", "mood", 8, other_running=True, most=2) == 2
    assert lanes.draw("tempo", "tempo_key", 8, other_running=True) == 6
    # A larger peer request cannot take lanes that are still in use.
    assert lanes.draw("mood", "mood", 8, other_running=True, most=8) == 2
    assert lanes.draw("tempo", "tempo_key", 8, other_running=True) == 4
    assert lanes.draw("mood", "mood", 8, other_running=True, most=8) == 4


def test_single_read_lane_is_an_aggregate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # Codex T1013: with one lane both measurements were given one.
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: 1)
    settings = SimpleNamespace()
    tempo = shared_read_processes(settings, "tempo_key", other_running=True)
    mood_lanes = shared_read_processes(settings, "mood", other_running=True)
    assert tempo + mood_lanes <= 1, (tempo, mood_lanes)


def test_second_job_does_not_issue_a_new_read_while_first_owns_the_lane_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Codex T1013: a tempo segment that drew all eight lanes still holds them while mood
    # starts; mood waits (0) until tempo's next draw gives back its excess.
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: 8)
    settings = SimpleNamespace()

    def draw(kind: str, holder: str, *, other_running: bool) -> int:
        return shared_read_processes(settings, kind, other_running=other_running, holder=holder)

    before_mood = draw("tempo_key", "tempo-run", other_running=False)
    starting_mood = draw("mood", "mood-run", other_running=True)
    assert before_mood + starting_mood <= 8, (before_mood, starting_mood)
    assert starting_mood == 0
    # Tempo's next checkpoint gives back half; mood then has them.
    assert draw("tempo_key", "tempo-run", other_running=True) == 4
    assert draw("mood", "mood-run", other_running=True) == 4
    # Tempo and key ended (its run let its lanes go): mood has every lane again.
    READ_LANES.release("tempo-run")
    after_tempo = draw("mood", "mood-run", other_running=False)
    assert after_tempo == 8
    # Without a run (a question only) nothing is held.
    assert shared_read_processes(settings, "tempo_key", other_running=False) == 0
    READ_LANES.release("mood-run")
    assert shared_read_processes(settings, "tempo_key", other_running=False) == 8
    assert shared_read_processes(settings, "mood", other_running=False) == 8


def test_a_measurement_waits_for_a_lane_and_stops_while_it_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: 1)
    monkeypatch.setattr(tempo_key_batch, "LANE_WAIT_SECONDS", 0.01)
    operations = mood_batch.MoodBatchOperations.__new__(mood_batch.MoodBatchOperations)
    monkeypatch.setattr(operations, "_other_running", lambda: True)
    asked: list[int] = []

    def should_stop() -> bool:
        asked.append(1)
        return len(asked) >= 3

    controls = SimpleNamespace(run_id="b" * 32, should_stop=should_stop)
    # One lane and tempo and key running: mood waits, and stops when asked.
    assert operations._read_processes(SimpleNamespace(), controls) == 0  # type: ignore[arg-type]
    assert len(asked) == 3


def _tracks(tmp_path: Path, count: int) -> list[BatchTrack]:
    return [
        BatchTrack(index, tmp_path / f"{index:02d}.mp3", 100, 7, True, 30.0, index)
        for index in range(1, count + 1)
    ]


def test_workers_measure_in_order_each_in_its_own_process(tmp_path: Path) -> None:
    tracks = _tracks(tmp_path, 7)
    models = (tmp_path / "clap", tmp_path / "essentia")
    try:
        results = list(
            measure_in_workers(
                tracks, (tmp_path,), models, "fixture-ffmpeg", 2, worker=fixture_worker
            )
        )
        assert [item.report["path"] for item in results] == [str(track.path) for track in tracks]
        assert len({item.report["pid"] for item in results}) <= 2
        assert results[0].report["models"] == [str(model) for model in models]
        assert MOOD_POOL.size == 2
        # Stopped after the first track (Pause): the rest are dropped without an error.
        early = measure_in_workers(
            tracks, (tmp_path,), models, "fixture-ffmpeg", 2, worker=fixture_worker
        )
        assert next(early).report["path"] == str(tracks[0].path)
        early.close()
        # Another count starts a pool of that size (an idle worker would keep its models).
        assert (
            len(
                list(
                    measure_in_workers(
                        tracks[:3], (tmp_path,), models, "fixture-ffmpeg", 3, worker=fixture_worker
                    )
                )
            )
            == 3
        )
        assert MOOD_POOL.size == 3
    finally:
        MOOD_POOL.shutdown()
    assert MOOD_POOL.size == 0


def _fake_pool(size: int, submit: Callable[..., Future[MeasuredMood]] | None = None) -> Any:
    pool = SimpleNamespace(size=size)

    def shutdown(**_options: object) -> None:
        pool.size = 0

    pool.shutdown = shutdown
    pool.acquire = lambda _processes: SimpleNamespace(submit=submit)
    pool.release = lambda *_args, **_kwargs: None
    return pool


def test_parallel_mood_pause_does_not_wait_on_first_future_or_submit_a_replacement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Codex T1013: after the stop flag the iterator queued track 3, and it waited on the first
    # future without looking at the stop request.
    entered = Event()
    paused = Event()
    ended = Event()
    submitted: list[int] = []
    futures: deque[Future[MeasuredMood]] = deque()

    class WaitingFuture(Future[MeasuredMood]):
        def result(self, timeout: float | None = None) -> MeasuredMood:
            entered.set()
            return super().result(timeout)

    def submit(_fn: object, track: BatchTrack) -> Future[MeasuredMood]:
        submitted.append(track.ordinal)
        future = WaitingFuture()
        futures.append(future)
        return future

    monkeypatch.setattr(mood_batch, "MOOD_POOL", _fake_pool(2, submit))
    monkeypatch.setattr(
        mood_batch, "mood_runtime", lambda _s: ("fake-ffmpeg", (tmp_path, tmp_path))
    )
    tracks = _tracks(tmp_path, 4)
    measurer = mood_batch._MoodMeasurer(SimpleNamespace(), (tmp_path,), paused.is_set)  # type: ignore[arg-type]

    def consume() -> None:
        stream = measurer(tracks, 2)
        try:
            while not paused.is_set() and next(stream, None) is not None:
                pass
        finally:
            stream.close()
            ended.set()

    thread = Thread(target=consume)
    thread.start()
    try:
        assert entered.wait(3), "first future was never polled"
        paused.set()
        woke_promptly = ended.wait(3)
    finally:
        paused.set()
        if futures and not futures[0].done():
            futures[0].set_result(MeasuredMood({"status": "measured"}))
        thread.join(3)
        measurer.close()
    assert not thread.is_alive()
    assert woke_promptly and submitted == [1, 2], submitted


def test_switching_to_one_mood_worker_releases_the_old_models(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Codex T1013: going from two workers to one kept both workers' models resident.
    pool = _fake_pool(2)
    monkeypatch.setattr(mood_batch, "MOOD_POOL", pool)
    loaded: list[int] = []

    def load_local(_settings: object) -> tuple[object, str]:
        assert pool.size == 0, "two process-local detector copies are still resident"
        loaded.append(1)
        return object(), "fake-ffmpeg"

    monkeypatch.setattr(mood_batch, "load_mood", load_local)
    measurer = mood_batch._MoodMeasurer(  # type: ignore[arg-type]
        SimpleNamespace(), (tmp_path,), lambda: False, most=4
    )
    try:
        assert list(measurer([], 1)) == []
        assert loaded == [1]
        # The models loaded here count as one worker when it goes up again.
        assert measurer.most == 3
    finally:
        measurer.close()


def test_two_mood_runs_at_once_never_share_or_end_each_others_workers(tmp_path: Path) -> None:
    settings = SimpleNamespace()
    first = mood_batch._MoodMeasurer(settings, (tmp_path,), lambda: False)  # type: ignore[arg-type]
    second = mood_batch._MoodMeasurer(settings, (tmp_path,), lambda: False)  # type: ignore[arg-type]
    try:
        assert first._workers() is MOOD_POOL
        assert second._workers() is not MOOD_POOL
        second.close()
        # The first run's pool is still its own; once it ends, the next run has the shared one.
        assert first._workers() is MOOD_POOL
        first.close()
        third = mood_batch._MoodMeasurer(settings, (tmp_path,), lambda: False)  # type: ignore[arg-type]
        assert third._workers() is MOOD_POOL
        third.close()
    finally:
        first.close()
        second.close()


def test_a_stop_tells_the_tracks_being_measured_to_stop(tmp_path: Path) -> None:
    """The workers' own FFmpeg ends: each worker sees the stop file and returns."""

    tracks = _tracks(tmp_path, 4)
    models = (tmp_path / "clap", tmp_path / "essentia")
    scratch = tmp_path / "scratch"
    stop = Event()
    results: list[MeasuredMood] = []
    stream = measure_in_workers(
        tracks,
        (tmp_path,),
        models,
        "fixture-ffmpeg",
        2,
        worker=stopping_worker,
        should_stop=stop.is_set,
        scratch=scratch,
    )
    thread = Thread(target=lambda: results.extend(stream))
    thread.start()
    try:
        assert _until(lambda: all((tmp_path / f"started-{n}").exists() for n in (1, 2)))
        stop.set()
        thread.join(STOP_WAIT_SECONDS + 10)
        assert not thread.is_alive()
        assert results == []
        assert all((tmp_path / f"stopped-{n}").exists() for n in (1, 2))
        assert not (tmp_path / "started-3").exists()
        # The stop file goes in the last worker's done callback, which runs just after the wait
        # for the workers returned (a future wakes its waiters first): within moments.
        assert _until(lambda: not scratch.exists() or not any(scratch.iterdir()), seconds=10.0)
    finally:
        stop.set()
        thread.join(STOP_WAIT_SECONDS + 10)
        MOOD_POOL.shutdown()


# ---- Codex T1013b -------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["tempo_key", "mood"])
def test_two_runs_of_the_same_kind_share_the_read_budget(kind: str) -> None:
    lanes = ReadLanes()
    first = lanes.draw("first", kind, 4, other_running=False)
    second = lanes.draw("second", kind, 4, other_running=False)
    assert first == 4 and second == 0, (first, second)
    # The second waits until the first ends.
    lanes.release("first")
    assert lanes.draw("second", kind, 4, other_running=False) == 4


def test_stale_peer_snapshot_cannot_discard_an_existing_live_grant() -> None:
    lanes = ReadLanes()
    # Tempo looked at the runs before mood existed; mood started and took its half before tempo
    # drew with that older look: the live grant still counts.
    mood = lanes.draw("mood-run", "mood", 8, other_running=True)
    tempo = lanes.draw("tempo-run", "tempo_key", 8, other_running=False)
    assert mood == 4 and mood + tempo <= 8, (mood, tempo)


def test_one_lane_is_returned_when_its_holder_exits() -> None:
    lanes = ReadLanes()
    assert lanes.draw("tempo-run", "tempo_key", 1, other_running=False) == 1
    assert lanes.draw("mood-run", "mood", 1, other_running=True) == 0
    lanes.release("tempo-run")
    assert lanes.draw("mood-run", "mood", 1, other_running=False) == 1


def test_completed_worker_timeout_is_not_mistaken_for_polling() -> None:
    future: Future[MeasuredMood] = Future()
    future.set_exception(TimeoutError("worker timed out reading local data"))
    polls: list[int] = []

    def bounded_stop() -> bool:
        polls.append(1)
        return len(polls) >= 2

    with pytest.raises(TimeoutError, match="worker timed out"):
        mood_batch._result(future, bounded_stop)
    assert polls == []


def test_cancel_during_initial_dispatch_stops_queuing_more_tracks(tmp_path: Path) -> None:
    submitted: list[int] = []

    def submit(_measure: object, track: BatchTrack) -> Future[MeasuredMood]:
        submitted.append(track.ordinal)
        future: Future[MeasuredMood] = Future()
        future.set_result(MeasuredMood({"status": "measured"}))
        return future

    pool = _fake_pool(2, submit)
    tracks = [BatchTrack(n, tmp_path / f"{n}.mp3", 100, 7, True, None, n) for n in range(3)]
    stream = measure_in_workers(
        tracks,
        (tmp_path,),
        (tmp_path, tmp_path),
        "fake-ffmpeg",
        2,
        worker=fixture_worker,
        should_stop=lambda: bool(submitted),
        pool=pool,
        scratch=tmp_path,
    )
    assert len(list(stream)) == 1
    assert submitted == [0]


def test_stop_marker_remains_visible_to_an_unfinished_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "synthetic-stop"
    future: Future[MeasuredMood] = Future()
    assert future.set_running_or_notify_cancel()

    def bounded_wait(futures: list[Future[MeasuredMood]], *, timeout: float) -> object:
        assert futures == [future]
        assert timeout == STOP_WAIT_SECONDS
        assert marker.exists()
        # A worker still loading its models when the wait ends looks at the marker later.
        return SimpleNamespace(done=set(), not_done={future})

    monkeypatch.setattr(mood_batch, "wait", bounded_wait)
    mood_batch._wind_down([future], marker)
    assert mood_batch._stop_asked(str(marker))
    # Once the worker is done, the marker goes.
    future.set_result(MeasuredMood({"status": "cancelled"}))
    assert not marker.exists()


def test_a_stop_ends_the_workers_own_ffmpeg(tmp_path: Path) -> None:
    """A worker's child process (FFmpeg in production) is ended by the worker itself when the
    run is told to stop: its heartbeat stops."""

    tracks = _tracks(tmp_path, 3)
    models = (tmp_path / "clap", tmp_path / "essentia")
    stop = Event()
    results: list[MeasuredMood] = []
    stream = measure_in_workers(
        tracks,
        (tmp_path,),
        models,
        "fixture-ffmpeg",
        2,
        worker=child_worker,
        should_stop=stop.is_set,
        scratch=tmp_path / "scratch",
    )
    thread = Thread(target=lambda: results.extend(stream))
    thread.start()
    beats = [tmp_path / f"heartbeat-{n}" for n in (1, 2)]
    try:
        assert _until(lambda: all(beat.exists() and beat.read_text() for beat in beats))
        stop.set()
        thread.join(STOP_WAIT_SECONDS + 10)
        assert not thread.is_alive()
        assert all((tmp_path / f"ended-{n}").exists() for n in (1, 2))
        first = [beat.read_text() for beat in beats]
        time.sleep(0.5)
        assert [beat.read_text() for beat in beats] == first, "a child process is still alive"
    finally:
        stop.set()
        thread.join(STOP_WAIT_SECONDS + 10)
        MOOD_POOL.shutdown()


def test_ordered_map_hands_the_running_reads_to_on_close_before_letting_go(
    tmp_path: Path,
) -> None:
    """0.8.64 review: a tempo and key measurement that stops tells the reads it handed to
    workers to stop and waits for them, so its read lanes are let go only once they are over."""

    pool = WorkerPool()
    stop_file = tmp_path / "read-stop"
    handed: list[int] = []

    def on_close(running: list[Future[object]]) -> None:
        handed.append(len(running))
        tell_to_stop(running, stop_file, seconds=30.0)
        assert all(future.done() for future in running)

    reads = ordered_map(
        partial(stopping_read, folder=str(tmp_path), stop_file=str(stop_file)),
        [1, 2, 3, 4],
        processes=2,
        chunk_size=1,
        window=2,
        pool=pool,
        minimum_items=2,
        on_close=on_close,
    )
    try:
        assert next(reads) == 1
        reads.close()
        assert handed and handed[0] >= 1
        assert (tmp_path / "stopped-2").exists()
        # Future.wait can return before the last done callback removes the stop marker.
        deadline = time.monotonic() + 5.0
        while stop_file.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not stop_file.exists()
        assert not (tmp_path / "started-4").exists()
    finally:
        pool.shutdown()


def test_tempo_reads_in_workers_are_told_to_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_map(function: Any, items: Any, **options: Any) -> Any:
        seen.update(function=function, **options)
        yield from ()

    monkeypatch.setattr(tempo_key_batch, "ordered_map", fake_map)
    tracks = _tracks(tmp_path, 3)
    settings = tempo_key_batch._BoundSettings(
        bpm_policy="fill_if_empty", key_policy="fill_if_empty", ffmpeg="ffmpeg"
    )

    def never() -> bool:
        return False

    results = tempo_key_batch._measure_tracks(
        tracks, (tmp_path,), settings, "fixture-ffmpeg", 2, never
    )
    assert list(results) == []
    stop_file = seen["function"].keywords["stop_file"]
    # T1013c: the map looks at the stop request before each read it hands out and while it
    # waits for one; the reads still out when it ends are told to stop.
    assert seen["should_stop"] is never
    assert seen["on_close"].keywords["stop_file"] == Path(stop_file)
    # A read handed to a worker after the stop reads nothing.
    Path(stop_file).touch()
    try:
        assert seen["function"](tracks[0]).status == "cancelled"
    finally:
        Path(stop_file).unlink()


# ---- Codex T1013c -------------------------------------------------------------------------------
class _SharedPool:
    """The shared pool's stand-in: hands out ``executor``, counts the times it is let go."""

    def __init__(self, executor: Any) -> None:
        self.executor = executor
        self.releases = 0

    def acquire(self, _processes: int) -> Any:
        return self.executor

    def release(self, executor: Any, *, broken: bool) -> None:
        assert executor is self.executor and not broken
        self.releases += 1


def _tempo_tracks(tmp_path: Path, count: int = 3) -> list[BatchTrack]:
    return [BatchTrack(n, tmp_path / f"{n}.mp3", 100, 7, True) for n in range(1, count + 1)]


def _tempo_result(track: BatchTrack, status: str = "measured") -> tuple[list[Any], float, int, int]:
    return [(True, tempo_key_batch._MeasurementResult(track.path, status))], 0.01, 0, 101


def _bound() -> Any:
    return tempo_key_batch._BoundSettings(
        bpm_policy="fill_if_empty", key_policy="fill_if_empty", ffmpeg="ffmpeg"
    )


def test_ordered_map_hands_out_nothing_once_asked_to_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    submitted: list[Any] = []

    def submit(_work: Any, _function: Any, items: Any) -> Future[Any]:
        submitted.extend(items)
        future: Future[Any] = Future()
        future.set_result(([(True, item) for item in items], 0.0, 0, 1))
        return future

    pool: Any = _SharedPool(SimpleNamespace(submit=submit))
    options: dict[str, Any] = {"processes": 2, "chunk_size": 1, "pool": pool, "minimum_items": 2}
    stopped = list(ordered_map(str, [1, 2, 3], should_stop=lambda: True, **options))
    assert stopped == [] and submitted == [] and pool.releases == 1
    # Asked after the first read was handed out: no further read goes out.
    asks: list[int] = []

    def second_ask() -> bool:
        asks.append(1)
        return len(asks) > 1

    partway = list(ordered_map(str, [1, 2, 3], should_stop=second_ask, **options))
    assert submitted == [1] and partway == []


def test_ordered_map_tells_the_reads_to_stop_while_it_waits_for_the_first() -> None:
    stop = Event()
    handed: list[list[Future[Any]]] = []
    futures: list[Future[Any]] = []

    def submit(_work: Any, _function: Any, items: Any) -> Future[Any]:
        future: Future[Any] = Future()
        assert future.set_running_or_notify_cancel()
        futures.append(future)
        return future

    def on_close(running: list[Future[Any]]) -> None:
        handed.append(list(running))

    pool: Any = _SharedPool(SimpleNamespace(submit=submit))
    results: list[Any] = []
    stream = ordered_map(
        str,
        [1, 2, 3],
        processes=2,
        chunk_size=1,
        window=2,
        pool=pool,
        minimum_items=2,
        should_stop=stop.is_set,
        on_close=on_close,
    )
    consumer = Thread(target=lambda: results.extend(stream))
    consumer.start()
    try:
        assert _until(lambda: len(futures) == 2, 5)
        stop.set()
        # Seen while the first read is still out: both reads are handed over at once.
        assert _until(lambda: bool(handed), 2)
        assert handed[0] == futures and not any(future.done() for future in futures)
        consumer.join(5)
        assert not consumer.is_alive() and results == [] and pool.releases == 1
    finally:
        for future in futures:
            if not future.done():
                future.set_result(([(True, "late")], 0.0, 0, 1))
        consumer.join(5)


def test_parallel_tempo_hands_out_no_read_after_a_stop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    submitted: list[Any] = []

    def submit(_work: Any, _measure: Any, items: Any) -> Future[Any]:
        submitted.extend(items)
        future: Future[Any] = Future()
        future.set_result(_tempo_result(items[0], "cancelled"))
        return future

    monkeypatch.setattr(parallel_work, "SHARED_POOL", _SharedPool(SimpleNamespace(submit=submit)))
    stream = tempo_key_batch._measure_tracks(
        _tempo_tracks(tmp_path), (tmp_path,), _bound(), "fake-ffmpeg", 2, lambda: True
    )
    assert list(stream) == [] and submitted == []


def test_tempo_writes_the_stop_file_while_it_waits_for_its_first_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stop = Event()
    marker = tmp_path / "tempo-stop"
    tracks = _tempo_tracks(tmp_path, 2)
    futures: list[Future[Any]] = []

    def submit(_work: Any, _measure: Any, _items: Any) -> Future[Any]:
        future: Future[Any] = Future()
        assert future.set_running_or_notify_cancel()
        futures.append(future)
        return future

    pool = _SharedPool(SimpleNamespace(submit=submit))
    monkeypatch.setattr(parallel_work, "SHARED_POOL", pool)
    monkeypatch.setattr(tempo_key_batch, "stop_file_in", lambda _scratch: marker)
    results: list[Any] = []
    consumer = Thread(
        target=lambda: results.extend(
            tempo_key_batch._measure_tracks(
                tracks, (tmp_path,), _bound(), "fake-ffmpeg", 2, stop.is_set
            )
        )
    )
    consumer.start()
    try:
        assert _until(lambda: len(futures) == 2, 5)
        stop.set()
        assert _until(marker.exists, 2), "no stop file while the first read was out"
    finally:
        for future, track in zip(futures, tracks, strict=False):
            if not future.done():
                future.set_result(_tempo_result(track))
        consumer.join(10)
    assert not consumer.is_alive() and pool.releases == 1
    assert not marker.exists()


@pytest.mark.parametrize("checkpoint_fails", [False, True], ids=["stop-wait-ends", "exception"])
def test_tempo_keeps_its_read_lanes_until_its_last_read_ends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, checkpoint_fails: bool
) -> None:
    lanes = ReadLanes()
    stop = Event()
    marker = tmp_path / "tempo-stop"
    tracks = _tempo_tracks(tmp_path)
    outstanding: list[Future[Any]] = []
    budgets: list[float] = []

    def submit(_work: Any, _measure: Any, items: Any) -> Future[Any]:
        future: Future[Any] = Future()
        if items[0] is tracks[0]:
            future.set_result(_tempo_result(items[0]))
        else:
            assert future.set_running_or_notify_cancel()
            outstanding.append(future)
        return future

    def short_wait(futures: Any, *, timeout: float) -> None:
        # The wait for the stopped reads ends (its 35 seconds are up) with both still reading.
        budgets.append(timeout)
        assert marker.exists() and not any(future.done() for future in futures)
        if checkpoint_fails:
            for future, track in zip(futures, tracks[1:], strict=True):
                future.set_result(_tempo_result(track))

    real_tell = tempo_key_batch.tell_to_stop

    def tell(running: Any, stop_file: Path, *, seconds: float) -> None:
        real_tell(running, stop_file, seconds=seconds, wait_for=short_wait)

    pool = _SharedPool(SimpleNamespace(submit=submit))
    monkeypatch.setattr(parallel_work, "SHARED_POOL", pool)
    monkeypatch.setattr(tempo_key_batch, "READ_LANES", lanes)
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: 2)
    monkeypatch.setattr(tempo_key_batch, "analysis_available", lambda: True)
    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _path: "fake-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "stop_file_in", lambda _scratch: marker)
    monkeypatch.setattr(tempo_key_batch, "tell_to_stop", tell)
    settings = UserSettings()
    service = SimpleNamespace(
        session_factory=None, derived_writes_allowed=lambda: True, _settings=lambda: settings
    )
    operations = tempo_key_batch.TempoKeyBatchOperations(service)  # type: ignore[arg-type]

    def save(*_args: Any, **_kwargs: Any) -> None:
        if checkpoint_fails:
            raise RuntimeError("fixture checkpoint failure")

    operations.store = SimpleNamespace(  # type: ignore[assignment]
        prepare=lambda *_args, **_kwargs: None,
        counts=lambda *_args: BatchCounts(3, 3, 0, 0, 0),
        retained_count=lambda _run_id: 0,
        pending=lambda *_args, **_kwargs: tracks,
        save=save,
    )
    monkeypatch.setattr(operations, "_roots", lambda _settings, *, continuing: (tmp_path,))
    monkeypatch.setattr(operations, "_query", lambda *_args, **_kwargs: select(1))
    monkeypatch.setattr(operations, "_left_out", lambda *_args, **_kwargs: SongsLeftOut())
    monkeypatch.setattr(operations, "_other_running", lambda: False)

    def progress(done: int, _total: int, _path: str = "") -> None:
        if done == 1:
            stop.set()

    controls = SimpleNamespace(
        run_id="a" * 32,
        segment=1,
        resumed_from=None,
        should_stop=stop.is_set,
        position_progress=progress,
        arguments={"_tempo_key_settings": tempo_key_batch._BoundSettings.from_settings(settings)},
    )
    try:
        if checkpoint_fails:
            with pytest.raises(RuntimeError, match="fixture checkpoint failure"):
                operations.measure(TempoKeyScope(library=True), controls)  # type: ignore[arg-type]
        else:
            stopped = operations.measure(TempoKeyScope(library=True), controls)  # type: ignore[arg-type]
            assert stopped["stopped"]
        assert budgets == [READ_SETTLE_SECONDS]
        assert len(outstanding) == 2 and pool.releases == 1
        # Reads still out: their lanes stay taken; once they end, the lanes come back.
        assert marker.exists() is not checkpoint_fails
        assert lanes.draw("b" * 32, "mood", 2, other_running=False) == (
            2 if checkpoint_fails else 0
        )
        lanes.release("b" * 32)
        for future, track in zip(outstanding, tracks[1:], strict=True):
            if not future.done():
                future.set_result(_tempo_result(track))
        assert not marker.exists()
        assert lanes.draw("b" * 32, "mood", 2, other_running=False) == 2
    finally:
        for future, track in zip(outstanding, tracks[1:], strict=False):
            if not future.done():
                future.set_result(_tempo_result(track))


@pytest.mark.parametrize("peer_is_live", [False, True])
def test_a_second_run_of_a_kind_waits_whatever_the_first_was_given(peer_is_live: bool) -> None:
    lanes = ReadLanes()
    assert lanes.draw("first", "mood", 8, most=2, other_running=peer_is_live) == 2
    assert lanes.draw("second", "mood", 8, most=2, other_running=peer_is_live) == 0
    lanes.release("first")
    assert lanes.draw("second", "mood", 8, most=2, other_running=False) == 2


def test_runs_of_one_kind_take_their_turn_in_the_order_they_asked() -> None:
    lanes = ReadLanes()
    assert lanes.draw("tempo", "tempo_key", 8, other_running=False) == 8
    # Two mood runs wait behind tempo and key, the first that asked first.
    assert lanes.draw("mood-1", "mood", 8, other_running=True) == 0
    assert lanes.draw("mood-2", "mood", 8, other_running=True) == 0
    lanes.release("tempo")
    assert lanes.draw("mood-2", "mood", 8, other_running=False) == 0
    assert lanes.draw("mood-1", "mood", 8, other_running=False) == 8
    lanes.release("mood-1")
    assert lanes.draw("mood-2", "mood", 8, other_running=False) == 8


def test_a_grant_is_let_go_only_once_the_reads_it_handed_out_end() -> None:
    lanes = ReadLanes()
    reading: Future[Any] = Future()
    assert reading.set_running_or_notify_cancel()
    assert lanes.draw("run:1", "tempo_key", 4, other_running=False) == 4
    lanes.release("run:1", after=[reading])
    # The run ended; its read did not. A Continue of it (its next segment) waits too.
    assert lanes.draw("run:2", "tempo_key", 4, other_running=False) == 0
    assert lanes.draw("mood-run", "mood", 4, other_running=False) == 0
    reading.set_result(None)
    assert lanes.draw("mood-run", "mood", 4, other_running=False) == 2
    lanes.release("mood-run")
    assert lanes.draw("run:2", "tempo_key", 4, other_running=False) == 4


def test_a_measurement_holds_its_lanes_by_its_runs_segment() -> None:
    first = SimpleNamespace(run_id="a" * 32, segment=1)
    following = SimpleNamespace(run_id="a" * 32, segment=2)
    assert tempo_key_batch.lane_holder(first) != tempo_key_batch.lane_holder(following)
    assert tempo_key_batch.lane_holder(SimpleNamespace(run_id="a" * 32)).startswith("a" * 32)


def test_a_run_whose_process_ended_does_not_hold_back_the_other_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import socket

    from sqlalchemy.orm import sessionmaker

    from beatneat.db.engine import create_database
    from beatneat.db.operation_run_repository import OperationRunRepository

    ended_pid = os.getpid() + 1
    other_pid = ended_pid + 1
    engine = create_database(tmp_path / "runs.sqlite3")
    try:
        with engine.begin() as connection:
            for run_id, pid in (("a" * 32, ended_pid), ("c" * 32, other_pid)):
                OperationRunRepository(connection).insert(
                    run_id=run_id,
                    operation="library.tempo_key.batch.measure",
                    lane="research",
                    status="running",
                    transport="desktop",
                    arguments={},
                    items=[],
                    owner=f"{socket.gethostname()}:{pid}:fixture",
                    owner_process_id=pid,
                    # T1013e: the writer lease it runs under (its identity, not its number).
                    progress={"writer": f"{socket.gethostname()}:{pid}:lease"},
                )
        sessions = sessionmaker(bind=engine)
        alive = {ended_pid: False, other_pid: False}
        monkeypatch.setattr(tempo_key_batch, "_process_exists", lambda pid: alive[pid])
        assert not tempo_key_batch.measurement_running(sessions, "library.tempo_key.batch.measure")
        alive[other_pid] = True
        # T1013d: a live process counts while it holds the writer lease (it writes the run's
        # checkpoints); another process with that number does not.
        assert not tempo_key_batch.measurement_running(sessions, "library.tempo_key.batch.measure")
        holder = f"{socket.gethostname()}:{other_pid}:lease"
        _hold_lease(engine, holder, other_pid)
        assert tempo_key_batch.measurement_running(sessions, "library.tempo_key.batch.measure")
        _hold_lease(engine, holder, other_pid, stale=True)
        assert not tempo_key_batch.measurement_running(sessions, "library.tempo_key.batch.measure")
    finally:
        engine.dispose()


def _hold_lease(engine: Any, holder: str, pid: int, *, stale: bool = False) -> None:
    from datetime import UTC, datetime, timedelta

    moment = datetime.now(UTC) - (timedelta(minutes=5) if stale else timedelta(0))
    with engine.begin() as connection:
        connection.exec_driver_sql("DELETE FROM writer_leases")
        connection.exec_driver_sql(
            "INSERT INTO writer_leases (id, holder, kind, process_id, acquired_at, heartbeat_at) "
            "VALUES (1, ?, 'server', ?, ?, ?)",
            (holder, pid, moment.isoformat(), moment.isoformat()),
        )


# ---- Codex T1013d -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "owner_kind",
    ["local-dead", "remote", "reused-pid", "remote-writer", "remote-recycled", "local-recycled"],
)
def test_a_stale_owner_never_holds_back_the_other_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner_kind: str
) -> None:
    import os
    import socket

    from sqlalchemy.orm import sessionmaker

    from beatneat.db.engine import create_database
    from beatneat.db.operation_run_repository import OperationRunRepository

    engine = create_database(tmp_path / "owner.sqlite3")
    host = "old-host" if owner_kind.startswith("remote") else socket.gethostname()
    pid = os.getpid() if owner_kind == "reused-pid" else 4242
    seen: list[int] = []

    def exists(checked: int) -> bool:
        seen.append(checked)
        return owner_kind in {"reused-pid", "local-recycled"}

    monkeypatch.setattr(tempo_key_batch, "_process_exists", exists)
    try:
        with engine.begin() as connection:
            OperationRunRepository(connection).insert(
                run_id="a" * 32,
                operation="library.tempo_key.batch.measure",
                lane="research",
                status="running",
                transport="schedule",
                arguments={},
                items=[],
                owner=f"{host}:{pid}:old-owner",
                owner_process_id=pid,
                progress={"writer": f"{host}:{pid}:old-lease"},
            )
        if owner_kind == "remote-writer":
            # The other computer's process holds the writer lease the run runs under.
            _hold_lease(engine, f"{host}:{pid}:old-lease", pid)
        elif owner_kind.endswith("-recycled"):
            # T1013e: a new process with the same number holds a new lease: not the run's.
            _hold_lease(engine, f"{host}:{pid}:new-lease", pid)
        running = tempo_key_batch.measurement_running(
            sessionmaker(engine), "library.tempo_key.batch.measure"
        )
        assert seen == ([] if owner_kind.startswith("remote") else [pid])  # never remote
        assert running is (owner_kind == "remote-writer")
        lanes = ReadLanes()
        assert lanes.draw("new-mood:1", "mood", 1, other_running=running) == (0 if running else 1)
    finally:
        engine.dispose()


def test_a_run_of_this_process_counts_by_its_own_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import socket

    from sqlalchemy.orm import sessionmaker

    from beatneat.automation import run_owners
    from beatneat.db.engine import create_database
    from beatneat.db.operation_run_repository import OperationRunRepository

    engine = create_database(tmp_path / "own.sqlite3")
    owner = f"{socket.gethostname()}:{os.getpid()}:live-owner"
    run_owners.register(owner)
    try:
        with engine.begin() as connection:
            OperationRunRepository(connection).insert(
                run_id="a" * 32,
                operation="library.tempo_key.batch.measure",
                lane="research",
                status="running",
                transport="schedule",
                arguments={},
                items=[],
                owner=owner,
                owner_process_id=os.getpid(),
            )
        assert tempo_key_batch.measurement_running(
            sessionmaker(engine), "library.tempo_key.batch.measure"
        )
        run_owners.unregister(owner)
        assert not tempo_key_batch.measurement_running(
            sessionmaker(engine), "library.tempo_key.batch.measure"
        )
    finally:
        run_owners.unregister(owner)
        engine.dispose()


def test_reads_still_finishing_are_counted_until_they_end() -> None:
    lanes = ReadLanes()
    first: Future[Any] = Future()
    second: Future[Any] = Future()
    for future in (first, second):
        assert future.set_running_or_notify_cancel()
    assert lanes.draw("run:1", "tempo_key", 4, other_running=False) == 4
    assert lanes.finishing() == 0
    lanes.release("run:1", after=[first, second])
    assert lanes.finishing() == 2
    first.set_result(None)
    assert lanes.finishing() == 1
    second.set_result(None)
    assert lanes.finishing() == 0
    assert lanes.draw("run:2", "tempo_key", 4, other_running=False) == 4


def test_a_run_waiting_for_reads_still_finishing_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lanes = ReadLanes()
    reading: Future[Any] = Future()
    assert reading.set_running_or_notify_cancel()
    assert lanes.draw("a" * 32 + ":1", "tempo_key", 2, other_running=False) == 2
    lanes.release("a" * 32 + ":1", after=[reading])
    monkeypatch.setattr(tempo_key_batch, "READ_LANES", lanes)
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: 2)
    monkeypatch.setattr(tempo_key_batch, "LANE_WAIT_SECONDS", 0.01)
    service = SimpleNamespace(session_factory=None)
    operations = tempo_key_batch.TempoKeyBatchOperations(service)  # type: ignore[arg-type]
    monkeypatch.setattr(operations, "_other_running", lambda: False)
    notes: list[Any] = []
    looks = [0]

    def should_stop() -> bool:
        looks[0] += 1
        if looks[0] == 3:
            reading.set_result(None)
        return False

    controls = SimpleNamespace(
        run_id="a" * 32, segment=2, should_stop=should_stop, waiting=notes.append
    )
    assert operations._read_processes(UserSettings(), controls) == 2  # type: ignore[arg-type]
    # Said once while the read finishes; once the lanes come, the note goes.
    assert notes == [
        {"reason": "reads_finishing", "count": 1, "message": "1 read still finishing"},
        None,
    ]


# ---- Claude T1013f ------------------------------------------------------------------------------
@contextmanager
def _a_stuck_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lanes: ReadLanes
) -> Iterator[list[Future[Any]]]:
    """A run's segment ("a" * 32, segment 1) holds both lanes; it stops while one read in a
    worker never looks at its stop file. Yields the reads it left out (its lanes wait for them)."""

    monkeypatch.setattr(tempo_key_batch, "READ_SETTLE_SECONDS", 0.5)
    pool = WorkerPool()
    reads: list[Future[Any]] = []
    holder = "a" * 32 + ":1"
    assert lanes.draw(holder, "tempo_key", 2, other_running=False) == 2
    work = ordered_map(
        partial(held_read, folder=str(tmp_path)),
        [1, 2, 3],
        processes=2,
        chunk_size=1,
        window=2,
        pool=pool,
        minimum_items=2,
        on_close=partial(
            tempo_key_batch._stop_reads, stop_file=tmp_path / "read-stop", reads=reads
        ),
    )
    try:
        assert next(work) == 1
        assert _until(lambda: (tmp_path / "started-2").exists())
        work.close()
        lanes.release(holder, after=reads)
        yield reads
    finally:
        (tmp_path / "release").touch()
        pool.shutdown()


def test_a_stuck_read_keeps_its_lanes_until_it_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lanes = ReadLanes()
    with _a_stuck_read(tmp_path, monkeypatch, lanes) as reads:
        # Never ended by force: still out after the wait, it keeps the run's lanes.
        assert reads and not all(future.done() for future in reads)
        assert lanes.finishing() >= 1
        assert lanes.draw("b" * 32 + ":1", "tempo_key", 2, other_running=False, hold=False) == 0
        (tmp_path / "release").touch()
        assert _until(lambda: lanes.finishing() == 0)
        assert lanes.draw("b" * 32 + ":1", "tempo_key", 2, other_running=False) == 2


def test_a_run_waiting_for_a_stuck_read_says_how_many_are_finishing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lanes = ReadLanes()
    monkeypatch.setattr(tempo_key_batch, "READ_LANES", lanes)
    monkeypatch.setattr(tempo_key_batch, "file_read_processes", lambda _settings: 2)
    monkeypatch.setattr(tempo_key_batch, "LANE_WAIT_SECONDS", 0.01)
    service = SimpleNamespace(session_factory=None)
    operations = tempo_key_batch.TempoKeyBatchOperations(service)  # type: ignore[arg-type]
    monkeypatch.setattr(operations, "_other_running", lambda: False)
    notes: list[Any] = []
    with _a_stuck_read(tmp_path, monkeypatch, lanes):
        stuck = lanes.finishing()
        assert stuck >= 1

        def should_stop() -> bool:
            if notes:
                (tmp_path / "release").touch()
            return False

        controls = SimpleNamespace(
            run_id="b" * 32, segment=1, should_stop=should_stop, waiting=notes.append
        )
        assert operations._read_processes(UserSettings(), controls) == 2  # type: ignore[arg-type]
    message = f"{stuck} read{'' if stuck == 1 else 's'} still finishing"
    assert notes[0] == {"reason": "reads_finishing", "count": stuck, "message": message}
    assert notes[-1] is None
