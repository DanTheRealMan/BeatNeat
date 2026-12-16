"""0.8.64 (review T1008m): what a paused run keeps, and what Deep Check-up goes back to.

* A result keeps the key of a run that can still go on, however many runs count it after;
  only the keys of finished runs give way first.
* A file counted without a save of its own (a more cautious result came first) is in the
  position saved in the same transaction as its credit.
* A walk refused because a newer decode without a stream check came first is not counted:
  Continue walks it again, and no file takes two turns.
* The read tries of a run never give way to new files: at the limit the run pauses and the
  files it tracks are settled first.
* Deep Check-up's Continue runs an incomplete stage again; a stage whose file kept another
  check's result is not complete; a walk that saved a file whose decode failed completes it.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.automation.test_v0864_decode_saves import _resume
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
from beatneat.db.operation_run_repository import OperationRunRepository

__all__ = ["library"]


def _unread(name: str, **_options: Any) -> tuple[Any, ...]:
    path, document, identity, reason = _decoded(name, 0)
    document.update(stream_state="unread", decode_warnings=2000)
    return path, document, identity, reason


def _run_row(service: Any, run_id: str, status: str) -> None:
    now = datetime.now(UTC).isoformat()
    with service.session_factory.begin() as session:
        runs = OperationRunRepository(session.connection())
        runs.insert(
            run_id=run_id,
            operation="library.decode_verify.audit",
            lane=None,
            status="running",
            transport="http",
            arguments={},
            items=[],
            owner="synthetic",
            owner_process_id=99999,
            now=now,
        )
        if status in {"completed", "cancelled"}:
            runs.update(run_id, status=status, finished_at=now)
        else:
            runs.update(run_id, status=status)


# -- a run that can go on keeps its credit (Medium) ---------------------------------------------


def test_later_runs_never_take_a_paused_runs_credit(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    pause = False

    def decode_then_pause(name: str, **_options: Any) -> Any:
        nonlocal pause
        pause = True
        return _unread(name)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_then_pause)
    part = service.audit_decodes(
        mode="all", paths=[first, second], limit=2, is_cancelled=lambda: pause
    )
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _unread)
    for _ in range(6):
        assert service.audit_decodes(mode="all", paths=[first], limit=1)["stored"] == 1
    assert verification_key(first) in _store(service).saved_by(part["run"])
    reads: list[str] = []

    def finish(name: str, **_options: Any) -> Any:
        reads.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", finish)
    service.audit_decodes(mode="all", paths=[first, second], limit=2, continuation=_resume(part))
    assert reads == [str(second)]


def test_the_keys_of_finished_runs_give_way_first(library: Any) -> None:
    service, _music, files, _decoder = library
    key = verification_key(files[0])
    store = _store(service)
    store.put_many([_earlier(files[0])])
    paused, finished = uuid4().hex, [uuid4().hex for _ in range(4)]
    _run_row(service, paused, "paused")
    for run in finished:
        _run_row(service, run, "completed")
    for run in [paused, *finished, "synthetic-latest"]:
        store.tag = run
        store.credit([key])
    assert store.saved_by(paused) == {key} and store.saved_by("synthetic-latest") == {key}
    assert store.saved_by(finished[0]) == frozenset() and store.saved_by(finished[1]) == frozenset()
    assert store.saved_by(finished[3]) == {key}


def test_a_result_names_at_most_sixteen_runs(library: Any) -> None:
    service, _music, files, _decoder = library
    key = verification_key(files[0])
    store = _store(service)
    store.put_many([_earlier(files[0])])
    runs = [f"synthetic-{index:02d}" for index in range(18)]
    for run in runs:  # none of them finished (no operation run names them)
        store.tag = run
        store.credit([key])
    assert len(_row(service, files[0]).credited) == 16
    assert store.saved_by(runs[1]) == frozenset() and store.saved_by(runs[2]) == {key}


# -- the credit and the count are saved together (Medium) --------------------------------------


def test_a_file_counted_without_a_save_is_in_the_position_of_its_transaction(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first = sorted(files, key=verification_key)[0]
    positions: list[int] = []

    def overlapped(name: str, **_options: Any) -> Any:
        _store(service).put_many([_earlier(first, decode_errors=9)])
        return _unread(name)

    def position(_session: Any, checkpoint: Any) -> None:
        positions.append(int(checkpoint["processed"]))

    monkeypatch.setattr(decode_verify_runs, "verify_detached", overlapped)
    result = service.audit_decodes(mode="all", paths=[first], position=position)
    assert result["unsaved"] == {"kept_more_cautious": 1} and result["processed"] == 1
    assert positions == [1], positions


# -- a refused walk takes one turn (Medium) -----------------------------------------------------


def test_a_walk_refused_for_a_newer_decode_is_walked_again_without_a_second_turn(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    _store(service).put_many([_earlier(first), _earlier(second)])
    original = DecodeVerifyStore.save_stream_checks
    pause = False

    def newer_decode_first(
        store: DecodeVerifyStore, entries: Any, *arguments: Any, **options: Any
    ) -> Any:
        nonlocal pause
        if entries and not pause:
            _store(service).put_many([_earlier(first, decode_warnings=1)])
            pause = True
        return original(store, entries, *arguments, **options)

    monkeypatch.setattr(decode_verify_runs, "SAVE_BATCH", 1)
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walk_whole)
    with monkeypatch.context() as patched:
        patched.setattr(DecodeVerifyStore, "save_stream_checks", newer_decode_first)
        part = service.audit_decodes(
            mode="stream_only",
            paths=[first, second],
            limit=2,
            workers=1,
            is_cancelled=lambda: pause,
        )
    assert part["stored"] == 0 and part["processed"] == 0, part
    walks: list[str] = []

    def walk(name: str, size: int, mtime: int) -> Any:
        walks.append(name)
        return _walk_whole(name, size, mtime)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    service.audit_decodes(
        mode="stream_only", paths=[first, second], limit=2, workers=1, continuation=_resume(part)
    )
    assert walks == [str(first), str(second)], walks
    assert all(
        _row(service, path).measurement.stream_state == "checked" for path in (first, second)
    )


# -- read tries never give way to new files (Medium) --------------------------------------------


def test_a_try_count_is_never_dropped_for_a_new_file() -> None:
    tries = {"a": 1, "b": 2}
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(decode_verify_runs, "MAX_SKIPPED", 2)
        assert decode_verify_runs._one_more_try(tries, "c") is None  # no room: not tracked
        assert tries == {"a": 1, "b": 2}
        assert decode_verify_runs._one_more_try(tries, "b") is True  # its third try
        assert decode_verify_runs._one_more_try(tries, "c") is False  # a settled count gave way
        assert tries == {"b": 3, "c": 1} or tries == {"a": 1, "c": 1}


@pytest.mark.parametrize("mode", ["missing", "stream_only"])
def test_at_the_limit_of_tracked_files_the_run_settles_them_first(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    if mode == "stream_only":
        _store(service).put_many([_earlier(path) for path in ordered])
    monkeypatch.setattr(decode_verify_runs, "MAX_SKIPPED", 2)
    monkeypatch.setattr(
        decode_verify_runs, "verify_detached", lambda name, **_: (name, None, None, "unavailable")
    )
    monkeypatch.setattr(
        decode_verify_runs, "check_stream_detached", lambda name, *_: (name, None, 0, "unreadable")
    )
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: True)
    options: dict[str, Any] = {"workers": 1} if mode == "stream_only" else {}
    part = service.audit_decodes(mode=mode, paths=ordered, **options)
    assert part["stop_reason"] == "read_again" and len(part["unread"]) == 2, part
    parts = 1
    while part["status"] == "paused":
        part = service.audit_decodes(
            mode=mode, paths=ordered, continuation=_resume(part), **options
        )
        parts += 1
        assert parts <= 6, part
    assert part["status"] == "completed" and part["checkpoint"]["processed"] == 3, part
    # Each file was given up on its third try (the list keeps the latest MAX_SKIPPED of them).
    assert set(part["skipped"]) < {verification_key(path) for path in ordered}
    assert len(part["skipped"]) == 2


# -- Deep Check-up goes back to what it left (Medium, Low) --------------------------------------


def test_continue_of_a_deep_check_up_runs_its_incomplete_stage_again(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path, *others = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(other, codec="flac") for other in others])
    monkeypatch.setattr(
        decode_verify_runs, "verify_detached", lambda name, **_: (name, None, None, "unavailable")
    )
    stop = False

    def stop_after_the_stage(_done: int, _total: int, message: str) -> None:
        nonlocal stop
        stop = stop or message.endswith("is not complete")

    checks = ["decode_verify", "cover_facts"]
    first = run_deep_checkup(
        service,
        service._settings(),
        checks=checks,
        is_cancelled=lambda: stop,
        progress=stop_after_the_stage,
    )
    assert first["cancelled"] and first["items"][0]["status"] == "unavailable", first
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    second = run_deep_checkup(service, service._settings(), checks=checks, previous_result=first)
    assert not second["cancelled"] and _row(service, path) is not None, second
    assert second["checkpoint"]["done"]["decode_verify"] == 1, second
    assert second["items"][0]["status"] != "unavailable", second


def test_a_stage_whose_file_kept_another_checks_result_is_not_complete(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path, *others = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(other, codec="flac") for other in others])

    def overlapped(name: str, **_options: Any) -> Any:
        _store(service).put_many([_earlier(path, decode_errors=9)])
        return _unread(name)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", overlapped)
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    item = result["items"][0]
    assert result["checkpoint"]["done"]["decode_verify"] == 0, result
    assert (item["status"], item["reason"], item["saved"]) == ("unavailable", "superseded", 0)


def test_a_walk_that_saved_a_file_whose_decode_failed_completes_the_stage(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path, *others = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(path, decode_warnings=2000), *[_earlier(o, codec="flac") for o in others]]
    )
    monkeypatch.setattr(
        decode_verify_runs,
        "verify_detached",
        lambda name, **_: (name, None, None, "the synthetic decoder stopped midway"),
    )
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walk_whole)
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    assert _row(service, Path(path)).measurement.stream_state == "checked"
    assert result["checkpoint"]["done"]["decode_verify"] == 1, result
    assert result["items"][0]["status"] != "unavailable", result
