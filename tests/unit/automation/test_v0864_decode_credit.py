"""0.8.64 (review T1008l): a run's credit, its last files and the header a save is judged with.

* The runs that counted a file are kept with its result (the latest few), and a save of the
  same bytes keeps them: a named Verify after a Pause leaves the paused run's count as it was.
  A file counted without a save of its own (a more cautious result came first) is credited too.
* Continue of "Every file again" leaves out what the run counted, never what the clock says;
  only a position of an earlier release (no run key) keeps the date rule.
* A run that leaves files to read again (each under its few tries) ends paused, for Continue.
* The glitch check alone saves nothing beside a verdict judged with another header finding than
  the Library's: the file waits for the next full check, which takes it.
* A named Verify of a file that joins the Library while it is read is judged with that row's
  header finding, or not saved.
* The deep check-up is not complete after a decode that was not completed, or a file that left
  the Library while it was read.
* A file given twice in one save is settled against the earlier entry as it was joined.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0864_decode_saves import (
    _header_finding,
    _resume,
    _short,
)
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import (
    _decoded,
    _earlier,
    _row,
    _store,
    _walk_whole,
)

from beatneat.application.decode_damage import held_keys
from beatneat.automation import decode_verify_runs
from beatneat.automation.checkup_operations import run_deep_checkup
from beatneat.db import decode_verify_repository
from beatneat.db.decode_verify_repository import verification_key
from beatneat.ui.decode_verify_dialog import result_text

__all__ = ["library"]

AUDIT = "library.decode_verify.audit"


def _unread(name: str, **_options: Any) -> tuple[Any, ...]:
    """A whole decode whose stream could not be walked (it stays due for the glitch check)."""

    path, document, identity, reason = _decoded(name, 0)
    document.update(stream_state="unread", decode_warnings=2000)
    return path, document, identity, reason


def _settle(service: Any, run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        row = service.get_operation_run(run_id, items_limit=0, wait_seconds=0.5)
        if row["status"] not in {"queued", "running"}:
            return row
    pytest.fail("The synthetic run did not settle.")


def _held(service: Any, path: Path) -> bool:
    return verification_key(path) in held_keys(service.session_factory, service._settings())


# -- a run's credit survives a later save of the same bytes (Medium) ---------------------------


def test_a_named_verify_after_a_pause_keeps_the_paused_runs_count(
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
    part = service.audit_decodes(paths=[first, second], limit=2, is_cancelled=lambda: pause)
    assert part["stored"] == 1 and _store(service).saved_by(part["run"]) == {
        verification_key(first)
    }
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _unread)
    assert service.check_decodes([first], reverify=True)["stored"] == 1
    assert _store(service).saved_by(part["run"]) == {verification_key(first)}
    reads: list[str] = []

    def finish(name: str, **_options: Any) -> Any:
        reads.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", finish)
    continued = service.audit_decodes(paths=[first, second], limit=2, continuation=_resume(part))
    assert reads == [str(second)] and continued["stored"] == 1, continued


def test_a_file_keeps_the_last_runs_that_counted_it_until_its_bytes_change(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    key = verification_key(path)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _unread)
    runs = [service.audit_decodes(mode="all", paths=[path])["run"] for _ in range(5)]
    store = _store(service)
    # Review T1008m: runs no operation run names may still go on: all are kept (up to 16).
    assert all(store.saved_by(run) == {key} for run in runs)
    with path.open("ab") as stream:
        stream.write(b"synthetic new bytes")
    service.scan(selected_files=[path])
    assert service.check_decodes([path], reverify=True)["stored"] == 1
    assert all(store.saved_by(run) == frozenset() for run in runs)


def test_a_file_counted_because_a_more_cautious_result_came_first_is_credited(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the run reads the first file, another read saves damage of the same bytes: the run
    keeps that result and counts the file. Continue of "Every file again" takes only the other
    file."""

    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    pause = False

    def overlapped(name: str, **_options: Any) -> Any:
        nonlocal pause
        pause = True
        _store(service).put_many([_earlier(first, decode_errors=9)])
        return _unread(name)  # no whole walk to join: the run saves nothing of it

    monkeypatch.setattr(decode_verify_runs, "verify_detached", overlapped)
    part = service.audit_decodes(
        mode="all", paths=[first, second], limit=2, is_cancelled=lambda: pause
    )
    assert part["unsaved"] == {"kept_more_cautious": 1} and part["processed"] == 1, part
    assert _row(service, first).status == "damaged"
    assert verification_key(first) in _store(service).saved_by(part["run"])
    reads: list[str] = []

    def finish(name: str, **_options: Any) -> Any:
        reads.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", finish)
    service.audit_decodes(mode="all", paths=[first, second], limit=2, continuation=_resume(part))
    assert reads == [str(second)]


def test_a_credit_alone_changes_neither_an_observation_nor_a_judgement_made_again(
    library: Any,
) -> None:
    """A credit is no new result: a read that began before it still replaces the result it saw,
    and a judgement made again across it is saved."""

    service, _music, files, _decoder = library
    path = files[0]
    key = verification_key(path)
    store = _store(service)
    store.put_many([_earlier(path, decode_errors=9)])
    seen = store.observe([key])[key]
    store.tag = "synthetic-run"
    store.credit([key])
    store.tag = None
    assert store.saved_by("synthetic-run") == {key}
    assert store.put_many([replace(_earlier(path), observed=seen)]) == 1
    assert _row(service, path).status == "verified"
    assert store.saved_by("synthetic-run") == {key}


# -- Continue of "Every file again" spends the limit by what the run counted (Medium) ---------


def test_every_file_again_continue_takes_a_file_whose_result_is_dated_ahead(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    ahead = datetime.now(UTC) + timedelta(hours=1)

    class Clock:
        @staticmethod
        def now(_zone: Any) -> datetime:
            return ahead

    monkeypatch.setattr(decode_verify_repository, "datetime", Clock)
    _store(service).put_many([_earlier(second)])
    monkeypatch.undo()
    pause = False

    def decode_then_pause(name: str, **_options: Any) -> Any:
        nonlocal pause
        pause = True
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_then_pause)
    part = service.audit_decodes(
        mode="all", paths=[first, second], limit=2, is_cancelled=lambda: pause
    )
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    continued = service.audit_decodes(
        mode="all", paths=[first, second], limit=2, continuation=_resume(part)
    )
    assert continued["stored"] == 1, continued
    assert _store(service).saved_by(part["run"]) == {verification_key(p) for p in (first, second)}


def test_a_position_without_a_run_key_keeps_the_date_rule(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A paused run of an earlier release names no run key: Continue leaves out the results
    saved since its start, as it did."""

    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    started = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    _store(service).put_many([_earlier(first)])
    reads: list[str] = []

    def finish(name: str, **_options: Any) -> Any:
        reads.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", finish)
    legacy = decode_verify_runs.DecodeAuditContinuation(started, 1, verification_key(first))
    service.audit_decodes(mode="all", paths=[first, second], limit=2, continuation=legacy)
    assert reads == [str(second)]


def test_a_legacy_run_continued_and_paused_again_never_redoes_its_earlier_files(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An interrupted run of an earlier release (no saved position) is continued by the date
    rule once; what that rule left out is counted for the run that goes on, so a Pause and a
    Continue after it decode only the files left."""

    from uuid import uuid4

    from beatneat.db.operation_run_repository import OperationRunRepository

    service, _music, files, decoder = library
    ordered = sorted(files, key=verification_key)
    begun = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    run_id = uuid4().hex
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=run_id,
            operation=AUDIT,
            lane=None,
            status="running",
            transport="http",
            arguments={"mode": "all", "paths": [str(path) for path in ordered], "limit": 3},
            items=[],
            owner="synthetic-ended",
            owner_process_id=99999,
            now=begun,
            progress={"done": 1, "total": 3},
        )
    _store(service).put_many([_earlier(ordered[0])])
    service.operation_runs.background = True
    successor_id = ""

    def pausing(path: str, **options: Any) -> Any:
        raw = decoder(path, **options)
        if len(decoder.calls) == 1:
            service.pause_operation_run(successor_id)
        return raw

    monkeypatch.setattr(decode_verify_runs, "verify_detached", pausing)
    assert run_id in service.operation_runs.recover_interrupted()
    successor_id = service.resume_operation_run(run_id)["run_id"]
    paused = _settle(service, successor_id)
    assert paused["status"] == "paused", paused
    service.resume_operation_run(successor_id)
    finished = _settle(service, successor_id)
    assert finished["status"] == "completed", finished
    assert decoder.calls == [str(ordered[1]), str(ordered[2])], decoder.calls


# -- a run with files to read again ends paused, for Continue (Medium) -------------------------


@pytest.mark.parametrize("mode", ["missing", "stream_only"])
def test_a_run_with_files_to_read_again_ends_paused_for_continue(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    if mode == "stream_only":
        _store(service).put_many([_earlier(path)])
    monkeypatch.setattr(
        decode_verify_runs, "verify_detached", lambda name, **_: (name, None, None, "unavailable")
    )
    monkeypatch.setattr(
        decode_verify_runs, "check_stream_detached", lambda name, *_: (name, None, 0, "unreadable")
    )
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: True)
    part = service.audit_decodes(mode=mode, paths=[path], workers=1 if mode != "missing" else None)
    assert part["paused"] is True and part["stop_reason"] == "read_again", part
    assert part["read_again"] == 1 and part["processed"] == 0
    assert "Continue tries it again" in result_text(part), result_text(part)
    # The last try counts it: the run is complete, and the next run takes the file.
    for _ in range(decode_verify_runs.MAX_READ_TRIES - 1):
        part = service.audit_decodes(
            mode=mode,
            paths=[path],
            workers=1 if mode != "missing" else None,
            continuation=_resume(part),
        )
    assert part["paused"] is False and part["status"] == "completed", part
    assert verification_key(path) in part["skipped"]


@pytest.mark.parametrize("mode", ["missing", "stream_only"])
def test_the_shared_runner_offers_continue_for_files_to_read_again(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    if mode == "stream_only":
        _store(service).put_many([_earlier(path)])
    reads = 0

    def decode(name: str, **_options: Any) -> Any:
        nonlocal reads
        reads += 1
        return (name, None, None, "unavailable") if reads == 1 else _decoded(name, 0)

    def walk(name: str, size: int, mtime: int) -> Any:
        nonlocal reads
        reads += 1
        return (name, None, 0, "unreadable") if reads == 1 else _walk_whole(name, size, mtime)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: True)
    service.operation_runs.background = True
    run = service.submit_operation_run(AUDIT, {"mode": mode, "paths": [str(path)], "limit": 1})
    paused = _settle(service, run["run_id"])
    assert paused["status"] == "paused" and paused["controls"]["continue"], paused
    assert paused["stop_reason"] == "read_again"
    service.resume_operation_run(run["run_id"])
    finished = _settle(service, run["run_id"])
    assert (reads, finished["status"], finished["result"]["stored"]) == (2, "completed", 1)


# -- the glitch check alone leaves a changed header to the full check (Medium) -----------------


@pytest.mark.parametrize("when", ["before_walk", "during_walk"])
def test_the_glitch_check_alone_leaves_a_changed_header_to_the_full_check(
    library: Any, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _store(service).put_many([_earlier(path, header_seconds=220)])
    assert _row(service, path).status == "damaged" and _held(service, path)
    if when == "before_walk":
        _header_finding(service, path, wrong=True)

    def walk(name: str, size: int, mtime: int) -> Any:
        if when == "during_walk":
            _header_finding(service, path, wrong=True)
        return _walk_whole(name, size, mtime)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    walked = service.audit_decodes(mode="stream_only", paths=[path], workers=1)
    assert walked["stored"] == 0 and walked["waiting_for_full_check"] == 1, walked
    assert _row(service, path).measurement.stream_state is None
    # The full check takes it (its header finding changed since its decode) and judges it with
    # the Library's.
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _short)
    decoded = service.audit_decodes(paths=[path])
    row = _row(service, path)
    assert decoded["stored"] == 1 and row.header_wrong and row.status == "attention", decoded
    assert not _held(service, path)


# -- a named file that joins the Library while it is read (Medium) -----------------------------


def test_a_named_file_that_joins_the_library_during_its_read_is_judged_with_that_row(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, _files, _decoder = library
    path = _track(music / "Joined" / "01 Synthetic.mp3", title="Synthetic", number=1)

    def joins_during_read(name: str, **_options: Any) -> Any:
        service.scan(selected_files=[path])
        _header_finding(service, path, wrong=True)
        return _short(name)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", joins_during_read)
    first = service.check_decodes([path], reverify=True)
    assert first["stored"] == 0 and _row(service, path) is None and not _held(service, path)
    assert "scanned the file again" in json.dumps(first["results"][0]), first["results"][0]
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _short)
    second = service.check_decodes([path], reverify=True)
    assert second["stored"] == 1 and _row(service, path).status == "attention"


def test_a_named_file_outside_the_library_still_saves(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, _files, _decoder = library
    path = _track(music / "Outside" / "01 Synthetic.mp3", title="Synthetic", number=1)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _short)
    assert service.check_decodes([path], reverify=True)["stored"] == 1


# -- the deep check-up counts only what it saved (Medium) --------------------------------------


@pytest.mark.parametrize("outcome", ["decode_not_completed", "left_library"])
def test_the_deep_check_up_is_not_done_when_nothing_of_its_scope_was_saved(
    library: Any, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    service, _music, files, _decoder = library
    path, *others = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(other, codec="flac") for other in others])

    def fail(name: str, **_options: Any) -> Any:
        if outcome == "decode_not_completed":
            return name, None, None, "the synthetic decoder stopped midway"
        with service.session_factory.begin() as session:
            session.execute(
                text("DELETE FROM inventory_records WHERE normalized_path = :key"),
                {"key": verification_key(path)},
            )
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", fail)
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    item = result["items"][0]
    assert result["checkpoint"]["done"]["decode_verify"] == 0, result
    assert item["status"] == "unavailable" and item["saved"] == 0, item
    # Review T1008s (the coordinator's ruling): a file that left the Library while it was read
    # moved the Library's generation: the check-up pauses for Continue, which counts again.
    expected = "not_completed" if outcome == "decode_not_completed" else "library_changed"
    assert item["reason"] == expected, item
    assert bool(result.get("paused")) == (outcome == "left_library"), result
    assert "current result" not in item["summary"], item


# -- a file given twice in one save (Low) -------------------------------------------------------


def test_a_repeated_entry_keeps_the_whole_walk_an_earlier_entry_joined(library: Any) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    key = verification_key(path)
    store = _store(service)
    seen = store.observe([key])[key]
    damaged = _earlier(path, decode_errors=9)
    assert store.put_many([damaged]) == 1
    walked = _earlier(
        path, crc_studied=True, stream_state="checked", stream_frames=4600, stream_breaks=40
    )
    store.put_many([replace(walked, observed=seen), replace(damaged, observed=seen)])
    saved = _row(service, path)
    assert saved.status == "damaged"
    assert (saved.measurement.stream_state, saved.measurement.stream_breaks) == ("checked", 40)
