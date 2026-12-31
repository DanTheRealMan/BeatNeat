"""0.9.10: a measurement names the songs of its scope that the last scan could not reach.

Audio leveling, BPM and key, and Mood only take the songs of a folder that is there. A drive that
was away at the last scan took its songs out of every number, so the page said "Nothing found" for
a Library of which half was never heard. Synthetic files and real scans of them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v099_files_gone as gone_files
from tests.unit.automation.test_tempo_key_batch import (
    _Controls,
    _estimate_patches,
    _record_run,
)
from tests.unit.automation.test_v099_files_gone import _Library

from beatneat.automation.tempo_key_batch import TempoKeyBatchOperations, TempoKeyScope
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot

library = gone_files.library

_PLANS = ("library.leveling.plan", "library.tempo_key.batch.plan", "library.mood.batch.plan")


def _plan(songs: _Library, operation: str, /, **scope: Any) -> dict[str, Any]:
    arguments: dict[str, Any] = {"scope": scope}
    if operation == "library.leveling.plan":
        arguments = {"request": arguments}
    return songs.service.invoke(operation, arguments)


def _numbers(found: dict[str, Any]) -> tuple[int, int, int]:
    return found["total"], found["out_of_reach_count"], found["gone_count"]


def _lose(library: _Library, song: Path, reason: str = UNREACHABLE_AT_SCAN_REASON) -> None:
    library.write(song, status="unavailable", error_message=reason)


@pytest.mark.parametrize("operation", _PLANS)
def test_each_scope_counts_its_own_songs(library: _Library, tmp_path: Path, operation: str) -> None:
    assert _numbers(_plan(library, operation, library=True)) == (8, 0, 0)
    deleted = library.song(library.here)
    deleted.unlink()
    library.there.rename(tmp_path / "Unplugged")
    library.scan()
    for tag in ("Low Tide", "High Tide"):
        for root in library.roots:
            for name in ("one", "two"):
                library.write(library.song(root, tag, name), album=tag, album_artist="Tide Pool")

    def numbers(**scope: Any) -> tuple[int, int, int]:
        return _numbers(_plan(library, operation, **scope))

    assert numbers(library=True) == (3, 4, 1)
    assert numbers(library=True, suffixes=["m4a"]) == (3, 4, 1)
    assert numbers(library=True, suffixes=["flac"]) == (0, 0, 0)
    assert numbers(folder=str(library.here)) == (3, 0, 1)
    assert numbers(folder=str(deleted.parent.parent / "High Tide")) == (2, 0, 0)
    assert numbers(album="Low Tide", album_artist="Tide Pool") == (1, 2, 1)
    assert numbers(album="Low Tide", album_artist="Somebody Else") == (0, 0, 0)
    here = library.song(library.here, name="two")
    assert numbers(paths=[str(here), str(deleted)]) == (1, 0, 1)
    _lose(library, here)
    assert numbers(paths=[str(here), str(deleted)]) == (0, 1, 1)


@pytest.mark.parametrize("operation", _PLANS)
def test_a_folder_that_was_away_counts_also_when_no_scan_ended_since(
    library: _Library, operation: str
) -> None:
    """A stopped scan knows that the folder is away, and leaves its songs as they were."""

    with library.service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(library.there), available=False)
    assert _numbers(_plan(library, operation, library=True)) == (4, 4, 0)
    assert _numbers(_plan(library, operation, folder=str(library.here))) == (4, 0, 0)


@pytest.mark.parametrize("operation", _PLANS)
def test_a_song_the_scan_could_not_read_is_measured_all_the_same(
    library: _Library, operation: str
) -> None:
    library.write(library.song(library.here), status="error", error_message="Synthetic.")
    _lose(library, library.song(library.here, name="two"), "Moved to the recovery folder.")
    assert _numbers(_plan(library, operation, library=True)) == (7, 0, 0)


@pytest.mark.parametrize(
    "operation",
    ["library.leveling.measure", "library.tempo_key.batch.measure", "library.mood.batch.measure"],
)
def test_the_result_says_how_many_songs_it_never_opened(
    library: _Library, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    monkeypatch.setattr("beatneat.automation.mood_batch.require_mood_enabled", lambda: None)
    folder = library.song(library.here).parent
    _lose(library, library.song(library.here))
    _lose(library, library.song(library.here, name="two"), MISSING_FROM_SCAN_REASON)
    arguments: dict[str, Any] = {"scope": {"folder": str(folder)}}
    if operation == "library.leveling.measure":
        arguments = {"request": arguments}
    run = library.service.submit_operation_run(operation, arguments)
    assert run["status"] == "completed", run
    assert _numbers(run["result"]) == (0, 1, 1)


@pytest.mark.usefixtures("temporary_worker_limit")
def test_a_continued_measurement_keeps_the_songs_it_never_took(
    library: _Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its songs were chosen while the drive was away. That a scan finds the drive meanwhile
    measures none of them."""

    _estimate_patches(monkeypatch)
    away = tmp_path / "Unplugged"
    library.there.rename(away)
    library.scan()
    library.service.update_settings({"worker_processes": 1})
    batch, scope = TempoKeyBatchOperations(library.service), TempoKeyScope(library=True)
    first = _Controls("4" * 32, batch.arguments_for_measurement(scope), stop_after=1)
    _record_run(library.service, first)
    assert _numbers(batch.measure(scope, first)) == (4, 4, 0)
    away.rename(library.there)
    library.scan()
    assert _numbers(batch.plan(scope)) == (8, 0, 0)
    ended = batch.measure(scope, _Controls(first.run_id, first.arguments, segment=2))
    assert ended["completed_count"] == 4 and _numbers(ended) == (4, 4, 0)
    # One that an earlier version started never counted them, so it does not say that none was.
    earlier = {name: value for name, value in first.arguments.items() if name != "_left_out"}
    unknown = batch.measure(scope, _Controls(first.run_id, earlier, segment=2))
    assert not {"out_of_reach_count", "gone_count"} & unknown.keys()


def test_a_chosen_song_is_named_with_its_reason(library: _Library) -> None:
    away, gone, removed = (
        library.song(library.here),
        library.song(library.here, name="two"),
        library.song(library.here, "High Tide"),
    )
    _lose(library, away)
    _lose(library, gone, MISSING_FROM_SCAN_REASON)
    _lose(library, removed, "Moved to the recovery folder.")
    paths = [str(path) for path in (away, gone, removed)]
    plan = _plan(library, "library.mood.batch.plan", paths=paths)
    assert [item["status"] for item in plan["not_measured"]] == [
        "unavailable",
        "gone",
        "not_in_library",
    ]
    assert _numbers(plan) == (0, 1, 1)


@pytest.mark.parametrize("operation", _PLANS)
def test_a_large_selection_counts_the_last_song_once(library: _Library, operation: str) -> None:
    paths = [str(library.here / f"Song {index}.mp3") for index in range(33_000)]
    last = str(library.song(library.here))
    assert _numbers(_plan(library, operation, paths=[*paths, last, last])) == (1, 0, 0)


def test_leveling_can_stop_after_counting_half_a_million(library, monkeypatch):
    from types import SimpleNamespace

    from beatneat.automation import audio_leveling_operations as leveling

    ops = leveling.AudioLevelingOperations(library.service)
    monkeypatch.setattr(
        ops,
        "_count",
        lambda *_: dict(
            total=500_000, potential_count=500_000, out_of_reach_count=0, gone_count=0, notice=""
        ),
    )
    monkeypatch.setattr(
        leveling.FfmpegCodec, "availability", lambda *_: SimpleNamespace(ffmpeg="unused")
    )
    monkeypatch.setattr(ops.store, "measurements", lambda *_: pytest.fail("read after Stop"))
    controls = SimpleNamespace(arguments={}, run_id="a" * 32, should_stop=lambda: True)
    request = leveling.LevelingRequest(scope=leveling.LevelingScope(library=True))
    result = ops.measure(request, controls)
    assert result["stopped"] and not result["completed_count"]


def test_leveling_measures_in_pages_and_reuses_only_their_evidence(library, monkeypatch):
    from types import SimpleNamespace

    from beatneat.automation import audio_leveling_operations as leveling

    ops = leveling.AudioLevelingOperations(library.service)
    monkeypatch.setattr(
        leveling.FfmpegCodec, "availability", lambda *_: SimpleNamespace(ffmpeg="unused")
    )
    monkeypatch.setattr(
        leveling,
        "_measure_one",
        lambda record, *_: leveling.MeasuredLevel(source=Path(record.path)),
    )
    controls = SimpleNamespace(
        arguments={}, run_id="b" * 32, should_stop=lambda: False, position_progress=lambda *_: None
    )
    request = leveling.LevelingRequest(scope=leveling.LevelingScope(library=True))
    monkeypatch.setattr(ops.store, "save_measurement", lambda *_: None)
    seen = []

    def page(run_id, sources):
        seen.extend(sources)
        return {}

    monkeypatch.setattr(ops.store, "measurements", page)
    result = ops.measure(request, controls)
    assert seen == result["source_keys"] and len(seen) == 8


def test_measured_preview_checks_the_last_duplicate_even_past_ten_thousand(library):
    from beatneat.automation.tempo_key_batch_write import TempoKeyBatchWrite

    songs = [library.here / f"Song {index}.mp3" for index in range(10_001)]
    with pytest.raises(ValueError, match="only once"):
        TempoKeyBatchWrite(library.service).preview("a" * 32, [*songs, songs[0]])


def test_conversion_reads_the_entire_choice_in_parts_before_a_pilot(library, monkeypatch):
    from sqlalchemy import event

    from beatneat.automation import format_conversion_operations as conversion

    ops = conversion.FormatConversionOperations(library.service)
    monkeypatch.setattr(ops, "_codec", lambda *_: type("Codec", (), {"probe": None}))
    songs = [library.here / f"Song {index}.mp3" for index in range(10_001)]
    request = conversion.FormatConversionRequest(
        scope=conversion.ConversionScope(paths=songs), pilot_first=True
    )

    class Enough(Exception):
        pass

    def progress(_done, total, _name):
        if total != len(songs):  # the choice is read; the pilot's own songs come next
            raise Enough

    seen = []
    with library.service.session_factory() as session:
        engine = session.get_bind()

    def count(_connection, _cursor, sql, *_):
        if "FROM inventory_records" in sql:
            seen.append(1)

    event.listen(engine, "before_cursor_execute", count)
    try:
        with pytest.raises(Enough):
            ops._preview(request, lambda: False, progress)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert 1 < len(seen) <= 25
