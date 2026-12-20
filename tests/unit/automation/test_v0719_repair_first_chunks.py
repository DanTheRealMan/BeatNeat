"""v0.7.19: repair-first Plex work no longer blocks Full Auto's write loop.

Example: a run of 698 tracks in three batches spent 1,100-1,295 s per batch waiting before the first
decision because the loop joined the whole repair-first lane. The lane now runs as write-ordered
chunks on a few workers, and each track waits only for its own chunk.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.automation.service as automation_module
from beatneat.automation.service import (
    AutomationService,
    _full_auto_repair_first_chunks,
    _full_auto_repair_first_cohort,
    _FullAutoRepairFirst,
)
from beatneat.config import AppPaths
from beatneat.db.review_repository import IdentificationReviewRepository

_TIMEOUT = 10.0


class _ScriptedClock:
    """A fake monotonic clock; one armed read on the test thread runs a hook."""

    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self._lock = threading.Lock()
        self._hook: Callable[[], None] | None = None
        self._owner = threading.get_ident()

    def arm(self, hook: Callable[[], None]) -> None:
        with self._lock:
            self._hook = hook

    def advance(self, seconds: float) -> None:
        with self._lock:
            self.now += seconds

    def __call__(self) -> float:
        with self._lock:
            value = self.now
            hook = self._hook if threading.get_ident() == self._owner else None
            if hook is not None:
                self._hook = None
        if hook is not None:
            hook()
        return value


def _lanes(**lanes: tuple[list[Path], set[str] | None]) -> dict[str, Any]:
    return dict(lanes)


def test_chunks_follow_the_write_order_and_never_split_an_album_cohort() -> None:
    a1, a2, a3 = (Path(f"C:/Music/A/{index}.mp3") for index in range(3))
    b1 = Path("C:/Music/B/1.mp3")
    loose1, loose2, loose3 = (Path(f"C:/Music/Loose/{index}.mp3") for index in range(3))
    albums = {a1: "Album A", a2: "album  a", a3: "ALBUM A", b1: "Album B"}
    lanes = _lanes(
        canonical=([a1, a2, a3], None),
        local_grouping=([b1], {"artist", "album_artist", "album"}),
        artist_identity=([loose1, loose2, loose3], {"artist"}),
    )
    # The write loop reaches the loose tracks first; album A's first track is fourth.
    order = [loose2, loose1, b1, a2, loose3, a1, a3]

    chunks = _full_auto_repair_first_chunks(
        lanes,
        order=order,
        cohort_of=lambda path: _full_auto_repair_first_cohort(
            SimpleNamespace(album=albums.get(path))
        ),
        chunk_tracks=2,
    )

    assert chunks == [
        {"artist_identity": ([loose2, loose1], {"artist"})},
        # Album A (3 tracks) exceeds the chunk size but is never split; it joins no other cohort.
        {"local_grouping": ([b1], {"artist", "album_artist", "album"})},
        {"canonical": ([a2, a1, a3], None)},
        {"artist_identity": ([loose3], {"artist"})},
    ]


def test_chunk_packing_keeps_each_lane_scope_and_every_path_once() -> None:
    paths = [Path(f"C:/Music/{index}.mp3") for index in range(7)]
    lanes = _lanes(canonical=(paths[:3], None), artist_identity=(paths[3:], {"artist"}))

    chunks = _full_auto_repair_first_chunks(
        lanes, order=list(reversed(paths)), cohort_of=lambda _path: None, chunk_tracks=3
    )

    members = [
        {path for lane_paths, _ in chunk.values() for path in lane_paths} for chunk in chunks
    ]
    assert members == [set(paths[4:]), set(paths[1:4]), {paths[0]}]
    assert chunks[1] == {
        "canonical": ([paths[2], paths[1]], None),
        "artist_identity": ([paths[3]], {"artist"}),
    }


def test_a_track_outside_every_chunk_never_waits_and_a_lane_track_waits_only_for_its_own() -> None:
    first, second = Path("C:/Music/first.mp3"), Path("C:/Music/second.mp3")
    outside = Path("C:/Music/outside.mp3")
    release_first = threading.Event()
    release_second = threading.Event()
    clock = _ScriptedClock()

    def run(index: int, chunk: dict[str, Any]) -> dict[str, Any]:
        assert (release_first if index == 0 else release_second).wait(_TIMEOUT)
        (paths, _fields) = next(iter(chunk.values()))
        return {
            "status": "accepted",
            "verification": {
                "items": [{"source_path": str(path), "status": "synchronized"} for path in paths]
            },
        }

    scheduler = _FullAutoRepairFirst(
        [{"canonical": ([first], None)}, {"canonical": ([second], None)}],
        run=run,
        workers=3,
        clock=clock,
    )
    try:
        # Both chunks are running; a track outside every chunk is decided at once.
        assert scheduler.wait_for(outside) == []
        assert scheduler.wait_count == 0
        assert scheduler.pending(first) and scheduler.pending(second)
        assert scheduler.settled(outside)

        # The second track waits for its own chunk only: the first chunk is still running.
        clock.arm(lambda: (clock.advance(7.0), release_second.set()))
        collected = scheduler.wait_for(second)
        assert [index for index, _result in collected] == [1]
        assert scheduler.pending(first)
        assert scheduler.settled(second) and not scheduler.settled(first)
        assert scheduler.wait_count == 1
        assert scheduler.wait_seconds == pytest.approx(7.0)
        assert scheduler.lanes() == {"repair_first_2": collected[0][1]}
    finally:
        release_first.set()
        release_second.set()
        rest = scheduler.close()
    assert [index for index, _result in rest] == [0]
    assert list(scheduler.lanes()) == ["repair_first", "repair_first_2"]
    assert scheduler.collected_track_count == 2
    assert scheduler.elapsed_seconds == pytest.approx(7.0)


def test_chunks_start_in_write_order_with_at_most_the_configured_workers() -> None:
    chunk_count = 7
    releases = [threading.Event() for _ in range(chunk_count)]
    started: list[int] = []
    active = 0
    peak = 0
    condition = threading.Condition()

    def run(index: int, _chunk: dict[str, Any]) -> None:
        nonlocal active, peak
        with condition:
            started.append(index)
            active += 1
            peak = max(peak, active)
            condition.notify_all()
        assert releases[index].wait(_TIMEOUT)
        with condition:
            active -= 1
            condition.notify_all()

    def wait_started(count: int) -> None:
        with condition:
            assert condition.wait_for(lambda: len(started) >= count, _TIMEOUT)

    chunks = [{"canonical": ([Path(f"C:/Music/{index}.mp3")], None)} for index in range(7)]
    scheduler = _FullAutoRepairFirst(chunks, run=run, workers=3)
    try:
        assert scheduler.workers == 3
        wait_started(3)
        assert sorted(started) == [0, 1, 2]
        for index in range(chunk_count - 3):
            releases[index].set()
            wait_started(index + 4)
            with condition:
                # The next queued chunk (in write order) takes the freed worker.
                assert started[index + 3] == index + 3
                assert active <= 3
    finally:
        for release in releases:
            release.set()
        collected = scheduler.close()
    assert peak == 3
    assert [index for index, _result in collected] == list(range(chunk_count))
    # A chunk that returns nothing (every artist-only track lost its clearance) adds no lane.
    assert scheduler.lanes() == {
        _FullAutoRepairFirst.lane_name(index): None for index in range(chunk_count)
    }


def test_a_failed_chunk_is_reported_without_stopping_the_others() -> None:
    def run(index: int, _chunk: dict[str, Any]) -> dict[str, Any]:
        if index == 0:
            raise RuntimeError("Plex is unavailable")
        return {"status": "accepted"}

    scheduler = _FullAutoRepairFirst(
        [{"canonical": ([Path("C:/Music/a.mp3")], None)}, {"canonical": ([Path("b.mp3")], None)}],
        run=run,
        workers=2,
    )
    collected = dict(scheduler.close())
    assert collected[0] == {
        "status": "failed",
        "message": "Plex is unavailable",
        "media_apply_retained": True,
    }
    assert collected[1] == {"status": "accepted"}


def _record(path: Path, album: str = "Album") -> SimpleNamespace:
    return SimpleNamespace(
        path=path,
        status="ok",
        metadata_state="read",
        audio_integrity_state="pass",
        review_state="approved",
        recording_check_pending=False,
        duration_seconds=200.0,
        title=path.stem,
        artist="Artist",
        album_artist="Artist",
        album=album,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date="2001",
        genre="Rock",
        composer=None,
        producer=None,
        publisher="Label",
        artwork_count=1,
    )


def _prepare_service(
    service: AutomationService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    paths: list[Path],
    *,
    albums: dict[Path, str] | None = None,
) -> None:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(tmp_path / "backups"),
            "path_update_mode": "keep_current",
            "plex_enabled": True,
            "plex_sync_mode": "automatic",
        }
    )
    records = [_record(path, (albums or {}).get(path, path.stem)) for path in paths]
    monkeypatch.setattr(
        service,
        "preview_full_auto",
        lambda _paths: {
            "preview_id": "confirmed",
            "confirmation_id": "confirmed",
            "preview": {"paths": [str(path) for path in paths]},
        },
    )
    monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: records)
    monkeypatch.setattr(service, "_recent_application_backup_events", lambda: ())
    monkeypatch.setattr(service, "_full_auto_source_health_outcome", lambda *_a, **_k: None)
    monkeypatch.setattr(
        automation_module, "_full_auto_integrity_audit_is_current", lambda _record: True
    )
    monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
    monkeypatch.setattr(
        service,
        "_full_auto_expected_outcome",
        lambda _path: {
            "outcome": "no_changes",
            "requires_attention": False,
            "message": "Current values are already supported.",
        },
    )
    # Post-Apply lanes are out of scope here.
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)


def _synchronized(lanes: dict[str, Any], synchronized: set[Path]) -> dict[str, Any]:
    paths = [path for lane_paths, _fields in lanes.values() for path in lane_paths]
    return {
        "status": "accepted",
        "operation_id": f"repair-{paths[0].stem}",
        "track_count": len(paths),
        "album_container_merge_count": 0,
        "verification": {
            "items": [
                {
                    "source_path": str(path),
                    "status": "synchronized" if path in synchronized else "different",
                }
                for path in paths
            ]
        },
    }


def test_full_auto_decides_tracks_outside_the_lane_while_repair_first_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "repair-first-no-block"))
    outside = tmp_path / "outside.mp3"
    first = tmp_path / "first.mp3"
    second = tmp_path / "second.mp3"
    paths = [outside, first, second]
    completed: list[Path] = []
    releases = {first: threading.Event(), second: threading.Event()}
    repair_calls: list[list[Path]] = []
    waited_after: list[tuple[Path, ...]] = []
    real_phase = automation_module.phase_timing.phase

    def event(payload: dict[str, Any]) -> None:
        if payload.get("event") == "track_completed":
            completed.append(Path(str(payload["path"])))

    @contextmanager
    def observe_phase(name: str, label: str | None = None) -> Iterator[None]:
        if label == "waiting for a Plex repair-first chunk":
            # The scheduler has observed the unfinished future and counted the wait.
            # Releasing from track_completed races with that observation.
            waited_after.append(tuple(completed))
            if completed == [outside]:
                releases[first].set()
            elif completed == [outside, first]:
                releases[second].set()
        with real_phase(name, label):
            yield

    def repair(lanes: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        chunk_paths = [path for lane_paths, _fields in lanes.values() for path in lane_paths]
        repair_calls.append(chunk_paths)
        assert releases[chunk_paths[0]].wait(_TIMEOUT), "Repair finished without its track's wait"
        return _synchronized(lanes, set(chunk_paths))

    try:
        _prepare_service(service, monkeypatch, tmp_path, paths)
        monkeypatch.setattr(automation_module, "_FULL_AUTO_REPAIR_FIRST_CHUNK_TRACKS", 1)
        monkeypatch.setattr(
            automation_module,
            "_full_auto_repair_first_lanes",
            lambda *_a, **_k: {"canonical": ([first, second], None)},
        )
        monkeypatch.setattr(service, "_automatic_plex_repair_first", repair)
        monkeypatch.setattr(automation_module.phase_timing, "phase", observe_phase)
        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {})
        result = service.execute_full_auto(paths, confirmation_id="confirmed", event_callback=event)
    finally:
        for release in releases.values():
            release.set()
        service.close()

    assert completed == paths
    assert sorted(repair_calls) == sorted([[first], [second]])
    lanes = result["plex_sync"]["lanes"]
    assert set(lanes) == {"repair_first", "repair_first_2"}
    assert result["plex_sync"]["verification"]["counts"]["synchronized"] == 2
    timing = result["timing"]
    assert timing["plex_repair_first_chunk_count"] == 2
    assert timing["plex_repair_first_workers"] == 2
    assert waited_after == [(outside,), (outside, first)]
    assert timing["plex_repair_first_wait_count"] == 2


def _run_trusted_local_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    name: str,
    workers: int,
    chunk_tracks: int,
) -> tuple[dict[str, Any], list[list[Path]]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / name))
    paths = [tmp_path / name / f"trusted-{index}.mp3" for index in range(6)]
    synchronized = {paths[0], paths[2], paths[3]}
    processing_calls: list[list[Path]] = []
    try:
        _prepare_service(service, monkeypatch, tmp_path, paths)
        monkeypatch.setattr(automation_module, "_FULL_AUTO_REPAIR_FIRST_WORKERS", workers)
        monkeypatch.setattr(automation_module, "_FULL_AUTO_REPAIR_FIRST_CHUNK_TRACKS", chunk_tracks)
        monkeypatch.setattr(
            automation_module,
            "_full_auto_can_use_trusted_local_plex_fast_path",
            lambda _record, _candidate: True,
        )
        monkeypatch.setattr(
            automation_module,
            "_full_auto_local_tags_are_complete_for_fast_path",
            lambda _record: True,
        )
        monkeypatch.setattr(
            IdentificationReviewRepository,
            "list_current_candidates",
            lambda *_args, **_kwargs: [object()],
        )
        monkeypatch.setattr(
            service,
            "_automatic_plex_repair_first",
            lambda lanes, **_kwargs: _synchronized(lanes, synchronized),
        )
        monkeypatch.setattr(
            service,
            "process_library",
            lambda selected, **_kwargs: processing_calls.append(list(selected)) or {},
        )
        result = service.execute_full_auto(paths, confirmation_id="confirmed")
    finally:
        service.close()
    return result, processing_calls


def test_chunked_repair_first_keeps_the_trusted_local_bookkeeping_of_one_lane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Workers=1 with one chunk for the whole lane is the pre-0.7.19 behaviour.
    single, single_calls = _run_trusted_local_batch(
        tmp_path, monkeypatch, name="single", workers=1, chunk_tracks=10_000
    )
    chunked, chunked_calls = _run_trusted_local_batch(
        tmp_path, monkeypatch, name="chunked", workers=3, chunk_tracks=1
    )

    def outcomes(result: dict[str, Any]) -> list[tuple[str, Any, Any, Any]]:
        return [
            (
                Path(item["path"]).name,
                item.get("outcome"),
                item.get("preparation_mode"),
                item.get("provider"),
            )
            for item in result["items"]
        ]

    assert outcomes(chunked) == outcomes(single)
    assert [outcome for _name, outcome, _mode, _provider in outcomes(single)] == [
        "no_changes_plex_synchronized",
        "no_changes",
        "no_changes_plex_synchronized",
        "no_changes_plex_synchronized",
        "no_changes",
        "no_changes",
    ]
    assert chunked["trusted_local_plex_fast_path_count"] == 3
    assert single["trusted_local_plex_fast_path_count"] == 3
    assert (
        chunked["plex_sync"]["verification"]["counts"]
        == (single["plex_sync"]["verification"]["counts"])
    )
    # One lane before; one lane per chunk now. Each unsynchronized track is researched once.
    assert set(single["plex_sync"]["lanes"]) == {"repair_first"}
    assert len(chunked["plex_sync"]["lanes"]) == 6
    assert [path.name for path in single_calls[0]] == [
        "trusted-1.mp3",
        "trusted-4.mp3",
        "trusted-5.mp3",
    ]
    assert sorted(path.name for batch in chunked_calls for path in batch) == [
        "trusted-1.mp3",
        "trusted-4.mp3",
        "trusted-5.mp3",
    ]
    assert single["timing"]["plex_repair_first_chunk_count"] == 1
    assert chunked["timing"]["plex_repair_first_chunk_count"] == 6
