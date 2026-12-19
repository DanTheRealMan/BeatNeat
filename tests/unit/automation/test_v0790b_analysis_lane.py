"""0.7.90 (part B): the audio-quality analysis runs beside media writes.

Example: during a tranche, ``library.audio_quality.missing`` chunks reported
"Waiting for the write lane (lane_conflict: library.tranche.execute)" for about 1.5 hours. A
tranche job names no paths, so its scope is every file, and the analysis (a research
operation) waited for it to end. The analysis only reads files and writes its own cache, keyed by
each file's size and modification time and never stored for a file that changed while it was
read, so it is a cache-only research operation (``lanes.CACHE_ONLY_OPERATIONS``): with
``research_lane_concurrent`` on it runs beside any write, and a write is not held back by it. A
file a write replaces while it is analysed is not stored (its file id changes too). A fake
analyser and a temporary library only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0788b_audio_quality_runs import _Analyser

from beatneat.audio import quality_analysis
from beatneat.automation import audio_quality_runs
from beatneat.automation.lanes import (
    CACHE_ONLY_OPERATIONS,
    LaneEntry,
    LanePolicy,
    LaneUnavailableError,
    scope_of,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _entry(activity_id: str, operation: str, lane: str, arguments: dict[str, Any]) -> LaneEntry:
    return LaneEntry(
        activity_id=activity_id,
        operation=operation,
        lane=lane,  # type: ignore[arg-type]
        scope=scope_of(operation, arguments),
    )


TRANCHE = _entry("t1", "library.tranche.execute", "write", {"tranche_id": "abc"})
WRITE_SAME = _entry("w1", "library.full_auto.execute", "write", {"paths": ["C:/m/a.mp3"]})


@pytest.mark.parametrize(
    ("operation", "arguments"),
    [
        ("library.audio_quality.analyze", {"paths": ["C:/m/a.mp3"]}),
        ("library.lyrics.batch.lookup", {"scope": {"library": True}}),
        ("library.mood.batch.measure", {"scope": {"paths": ["C:/m/a.mp3"]}}),
        ("library.tempo_key.batch.measure", {"scope": {"paths": ["C:/m/a.mp3"]}}),
    ],
)
def test_the_analysis_is_admitted_beside_a_tranche_and_a_write_of_its_own_files(
    operation: str, arguments: dict[str, Any]
) -> None:
    policy = LanePolicy(concurrent=True)
    analysis = _entry("a1", operation, "research", arguments)
    assert operation in CACHE_ONLY_OPERATIONS
    policy.admit(analysis, [TRANCHE])
    policy.admit(analysis, [WRITE_SAME])
    # A write starts beside a running analysis of the same file.
    policy.admit(WRITE_SAME, [analysis])
    policy.admit(TRANCHE, [analysis])
    # Other research still never runs on a file being written.
    research = _entry("r1", "library.deep_research", "research", {"paths": ["C:/m/a.mp3"]})
    with pytest.raises(LaneUnavailableError) as conflict:
        policy.admit(research, [TRANCHE])
    assert conflict.value.code == "lane_conflict"
    with pytest.raises(LaneUnavailableError):
        policy.admit(WRITE_SAME, [research])
    document = policy.document([analysis, TRANCHE])
    assert document["cache_only_operations"] == [
        "audio.trim.find",
        "library.audio_quality.analyze",
        # 0.8.37 (part RP): the full-decode verification of named files.
        "library.decode_verify.check",
        "library.lossy_origin.audit",
        "library.lyrics.batch.lookup",
        "library.mood.batch.measure",
        "library.tempo_key.batch.measure",
    ]
    assert document["concurrent_now"] is True


def test_with_the_lanes_taking_turns_the_analysis_waits_like_any_research() -> None:
    policy = LanePolicy(concurrent=False)
    analysis = _entry("a1", "library.audio_quality.analyze", "research", {"paths": ["C:/m/b.mp3"]})
    with pytest.raises(LaneUnavailableError) as busy:
        policy.admit(analysis, [TRANCHE])
    assert busy.value.code == "lane_busy"


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = [
        _track(music / "Main Library" / "Rush" / "01 Xanadu.mp3", title="Xanadu", number=1),
        _track(music / "Main Library" / "Rush" / "02 Cygnus.mp3", title="Cygnus", number=2),
    ]
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings({"duplicate_copies_analysis_workers": 1})
    analyser = _Analyser()
    monkeypatch.setattr(audio_quality_runs, "analyse_file", analyser)
    monkeypatch.setattr(audio_quality_runs, "resolve_ffmpeg", lambda _name: "ffmpeg")
    try:
        yield service, files, analyser
    finally:
        service.close()


def test_a_run_analyses_while_a_tranche_job_writes(library: Any) -> None:
    service, files, analyser = library
    writing = service.activity.begin(
        "library.tranche.execute", transport="test", arguments={"tranche_id": "t-1"}
    )
    try:
        result = service.audio_quality_missing(scope="library")
    finally:
        service.activity.end(writing)
    assert result["status"] == "completed"
    assert result["processed"] == len(files) and result["stored"] == len(files)
    assert result["lane_waits"] == 0 and result["lane_wait_seconds"] == 0
    assert len(analyser.calls) == len(files)
    # The synchronous analyze call is admitted beside the write too.
    second = service.activity.begin(
        "library.tranche.execute", transport="test", arguments={"tranche_id": "t-2"}
    )
    try:
        analysed = service.invoke(
            "library.audio_quality.analyze", {"paths": [str(files[0])], "reanalyze": True}
        )
    finally:
        service.activity.end(second)
    assert analysed["count"] == 1


def test_a_file_a_write_replaces_while_it_is_read_is_not_stored(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, files, analyser = library
    target = files[0]
    stat = target.stat()

    def replacing(path: Path, **options: Any) -> Any:
        profile = analyser(path, **options)
        if Path(path) == target:
            # A write promoted over the file: same size and time, another file.
            replacement = target.with_name(".promoted.tmp")
            replacement.write_bytes(target.read_bytes())
            os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            os.replace(replacement, target)
        return profile

    monkeypatch.setattr(audio_quality_runs, "analyse_file", replacing)
    before = quality_analysis.file_state(str(target))
    result = service.audio_quality_missing(scope="library")
    after = quality_analysis.file_state(str(target))
    assert before is not None and after is not None and before[:2] == after[:2]
    if before[2] and after[2] and before[2] != after[2]:
        assert result["by_status"].get("changed_during_analysis") == 1
        assert result["stored"] == len(files) - 1
    else:  # a file system without file ids compares by size and time only
        assert result["stored"] == len(files)


def test_changed_while_read_compares_size_time_and_file_id() -> None:
    assert not quality_analysis.changed_while_read((1, 2, 3), (1, 2, 3))
    assert quality_analysis.changed_while_read((1, 2, 3), (1, 2, 4))
    assert quality_analysis.changed_while_read((1, 2, 3), (1, 5, 3))
    assert not quality_analysis.changed_while_read((1, 2, 0), (1, 2, 9))
    assert quality_analysis.changed_while_read(None, (1, 2, 3))
    assert quality_analysis.changed_while_read((1, 2, 3), None)
