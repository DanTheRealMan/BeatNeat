"""Continue a confirmed Full Auto run with real writes to synthetic songs."""

import os
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0930_release_folders import researched
from tests.unit.automation.test_v0950_full_auto_names import _prepare

from beatneat.automation.batch_failures import continuation


def test_continue_after_a_requested_pause_keeps_the_first_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        service = library.service
        songs = [
            library.song(f"Incoming/0{i} - Song {i}.mp3", title=f"Song {i}", track=i)
            for i in (1, 2)
        ]
        for song in songs:
            researched(library, song, approve=False, secondary=(), duration=0.7)
        _prepare(library, monkeypatch)
        plan = service.preview_full_auto_batches(songs)
        args = {"batches": plan["batches"], "confirmation_id": plan["confirmation_id"]}
        pause = False

        def event(row: dict[str, Any]) -> None:
            nonlocal pause
            if row.get("event") == "track_completed":
                pause = True

        stopped = service.execute_full_auto_batches(
            **args, event_callback=event, is_cancelled=lambda: pause
        )
        assert stopped["written_paths"] == [str(songs[0])], stopped["batches"]
        forged = deepcopy(stopped)
        saved = next(iter(forged["full_auto_remaining"].values()))
        saved["preview"]["sources"][0]["size_bytes"] += 1
        with continuation([{"status": "paused", "result": forged}]):
            refused = service.execute_full_auto_batches(**args)
        assert refused["status"] == "failed" and not refused["written_paths"]
        with continuation([{"status": "paused", "result": stopped}]):
            final = service.execute_full_auto_batches(**args)
        assert final["written_paths"] == [str(songs[1])]
        assert final["status"] == "completed"


@pytest.mark.parametrize(
    "change", ["none", "song", "settings", "twice", "separate", "moved", "later"]
)
def test_continue_only_retries_unfinished_songs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    separate = change in {"separate", "later"}
    edited_song = change in {"song", "later"}
    with named_library(
        tmp_path,
        path_update_mode="standardized" if change == "moved" else "keep_current",
        batch_failure_policy="pause",
        batch_failure_limit=1,
        full_auto_batch_size=1 if separate else 10,
    ) as library:
        service = library.service
        songs = [
            library.song(
                f"Incoming/0{i} - Song {i}.mp3",
                title=f"Song {i}",
                track=i,
                album=f"Album {i}" if separate else "Coastlines",
            )
            for i in (1, 2, 3)
        ]
        for song in songs:
            researched(library, song, approve=False, secondary=(), duration=0.7)
        _prepare(library, monkeypatch)
        before = [song.read_bytes() for song in songs]
        plan = service.preview_full_auto_batches(songs)
        assert len(plan["batches"]) == (3 if separate else 1)
        original = service._full_auto_decide_track
        seen = []

        def decide(path: Path, **kwargs: Any) -> Any:
            seen.append(path)
            if len(seen) == 2 or (change == "twice" and len(seen) == 3):
                raise PermissionError("busy")
            return original(path, **kwargs)

        monkeypatch.setattr(service, "_full_auto_decide_track", decide)
        key = service.submit_operation_run(
            "library.full_auto.batches.execute",
            {"batches": plan["batches"], "confirmation_id": plan["confirmation_id"]},
        )["run_id"]
        assert service.operation_runs.wait_live(key, 20)
        paused = service.get_operation_run(key)
        assert paused["status"] == "paused"
        assert paused["result"]["batches"][int(separate)]["status"] != "completed"
        assert seen == songs[:2]
        written = Path(paused["result"]["written_paths"][0])
        first = written.read_bytes()
        assert first != before[0] and [p.read_bytes() for p in songs[1:]] == before[1:]
        if edited_song:
            # Coarse timestamps and an identity memo must not authorize different bytes.
            stamp = songs[2].stat()
            edited = before[2].replace(b"Song 3", b"Song X")
            assert edited != before[2]
            songs[2].write_bytes(edited)
            os.utime(songs[2], ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        elif change == "settings":
            service.update_settings({"full_auto_reviewed_metadata": "suggest"})

        service.resume_operation_run(key)
        assert service.operation_runs.wait_live(key, 20)
        final = service.get_operation_run(key)
        if change == "twice":
            assert final["status"] == "paused"
            assert seen == [*songs[:2], songs[1]]
            service.resume_operation_run(key)
            assert service.operation_runs.wait_live(key, 20)
            final = service.get_operation_run(key)
        assert written.read_bytes() == first
        if edited_song or change == "settings":
            assert final["status"] == "failed"
            assert final["result"]["status"] != "completed"
            assert final["result"]["file_counts"]["not_started"] == (1 if edited_song else 2)
            if edited_song:
                assert final["result"]["batches"][-1]["status"] == "batch_changed"
                assert songs[2].name in final["result"]["batches"][-1]["detail"]
                assert songs[2].name in str(final["error"])
                assert songs[0].name not in str(final["error"])
                assert seen == [*songs[:2], songs[1]]
                assert songs[1].read_bytes() != before[1] and songs[2].read_bytes() == edited
            else:
                assert seen == songs[:2]
                assert songs[1].name not in str(final["error"])
                assert [p.read_bytes() for p in songs[1:]] == before[1:]
        else:
            assert seen == [*songs[:2], *([songs[1]] if change == "twice" else []), *songs[1:]]
            assert final["status"] == final["result"]["status"] == "completed"
            assert final["result"]["file_counts"] == {"failed": 0, "not_started": 0, "skipped": 0}
            finished = [written, *map(Path, final["result"]["written_paths"])]
            assert len(finished) == 3
            assert all(song.read_bytes() != old for song, old in zip(finished, before, strict=True))
