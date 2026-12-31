"""0.7.88 part B: ``library.audio_quality.analyze`` and ``library.audio_quality.missing``.

The decoded analysis is costly (a NAS read and an ffmpeg decode per file), so the run analyses
each file once, caches the profile by path, size and modification time, and selects only the
files of its scope without a current one; it runs in chunks admitted to the research lane, stops
between files and resumes by selecting again. A fake analyser and a temporary library only.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track

from beatneat.automation import audio_quality_runs
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.audio_quality_repository import AudioQualityStore, profile_key
from beatneat.domain import audio_quality as aq


class _Analyser:
    """A fake analyse_file: a decoded profile per file (failed for names holding 'bad')."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []
        self.lock = threading.Lock()

    def __call__(
        self,
        path: Path,
        *,
        ffmpeg: str | None,
        seconds: int = 0,
        decode: bool = True,
        is_cancelled: Any = None,
        timeout_seconds: float | None = None,
    ) -> aq.QualityProfile:
        with self.lock:
            self.calls.append((str(path), decode))
        header = aq.HeaderFacts(codec="mp3", bitrate_kbps=128.0, bitrate_mode="cbr")
        if "bad" in path.name.casefold():
            return aq.QualityProfile(header=header, status="failed", error="ffmpeg failed")
        if not decode:
            return aq.QualityProfile(header=header, status="header_only")
        return aq.QualityProfile(
            header=header,
            decoded=aq.DecodedFacts(seconds=10.0, cutoff_hz=16_000.0, cutoff_sharpness_db=50.0),
            status="analysed",
        )


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = {
        # Two copies of one song in two folders: a look-alike cluster of the duplicates audit.
        "copies": [
            _track(music / "Main Library" / "Rush" / "01 Xanadu.mp3", title="Xanadu", number=1),
            _track(music / "Device Copies" / "F01" / "Xanadu.mp3", title="Xanadu", number=None),
        ],
        "single": [
            _track(
                music / "Main Library" / "Rush" / "02 Cygnus.mp3",
                title="Cygnus",
                number=2,
                frames=500,
            )
        ],
        "books": [
            _track(
                music / "Audio Books" / "Book" / "Chapter 1.mp3",
                title="Chapter 1",
                number=1,
                album="Book",
                frames=700,
            )
        ],
    }
    service.add_root(music)
    service.scan(roots=[music])
    # The fake analyser runs in this process: one worker analyses inline (more start worker
    # processes, test_worker_processes_analyse_side_by_side).
    service.update_settings({"duplicate_copies_analysis_workers": 1})
    analyser = _Analyser()
    monkeypatch.setattr(audio_quality_runs, "analyse_file", analyser)
    monkeypatch.setattr(audio_quality_runs, "resolve_ffmpeg", lambda _name: "ffmpeg")
    try:
        yield service, music, files, analyser
    finally:
        service.close()


def test_the_scopes_select_the_files_without_a_current_profile(library: Any) -> None:
    service, music, files, _analyser = library
    candidates = service.invoke("library.audio_quality.missing", {"count_only": True})
    assert candidates["read_only"] and candidates["scope"] == "duplicate_candidates"
    assert sorted(candidates["sample"]) == sorted(str(path) for path in files["copies"])
    everything = service.audio_quality_missing(scope="library", count_only=True)
    assert everything["selected"] == 4
    service.update_settings({"duplicate_copies_analysis_skip_folders": ["Audio Books"]})
    skipped = service.audio_quality_missing(scope="library", count_only=True)
    assert skipped["selected"] == 3 and skipped["skipped_by_folder"] == 1
    assert (
        service.audio_quality_missing(scope="library", count_only=True, skip_folders=[])["selected"]
        == 4
    )
    below = service.audio_quality_missing(
        scope="library", roots=[music / "Main Library"], count_only=True
    )
    assert below["selected"] == 2
    named = service.audio_quality_missing(
        scope="library", paths=[files["single"][0], music / "Nowhere.mp3"], count_only=True
    )
    assert named["selected"] == 1 and named["not_current_inventory"] == 1
    with pytest.raises(ValueError, match="scope"):
        service.audio_quality_missing(scope="everything", count_only=True)
    with pytest.raises(ValueError, match="limit"):
        service.audio_quality_missing(limit=0)


def test_a_run_analyses_once_and_a_changed_file_again(library: Any) -> None:
    service, _music, files, analyser = library
    result = service.audio_quality_missing(scope="library")
    assert result["status"] == "completed" and result["processed"] == 4
    assert result["stored"] == 4 and result["by_status"] == {"analysed": 4}
    assert result["seconds_per_file_measured"] is not None
    store = AudioQualityStore(service.session_factory)
    stored = store.get_many([profile_key(path) for path in files["copies"]])
    assert all(row.decoded for row in stored.values())
    again = service.audio_quality_missing(scope="library")
    assert again["selected"] == 0 and len(analyser.calls) == 4
    # The file changed: analysed again (its old profile is not current any more).
    changed = files["single"][0]
    with changed.open("ab") as stream:
        stream.write(b"\x00" * 10)
    os.utime(changed, ns=(time.time_ns(), time.time_ns()))
    third = service.audio_quality_missing(scope="library")
    assert third["selected"] == 1 and analyser.calls[-1][0] == str(changed)


def test_failed_analyses_wait_for_include_failed_and_header_profiles_for_decoding(
    library: Any,
) -> None:
    service, music, _files, analyser = library
    bad = _track(
        music / "Main Library" / "Rush" / "03 Bad Song.mp3", title="Bad Song", number=3, frames=600
    )
    service.scan(selected_files=[bad])
    service.update_settings({"duplicate_copies_analysis_enabled": False})
    first = service.audio_quality_missing(scope="library")
    assert first["by_status"] == {"failed": 1, "header_only": 4}
    assert first["failures"][0]["path"] == str(bad)
    # Header facts only while decoding is off: nothing is missing then.
    assert service.audio_quality_missing(scope="library", count_only=True)["selected"] == 0
    service.update_settings({"duplicate_copies_analysis_enabled": True})
    # With decoding on, the header-only profiles are missing; the failed one waits.
    assert service.audio_quality_missing(scope="library", count_only=True)["selected"] == 4
    assert (
        service.audio_quality_missing(scope="library", count_only=True, include_failed=True)[
            "selected"
        ]
        == 5
    )
    calls = len(analyser.calls)
    service.audio_quality_missing(scope="library", reanalyze=True, limit=2)
    assert len(analyser.calls) == calls + 2


def test_a_cancelled_run_resumes_by_selecting_again(library: Any) -> None:
    service, _music, _files, analyser = library
    stop = threading.Event()

    def cancelled() -> bool:
        if analyser.calls:
            stop.set()
        return stop.is_set()

    stopped = service.audio_quality_missing(scope="library", is_cancelled=cancelled)
    assert stopped["status"] == "stopped" and stopped["cancelled"]
    assert stopped["processed"] < 4 and stopped["next_step"]
    resumed = service.audio_quality_missing(scope="library")
    assert resumed["status"] == "completed"
    assert stopped["processed"] + resumed["processed"] == 4


def test_a_chunk_waits_for_the_write_lane_only_while_the_lanes_take_turns(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 0.7.90 (part B): the analysis is a cache-only research operation; with
    # research_lane_concurrent on it runs beside any write (test_v0790b_analysis_lane.py), so
    # the wait is reproduced with the lanes taking turns.
    service, _music, files, analyser = library
    monkeypatch.setattr(audio_quality_runs, "LANE_WAIT_SECONDS", 0.05)
    service.activity.lanes.set_concurrent(False)
    writing = service.activity.begin(
        "library.full_auto.execute",
        transport="test",
        arguments={"paths": [str(files["copies"][0])]},
    )
    finished: dict[str, Any] = {}
    worker = threading.Thread(target=lambda: finished.update(r=service.audio_quality_missing()))
    worker.start()
    time.sleep(0.5)
    assert analyser.calls == []
    other = service.activity.begin(
        "library.full_auto.execute", transport="test", arguments={"paths": ["Q:/elsewhere.mp3"]}
    )
    service.activity.end(other)
    service.activity.end(writing)
    worker.join(timeout=30)
    assert finished["r"]["status"] == "completed" and finished["r"]["lane_waits"] >= 1


def test_analyze_named_files_reuses_the_cache(library: Any, tmp_path: Path) -> None:
    service, _music, files, analyser = library
    outside = _track(tmp_path / "Recovery" / "abc" / "Xanadu.mp3", title="Xanadu", number=None)
    result = service.invoke(
        "library.audio_quality.analyze", {"paths": [str(files["copies"][0]), str(outside)]}
    )
    assert result["count"] == 2 and result["stored"] == 2 and result["decode"]
    assert {document["source"] for document in result["profiles"]} == {"analysed"}
    document = result["profiles"][0]
    assert document["status"] == "analysed" and document["summary"].startswith("MP3")
    assert document["transcode"] is not None and document["profile"]["decoded"]
    again = service.analyze_audio_quality([files["copies"][0]])
    assert again["profiles"][0]["source"] == "cache" and len(analyser.calls) == 2
    service.analyze_audio_quality([files["copies"][0]], reanalyze=True)
    assert len(analyser.calls) == 3
    headers = service.analyze_audio_quality([files["single"][0]], decode=False)
    assert headers["profiles"][0]["status"] == "header_only" and not headers["decode"]
    with pytest.raises(ValueError, match="audio file"):
        service.analyze_audio_quality([tmp_path / "notes.txt"])
    with pytest.raises(ValueError, match="Choose at least one file"):
        service.analyze_audio_quality([])


def test_the_operations_are_in_the_catalog_lanes_and_runs(library: Any) -> None:
    from beatneat.automation.lanes import RESEARCH_OPERATIONS
    from beatneat.automation.runs import spec_of
    from beatneat.automation.service import _CAPABILITIES

    catalog = {item.name: item for item in _CAPABILITIES}
    for name in ("library.audio_quality.analyze", "library.audio_quality.missing"):
        assert catalog[name].mutates_database and not catalog[name].mutates_media
    assert "library.audio_quality.analyze" in RESEARCH_OPERATIONS
    assert "library.audio_quality.missing" not in RESEARCH_OPERATIONS
    spec = spec_of("library.audio_quality.missing")
    assert spec.stop == "between_items" and spec.resume == "all" and spec.items is None
    service, *_rest = library
    with pytest.raises(ValueError, match="skip_folders"):
        service.invoke("library.audio_quality.missing", {"skip_folders": "Audio Books"})


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_worker_processes_analyse_side_by_side(tmp_path: Path) -> None:
    """More than one worker analyses in worker processes (the measurements hold the GIL, so
    threads would share one core): real ffmpeg on synthetic MPEG frames, nothing faked."""

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        music = tmp_path / "Music"
        tracks = [
            _track(
                music / "Main Library" / "Rush" / f"0{number} {title}.mp3",
                title=title,
                number=number,
            )
            for number, title in enumerate(("Xanadu", "Madrigal", "Cygnus X-1"), start=1)
        ]
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings({"duplicate_copies_analysis_workers": 2})
        result = service.audio_quality_missing(scope="library")
        assert result["status"] == "completed" and result["worker_processes"] == 2
        assert result["by_status"] == {"analysed": 3} and result["stored"] == 3
        store = AudioQualityStore(service.session_factory)
        identities = [(str(path), path.stat().st_size, path.stat().st_mtime_ns) for path in tracks]
        assert len(store.current(identities)) == 3
        named = service.analyze_audio_quality(tracks, reanalyze=True)
        assert {document["source"] for document in named["profiles"]} == {"analysed"}
        assert named["stored"] == 3
        assert {document["status"] for document in named["profiles"]} == {"analysed"}
        # 0.8.36 (part RC): the shared pool's workers measure exactly what this process does.
        from beatneat.application import parallel_work

        assert parallel_work.SHARED_POOL.size >= 2
        service.update_settings({"duplicate_copies_analysis_workers": 1})
        here = service.analyze_audio_quality(tracks, reanalyze=True)

        def untimed(value: Any) -> Any:  # a profile's own timing is not a measurement
            if isinstance(value, dict):
                return {
                    key: untimed(item)
                    for key, item in value.items()
                    if not key.endswith("_at") and key != "analysis_seconds"
                }
            if isinstance(value, list):
                return [untimed(item) for item in value]
            return value

        def measured(result: dict[str, Any]) -> list[Any]:
            return [untimed(document) for document in result["profiles"]]

        assert measured(here) == measured(named)
    finally:
        service.close()
        from beatneat.application.parallel_work import shutdown_worker_pool

        shutdown_worker_pool(wait_seconds=5.0)
