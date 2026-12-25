"""0.8.62: the audit of files named as another format (with the .mka proposals) on 0.8.61's shared
controls: Start, Pause, Continue and Cancel, and "X of Y files done · N%".

Pause holds ``library.content_mismatch.audit`` between two chunks of files and keeps its position
in the run (checkpoint hooks); Continue reads on after the last file read, never reading a file
twice or skipping one, and its result is the uninterrupted audit's; Cancel discards the position;
``stop`` is the deprecated alias of Pause. The desktop tool's Pause and Continue use the same
position. No argument was added. Synthetic files only.
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from beatneat.audio.synthetic_media import matroska_tag, mp4_aac_bytes, write_matroska
from beatneat.automation import content_mismatch_operations as cm
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

AUDIT = "library.content_mismatch.audit"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, list[Path]]]:
    music = tmp_path / "Music"
    album = music / "Tide Pool" / "Low Tide"
    tags = [matroska_tag([("TITLE", "Low Tide"), ("ARTIST", "Tide Pool")], level=30)]
    files = [
        write_matroska(album / f"0{number} Song.webm", doc_type="webm", tags=tags)
        for number in range(1, 5)
    ]
    files.append(write_matroska(album / "05 Song.mkv", tags=tags))
    files.append(write_matroska(album / "06 Song.mka", tags=tags))
    aac = album / "07 Song.mp3"
    aac.write_bytes(mp4_aac_bytes(seconds=2.0, kbps=96, title="Song"))
    files.append(aac)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings({"matroska_rename_to_mka": True})
    try:
        yield service, files
    finally:
        service.close()


class _Reads:
    """Counts each file the audit reads; the second read waits until released."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, hold: bool = True) -> None:
        self.paths: list[str] = []
        self.entered = threading.Event()
        self.released = threading.Event()
        if not hold:
            self.released.set()
        real = cm.read_container
        lock = threading.Lock()

        def sniff(path: Any) -> Any:
            with lock:
                self.paths.append(str(path))
                second = len(self.paths) == 2
            if second:
                self.entered.set()
                assert self.released.wait(20)
            return real(path)

        monkeypatch.setattr(cm, "_CHUNK", 1)
        monkeypatch.setattr(cm, "read_container", sniff)


def _found(result: dict[str, Any]) -> list[tuple[str, str, str]]:
    return sorted((item["path"], item["kind"], item["suggested_path"]) for item in result["items"])


def test_the_audit_runs_on_the_checkpoint_hooks_with_no_new_argument() -> None:
    spec = RUN_SPECS[AUDIT]
    assert (spec.hooks, spec.stop, spec.resume, spec.resume_after_stop) == (
        "checkpoint",
        "between_items",
        "all",
        True,
    )


@pytest.mark.parametrize("stop", [False, True], ids=["pause", "deprecated-stop"])
def test_pause_keeps_the_place_and_continue_reads_on_without_repeating(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch, stop: bool
) -> None:
    service, files = library
    whole = service.invoke(AUDIT, {})
    reads = _Reads(monkeypatch)
    service.operation_runs.background = True
    run_id = service.submit_operation_run(AUDIT, {}, transport="test")["run_id"]
    try:
        assert reads.entered.wait(10)
        if stop:
            service.stop_operation_run(run_id)
        else:
            service.pause_operation_run(run_id)
    finally:
        reads.released.set()
    paused = service.get_operation_run(run_id, wait_seconds=30)
    assert paused["status"] == "paused" and paused["controls"]["resume"]
    assert paused["progress"]["done"] == 2 and paused["progress"]["total"] == len(files)
    assert f"2 of {len(files)} files done" in paused["progress"]["line"]
    assert reads.paths == [str(path) for path in sorted(files, key=str)][:2]

    resumed = service.resume_operation_run(run_id)
    assert resumed["run_id"] == run_id and resumed["segment"] == 2
    done = service.get_operation_run(run_id, wait_seconds=30)
    assert done["status"] == "completed"
    result = done["result"]
    # Every file read once, in order, across both segments, and the same result as one audit.
    assert Counter(reads.paths) == Counter(str(path) for path in files)
    assert reads.paths == [str(path) for path in sorted(files, key=str)]
    assert _found(result) == _found(whole)
    assert result["counts"]["checked"] == result["counts"]["files"] == len(files)
    assert result["counts"]["mka_names"] == whole["counts"]["mka_names"] == 5
    assert result["counts"]["mismatched"] == whole["counts"]["mismatched"] == 1
    assert "checkpoint" not in result


def test_cancel_discards_the_place_and_the_next_start_reads_every_file(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, files = library
    reads = _Reads(monkeypatch)
    service.operation_runs.background = True
    run_id = service.submit_operation_run(AUDIT, {}, transport="test")["run_id"]
    try:
        assert reads.entered.wait(10)
        service.pause_operation_run(run_id)
    finally:
        reads.released.set()
    assert service.get_operation_run(run_id, wait_seconds=30)["status"] == "paused"
    cancelled = service.cancel_operation_run(run_id)
    assert cancelled["outcome"] == "cancelled"
    assert service.get_operation_run(run_id)["status"] == "cancelled"
    with pytest.raises(ValueError):
        service.resume_operation_run(run_id)

    reads.paths.clear()
    fresh = service.submit_operation_run(AUDIT, {}, transport="test")["run_id"]
    done = service.get_operation_run(fresh, wait_seconds=30)
    assert done["status"] == "completed"
    assert sorted(reads.paths) == sorted(str(path) for path in files)


def test_a_place_saved_for_another_scope_or_setting_is_not_used(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, files = library
    saved: list[dict[str, Any]] = []
    stop = threading.Event()
    _Reads(monkeypatch, hold=False)

    def progress(done: int, _total: int, _text: str) -> None:
        if done == 3:
            stop.set()

    paused = service.content_mismatch_audit(
        is_cancelled=stop.is_set, progress=progress, save_checkpoint=saved.append
    )
    assert paused["cancelled"] is True and saved[-1]["checked"] == 3
    restarted: list[bool] = []
    service.update_settings({"matroska_rename_to_mka": False})
    other = service.content_mismatch_audit(
        checkpoint=saved[-1], restart_count=lambda: restarted.append(True)
    )
    assert restarted == [True] and other["counts"]["checked"] == len(files)
    service.update_settings({"matroska_rename_to_mka": True})
    named = service.content_mismatch_audit(
        paths=files[:2], checkpoint=saved[-1], restart_count=lambda: restarted.append(True)
    )
    assert restarted == [True, True] and named["counts"]["checked"] == 2
    kept = service.content_mismatch_audit(checkpoint=saved[-1])
    assert kept["counts"]["checked"] == len(files) and kept["counts"]["mka_names"] == 5


def test_the_tool_pauses_and_continues_from_the_same_place(
    library: tuple[AutomationService, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.tool_catalog import ADAPTERS

    service, files = library
    tool = ADAPTERS["content_mismatch"]
    assert tool.resumable and tool.continue_replaces and tool.progress_unit == "files"
    whole = tool.audit(service, lambda *_a: None, lambda: False)
    reads = _Reads(monkeypatch, hold=False)
    stop = threading.Event()
    reported: list[tuple[int, int]] = []

    def progress(done: int, total: int, _text: str) -> None:
        reported.append((done, total))
        if done == 2:
            stop.set()

    first = tool.audit(service, progress, stop.is_set)
    assert first.cancelled and first.next_offset == 2 and first.read == 2
    assert first.total == len(files)
    following = tool.audit(service, progress, lambda: False, offset=first.next_offset)
    assert not following.cancelled and following.next_offset is None
    assert following.read == following.total == len(files)
    assert reported[-1] == (len(files), len(files))
    assert sorted(reads.paths) == sorted(str(path) for path in files)
    # A Continue returns the whole list so far: the rows are the uninterrupted audit's.
    assert [row.key for row in following.rows] == [row.key for row in whole.rows]
    assert following.headline == whole.headline and following.counts == whole.counts
    assert whole.counts["rename"] == whole.found == sum(row.selectable for row in whole.rows)
    # A fresh audit (offset 0) starts over.
    reads.paths.clear()
    tool.audit(service, lambda *_a: None, lambda: False)
    assert len(reads.paths) == len(files)
