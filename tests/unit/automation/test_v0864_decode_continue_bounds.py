"""0.8.64 (review T1008o): what a Continue takes, and what a Deep Check-up stage claims.

* A run's credit is for the bytes it counted: a file whose bytes changed while the run was
  paused is checked again by Continue (in every mode).
* Deep Check-up never marks a counted stage complete on another run's save: a file another run
  checked before the stage reached it leaves the stage incomplete, and says so.
* A saved fallback walk clears its file's reason also past the failures listed in the result.
* A pause at the limit's boundary still says how to Continue (the run can go on).
* Coordinator ruling: files that keep changing between parts are an accepted limitation, and a
  single Continue ends within its limit all the same.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0864_decode_saves import _more_tracks, _resume
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import (
    _decoded,
    _earlier,
    _row,
    _store,
    _walk_whole,
)

from beatneat.automation import decode_verify_runs
from beatneat.automation.checkup_operations import run_deep_checkup
from beatneat.db.decode_verify_repository import verification_key
from beatneat.ui.decode_verify_dialog import result_text

__all__ = ["library"]


def _replace_bytes(service: Any, path: Path) -> None:
    with path.open("ab") as stream:
        stream.write(b"new synthetic bytes")
    service.scan(selected_files=[path])


def _current(service: Any, path: Path) -> bool:
    row = _row(service, path)
    info = path.stat()
    return row is not None and row.current_for(info.st_size, info.st_mtime_ns)


def _settle(service: Any, run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        run = service.get_operation_run(run_id, items_limit=0, wait_seconds=0.3)
        if run["status"] not in {"queued", "running"}:
            return run
    pytest.fail("The synthetic operation did not settle.")


# -- a run's credit is for the bytes it counted (Medium) ----------------------------------------


@pytest.mark.parametrize("mode", ["missing", "all", "not_verified_since"])
def test_continue_checks_a_file_whose_bytes_changed_during_the_pause(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    options: dict[str, Any] = {"mode": mode, "paths": [first, second], "limit": 2}
    if mode == "not_verified_since":
        options["since"] = "2000-01-01"
    calls: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        calls.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    part = service.audit_decodes(**options, is_cancelled=lambda: bool(calls))
    assert part["stored"] == 1 and calls == [str(first)]
    _replace_bytes(service, first)
    assert part["run"] in _row(service, first).credited and not _current(service, first)
    calls.clear()
    service.audit_decodes(**options, continuation=_resume(part))
    assert str(first) in calls, calls
    assert _current(service, first)


# -- Deep Check-up claims only its own work (Medium) --------------------------------------------


@pytest.mark.parametrize("winner_at", ["after_count", "at_walk_selection"])
def test_a_stage_another_run_did_is_not_complete_as_its_own(
    library: Any, monkeypatch: pytest.MonkeyPatch, winner_at: str
) -> None:
    service, _music, files, _decoder = library
    target, *others = sorted(files, key=verification_key)
    store = _store(service)
    store.put_many([_earlier(target), *[_earlier(path, codec="flac") for path in others]])
    real_audit = service.audit_decodes
    won: list[int] = []

    def another_run_walks_it() -> None:
        if not won:
            walked = _earlier(target, crc_studied=True, stream_state="checked", stream_frames=28)
            won.append(store.put_many([walked]))

    def audit(**options: Any) -> dict[str, Any]:
        if winner_at == "at_walk_selection" and options.get("mode") == "stream_only":
            another_run_walks_it()
        return real_audit(**options)

    def advance(_done: int, _total: int, words: str) -> None:
        if winner_at == "after_count" and words == "Running the read-only deep check-up":
            another_run_walks_it()

    monkeypatch.setattr(service, "audit_decodes", audit)
    result = run_deep_checkup(
        service, service._settings(), checks=["decode_verify"], progress=advance
    )
    item = result["items"][0]
    assert won == [1]
    assert result["checkpoint"]["scope"]["decode_verify"] == 1
    assert result["checkpoint"]["done"]["decode_verify"] == 0, item
    assert item.get("incomplete") is True and item["saved"] == 0, item
    assert "already checked by another run" in item["summary"], item


# -- a saved fallback walk clears its reason past the listed failures (Low) ---------------------


def test_saved_fallback_walks_clear_their_reasons_past_the_listed_failures(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    monkeypatch.setattr(decode_verify_runs, "MAX_LISTED_FAILURES", 2)
    store = _store(service)
    store.put_many([_earlier(path, decode_warnings=2000) for path in files])
    monkeypatch.setattr(
        decode_verify_runs,
        "verify_detached",
        lambda name, **_: (name, None, None, "the synthetic decoder stopped midway"),
    )
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walk_whole)
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    item = result["items"][0]
    assert all(_row(service, path).measurement.stream_state == "checked" for path in files)
    assert result["checkpoint"]["done"]["decode_verify"] == len(files)
    assert item.get("incomplete") is not True, item


# -- a pause at the limit's boundary still says how to Continue (Low) ---------------------------


@pytest.mark.parametrize("mode", ["missing", "stream_only"])
def test_a_pause_at_the_limit_boundary_names_continue(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    options: dict[str, Any] = {"mode": mode, "paths": [str(path) for path in ordered], "limit": 1}
    if mode == "stream_only":
        options["workers"] = 1
        _store(service).put_many([_earlier(path) for path in ordered])
    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def record(name: str) -> None:
        calls.append(name)
        if len(calls) == 1:
            entered.set()
            assert release.wait(10)

    def decode(name: str, **_options: Any) -> Any:
        record(name)
        return _decoded(name, 0)

    def walk(name: str, size: int, mtime: int) -> Any:
        record(name)
        return _walk_whole(name, size, mtime)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    service.operation_runs.background = True
    run_id = service.submit_operation_run("library.decode_verify.audit", options)["run_id"]
    try:
        assert entered.wait(10)
        service.pause_operation_run(run_id)
    finally:
        release.set()
    paused = _settle(service, run_id)
    assert paused["status"] == "paused" and paused["controls"]["continue"], paused
    part = paused["result"]
    assert (part["stored"], part["selected"]) == (1, 1), part
    shown = "Continue checks up to 1 more file."
    assert shown in str(part["next_step"]), part["next_step"]
    assert shown in result_text(part)
    service.resume_operation_run(run_id)
    resumed = _settle(service, run_id)
    assert resumed["status"] == "completed" and resumed["result"]["stored"] == 1, resumed
    assert calls == [str(ordered[0]), str(ordered[1])]


def test_a_finished_limited_part_names_no_continue(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop after the last file of the whole scope leaves nothing for Continue to check."""

    service, _music, files, _decoder = library
    calls: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        calls.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    part = service.audit_decodes(
        paths=files, limit=len(files), is_cancelled=lambda: len(calls) == len(files)
    )
    assert part["stored"] == len(files) and part["stop_reason"] == "cancelled", part
    assert "Continue" not in str(part["next_step"]), part["next_step"]
    assert "Continue" not in result_text(part), result_text(part)


# -- files that keep changing: each Continue ends within its limit (ruling) ---------------------


def test_a_continue_ends_within_its_limit_when_every_file_keeps_changing(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, files, _decoder = library
    paths = [*files, *_more_tracks(service, music, 5)]
    store = _store(service)
    store.put_many([_earlier(path) for path in paths])
    monkeypatch.setattr(decode_verify_runs, "MAX_SKIPPED", 2)
    walked: list[str] = []

    def walk(name: str, size: int, mtime: int) -> Any:
        walked.append(name)
        outcome = _walk_whole(name, size, mtime)
        _replace_bytes(service, Path(name))
        store.put_many([_earlier(Path(name))])
        return outcome

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    options = {"mode": "stream_only", "paths": paths, "limit": 3, "workers": 1}
    part = service.audit_decodes(**options)
    for _continue in range(4):
        walked.clear()
        part = service.audit_decodes(**options, continuation=_resume(part))
        assert len(walked) <= 3, walked  # one Continue: at most its limit, then it ends
        assert part["status"] in {"paused", "completed"}, part
        assert part["processed"] <= 3, part
