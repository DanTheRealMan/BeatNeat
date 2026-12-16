"""0.7.87: ``library.fingerprint.missing`` fingerprints every file not fingerprinted yet.

Example: fingerprinting a library once took a separate script of 501
``library.fingerprint`` calls of 256 paths (about 49 s each, 7 hours, Audio Books left out),
resumed by its own chunk receipts, whose calls were refused ``lane_conflict`` while a tranche
wrote. The operation selects the files itself (``fingerprint_skip_folders`` leaves folders out),
runs in chunks admitted one at a time to the research lane (a write of a chunk's file makes that
chunk wait, nothing else), stops between files and resumes by selecting again. A fake fpcalc
and a temporary library only.
"""

from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track

from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.automation import fingerprint_runs
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


class _Fpcalc:
    """A fake fpcalc: a deterministic fingerprint per file, counted."""

    calls: ClassVar[list[str]] = []

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def availability(self) -> FingerprintAvailability:
        return FingerprintAvailability(available=True, executable="fpcalc", reason="")

    def fingerprint(self, path: Path) -> FingerprintResult:
        _Fpcalc.calls.append(str(path))
        digest = hashlib.sha256(str(path).encode()).hexdigest()[:24]
        return FingerprintResult(fingerprint=f"AQAD{digest}", duration_seconds=12.0)


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = {
        "album": [
            _track(
                music / "Main Library" / "Rush" / f"0{n} Song {n}.mp3", title=f"Song {n}", number=n
            )
            for n in (1, 2, 3)
        ],
        "books": [
            _track(
                music / "Audio Books" / "A Book" / f"Chapter {n}.mp3",
                title=f"Chapter {n}",
                number=n,
                album="A Book",
            )
            for n in (1, 2)
        ],
        "other": [_track(music / "Other" / "Loose.mp3", title="Loose", number=None)],
    }
    service.add_root(music)
    service.scan(roots=[music])
    _Fpcalc.calls = []
    monkeypatch.setattr(fingerprint_runs, "ChromaprintAdapter", _Fpcalc)
    try:
        yield service, music, files
    finally:
        service.close()


def test_count_only_selects_the_missing_files_and_leaves_skipped_folders_out(library: Any) -> None:
    service, music, _files = library
    service.update_settings({"fingerprint_skip_folders": ["audio books"]})

    counted = service.invoke("library.fingerprint.missing", {"count_only": True})

    assert counted["read_only"] is True and counted["selected"] == 4
    assert counted["skipped_by_folder"] == 2 and counted["skip_folders"] == ["audio books"]
    assert _Fpcalc.calls == []
    # One call's skip_folders overrides the setting (an empty list skips nothing); a folder path
    # is a folder too.
    everything = service.invoke(
        "library.fingerprint.missing", {"count_only": True, "skip_folders": []}
    )
    assert everything["selected"] == 6
    by_path = service.invoke(
        "library.fingerprint.missing",
        {"count_only": True, "skip_folders": [str(music / "Main Library")]},
    )
    assert by_path["selected"] == 3 and by_path["skipped_by_folder"] == 3


def test_the_run_fingerprints_them_once_and_a_second_run_finds_nothing(library: Any) -> None:
    service, _music, files = library
    service.update_settings(
        {"fingerprint_skip_folders": ["Audio Books"], "fingerprint_run_chunk_size": 16}
    )
    positions: list[tuple[int, int]] = []

    result = service.fingerprint_missing(
        progress=lambda done, total, _message: positions.append((done, total))
    )

    assert result["status"] == "completed", result
    assert result["selected"] == 4 and result["processed"] == 4
    assert result["by_state"] == {"ready": 4} and result["fingerprinted"] == 4
    assert result["failures"] == [] and result["next_step"] is None
    assert sorted(_Fpcalc.calls) == sorted(str(path) for path in (*files["album"], *files["other"]))
    assert positions[-1] == (4, 4)
    again = service.fingerprint_missing()
    assert again["selected"] == 0 and again["processed"] == 0
    # The skipped folder is fingerprinted once it is no longer skipped.
    books = service.fingerprint_missing(skip_folders=[])
    assert books["selected"] == 2 and books["fingerprinted"] == 2


def test_named_paths_roots_and_limit_narrow_the_selection(library: Any) -> None:
    service, music, files = library
    named = service.fingerprint_missing(paths=[files["album"][0], music / "Nowhere.mp3"])
    assert named["selected"] == 1 and named["not_current_inventory"] == 1
    below = service.fingerprint_missing(roots=[music / "Main Library"], count_only=True)
    assert below["selected"] == 2  # the first album track is fingerprinted already
    limited = service.fingerprint_missing(limit=2)
    assert limited["selected"] == 2 and limited["fingerprinted"] == 2
    with pytest.raises(ValueError, match="limit"):
        service.fingerprint_missing(limit=0)


def test_a_cancelled_run_stops_between_files_and_resumes_by_selecting_again(
    library: Any,
) -> None:
    service, _music, _files = library
    service.update_settings({"fingerprint_run_chunk_size": 16, "fingerprint_run_workers": 1})
    stop = threading.Event()
    original = _Fpcalc.fingerprint

    def slow(self: _Fpcalc, path: Path) -> FingerprintResult:
        result = original(self, path)
        if len(_Fpcalc.calls) == 2:
            stop.set()
        return result

    _Fpcalc.fingerprint = slow  # type: ignore[method-assign]
    try:
        stopped = service.fingerprint_missing(is_cancelled=stop.is_set)
    finally:
        _Fpcalc.fingerprint = original  # type: ignore[method-assign]

    assert stopped["status"] == "stopped" and stopped["cancelled"] is True
    assert stopped["processed"] == 2 and stopped["not_processed"] == 4
    assert "Continue fingerprinting" in stopped["next_step"]
    resumed = service.fingerprint_missing()
    assert resumed["selected"] == 4 and resumed["fingerprinted"] == 4


def test_a_chunk_a_running_write_names_waits_for_the_lane_and_other_writes_run_beside(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = library
    monkeypatch.setattr(fingerprint_runs, "LANE_WAIT_SECONDS", 0.05)
    service.update_settings({"fingerprint_run_chunk_size": 16})
    # A write of one of the files is running (the write lane).
    writing = service.activity.begin(
        "library.full_auto.execute",
        transport="test",
        arguments={"paths": [str(files["album"][0])]},
    )
    finished: dict[str, Any] = {}

    def run() -> None:
        finished["result"] = service.fingerprint_missing()

    worker = threading.Thread(target=run)
    worker.start()
    time.sleep(0.5)
    # The chunk waits: nothing was fingerprinted while the write runs.
    assert _Fpcalc.calls == []
    # A write of a file outside every chunk of the run is admitted beside it.
    other = service.activity.begin(
        "library.full_auto.execute", transport="test", arguments={"paths": ["Q:/elsewhere.mp3"]}
    )
    service.activity.end(other)
    service.activity.end(writing)
    worker.join(timeout=30)

    result = finished["result"]
    assert result["status"] == "completed" and result["fingerprinted"] == 6
    assert result["lane_waits"] >= 1
    # The run left the research lane: a write of its files is admitted again.
    again = service.activity.begin(
        "library.full_auto.execute", transport="test", arguments={"paths": [str(files["album"][0])]}
    )
    service.activity.end(again)


def test_every_interface_runs_it(library: Any) -> None:
    service, _music, _files = library
    from beatneat.automation.runs import spec_of
    from beatneat.automation.service import _CAPABILITIES

    capability = {item.name: item for item in _CAPABILITIES}["library.fingerprint.missing"]
    assert capability.mutates_database and not capability.mutates_media
    spec = spec_of("library.fingerprint.missing")
    assert spec.stop == "between_items" and spec.resume == "all" and spec.items is None
    counted = service.invoke("library.fingerprint.missing", {"count_only": True, "limit": 3})
    assert counted["selected"] == 3
    with pytest.raises(ValueError, match="skip_folders"):
        service.invoke("library.fingerprint.missing", {"skip_folders": "Audio Books"})
