"""0.8.64 (review T1008n): each Continue checks up to the run's limit again, and what is left.

* Coordinator ruling: a Continue's limit is per part. "Continue checks up to N more files",
  N being the run's limit; the credit, skip list and read tries only spare work.
* The read tries carried are those of the files the part can still choose: a file now current or
  out of scope frees its slot.
* A walk whose file changed since it was walked (its result is now of other bytes, or gone) is
  not counted: it is "changed while it was checked".
* Deep Check-up's walk stage is not complete when a walk was refused for another check's result.
* A walk saved after a failed decode clears the reason of that same file only.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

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
from beatneat.db.decode_verify_repository import DecodeVerifyStore, verification_key
from beatneat.ui.decode_verify_dialog import result_text

__all__ = ["library"]


def _gone(name: str, **_options: Any) -> tuple[Any, ...]:
    return name, None, None, "unavailable"


# -- a Continue's limit is per part (coordinator ruling) ----------------------------------------


@pytest.mark.parametrize("mode", ["missing", "stream_only"])
def test_each_continue_checks_up_to_the_limit_again(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, music, files, _decoder = library
    scope = sorted([*files, *_more_tracks(service, music, 6)], key=verification_key)
    options: dict[str, Any] = {"mode": mode, "paths": scope, "limit": 3}
    if mode == "stream_only":
        _store(service).put_many([_earlier(path) for path in scope])
        options["workers"] = 1
    pause = False
    reads: list[str] = []

    def decode_then_pause(name: str, **_options: Any) -> Any:
        nonlocal pause
        pause = True
        reads.append(name)
        return _decoded(name, 0)

    def walk_then_pause(name: str, size: int, mtime: int) -> Any:
        nonlocal pause
        pause = True
        reads.append(name)
        return _walk_whole(name, size, mtime)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_then_pause)
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk_then_pause)
    part = service.audit_decodes(**options, is_cancelled=lambda: pause)
    assert part["stored"] == 1 and "Continue checks up to 3 more files" in part["next_step"], part
    assert "Continue checks up to 3 more files" in result_text(part), result_text(part)
    pause = False
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda n, **_: _decoded(n, 0))
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walk_whole)
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    assert resumed["stored"] == 3, resumed  # a fresh limit of 3, after the 1 saved before


# -- the read tries carried are those of files the part can choose (Medium) --------------------


def test_files_made_current_meanwhile_free_their_read_tries(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second, last = sorted(files, key=verification_key)
    monkeypatch.setattr(decode_verify_runs, "MAX_SKIPPED", 2)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _gone)
    part = service.audit_decodes(paths=files)
    assert part["stop_reason"] == "read_again" and len(part["unread"]) == 2, part
    _store(service).put_many([_earlier(path, codec="flac") for path in (first, second)])
    part = service.audit_decodes(paths=files, continuation=_resume(part))
    assert part["unread"] == {verification_key(last): 1}, part


def test_a_full_table_of_tries_for_settled_files_takes_a_new_file(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second, last = sorted(files, key=verification_key)
    monkeypatch.setattr(decode_verify_runs, "MAX_SKIPPED", 2)
    monkeypatch.setattr(
        decode_verify_runs, "check_stream_detached", lambda n, *_: (n, None, 0, "x")
    )
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: True)
    _store(service).put_many([_earlier(path) for path in files])
    paused = {
        "checkpoint": {"processed": 0},
        "attempted_through": None,
        "skipped": [],
        "unread": {verification_key(first): 1, verification_key(second): 1},
        "run": "synthetic-run",
    }
    # Both tracked files got their glitch check meanwhile: only the last is still to walk.
    store = _store(service)
    store.put_many(
        [
            _earlier(path, crc_studied=True, stream_state="checked", stream_frames=4_600)
            for path in (first, second)
        ]
    )
    part = service.audit_decodes(
        mode="stream_only", paths=files, workers=1, continuation=_resume(paused)
    )
    assert part["unread"] == {verification_key(last): 1}, part


# -- a walk of bytes that changed is not counted (Medium) ---------------------------------------


def test_a_walk_whose_file_changed_meanwhile_is_not_counted(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    _store(service).put_many([_earlier(first), _earlier(second)])
    pause = False
    positions: list[int] = []

    def walk(name: str, size: int, mtime: int) -> Any:
        nonlocal pause
        found = _walk_whole(name, size, mtime)
        if not pause:
            with first.open("ab") as stream:
                stream.write(b"synthetic new bytes")
            service.scan(selected_files=[first])
            _store(service).put_many([_earlier(first)])
            pause = True
        return found

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    part = service.audit_decodes(
        mode="stream_only",
        paths=[first, second],
        workers=1,
        limit=2,
        is_cancelled=lambda: pause,
        position=lambda _session, checkpoint: positions.append(checkpoint["processed"]),
    )
    assert part["processed"] == 0 and max(positions, default=0) == 0, (part, positions)
    assert part["by_status"].get("changed_during_check") == 1, part["by_status"]


# -- Deep Check-up's walk stage counts only its own saves (Medium) -----------------------------


@pytest.mark.parametrize("winner", ["walked", "decode_only"])
def test_a_walk_stage_refused_for_another_checks_result_is_not_complete(
    library: Any, monkeypatch: pytest.MonkeyPatch, winner: str
) -> None:
    service, _music, files, _decoder = library
    path, *others = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path), *[_earlier(o, codec="flac") for o in others]])
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walk_whole)
    original = DecodeVerifyStore.save_stream_checks

    def another_check_first(store: DecodeVerifyStore, entries: Any, *args: Any, **kw: Any) -> Any:
        extra = (
            {"crc_studied": True, "stream_state": "checked", "stream_frames": 4_600}
            if winner == "walked"
            else {"decode_warnings": 1}
        )
        _store(service).put_many([_earlier(path, **extra)])
        return original(store, entries, *args, **kw)

    monkeypatch.setattr(DecodeVerifyStore, "save_stream_checks", another_check_first)
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    item = result["items"][0]
    assert result["checkpoint"]["done"]["decode_verify"] == 0, result
    assert item["status"] == "unavailable" and item.get("incomplete") is True, item
    assert "current result" not in item["summary"], item


# -- a saved walk clears its own file's reason (Low) --------------------------------------------


def test_a_walk_saved_for_one_file_leaves_another_files_failed_decode_named(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    failed, recoverable, done = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(recoverable, decode_warnings=2000), _earlier(done, codec="flac")]
    )

    def decode(name: str, **_options: Any) -> Any:
        if name == str(failed):
            return name, None, None, "the synthetic decoder stopped midway"
        return _gone(name)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walk_whole)
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    item = result["items"][0]
    assert _row(service, recoverable).measurement.stream_state == "checked"
    assert (item["status"], item["reason"], item["saved"]) == ("unavailable", "not_completed", 1)
    assert "the decode was not completed" in item["summary"], item
    assert "could not be read" not in item["summary"], item
