"""0.8.64 (review T1008k): what a decode run saves, and how it goes on.

* The header finding a verdict uses comes from the Library row the run saw just before it read
  the file, the same row its save is compared with.
* A named Verify takes each file once, however its path is spelled; repeated files in one save
  are settled against each other.
* When one read of the same bytes studied the checksums and the other could not walk the
  stream, the study is joined before the verdicts are compared.
* A file chosen from the Library is saved only while it is still in the Library.
* Continue takes again a file whose reason to stay unsaved has cleared (a scan, a file back,
  a share back); a file that keeps failing to be read is tried a few times only.
* A run's saved files carry its key, and its position is saved with each batch, so Continue
  (after Pause or an interruption) spends its limit only on files it has not saved.
* The deep check-up is not complete while files of its scope are left unsaved, and says why.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0800_settings_interfaces import _mcp
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import (
    _decoded,
    _earlier,
    _row,
    _store,
    _walk_whole,
)

from beatneat.application import parallel_work
from beatneat.application.decode_damage import held_keys
from beatneat.automation import decode_verify_runs
from beatneat.automation.api import create_api_app
from beatneat.automation.checkup_operations import run_deep_checkup
from beatneat.automation.decode_verify_runs import DecodeAuditContinuation
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.db.decode_verify_repository import verification_key
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.domain.decode_verify import DecodeMeasurement, verdict

__all__ = ["library"]


def _changed(path: Path) -> None:
    with path.open("ab") as stream:
        stream.write(b"synthetic replacement")


def _short(name: str, **_options: Any) -> tuple[Any, ...]:
    """A whole decode 100 s shorter than its header says (damage, unless the header is wrong)."""

    path, document, identity, reason = _decoded(name, 0)
    document["header_seconds"] = 220
    return path, document, identity, reason


def _header_finding(service: Any, path: Path, *, wrong: bool) -> None:
    """What the integrity audit records of the header (the file's bytes stay)."""

    findings = [{"code": "duration_header_wrong"}] if wrong else []
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE inventory_records SET audio_integrity_findings = :findings "
                "WHERE normalized_path = :key"
            ),
            {"key": verification_key(path), "findings": json.dumps(findings)},
        )


def _resume(paused: dict[str, Any], started: str | None = None) -> DecodeAuditContinuation:
    """Continue as the window hands it over (what the paused result says: review T1008m, the
    files done over all its parts, as the window adds them up)."""

    position = paused.get("checkpoint")
    done = position["processed"] if isinstance(position, dict) else paused["processed"]
    return DecodeAuditContinuation(
        started or (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        done,
        paused["attempted_through"],
        skipped=tuple(paused["skipped"]),
        unread=tuple(sorted(dict(paused.get("unread") or {}).items())),
        run=paused.get("run"),
    )


def _more_tracks(service: Any, music: Path, last: int) -> list[Path]:
    extra = [
        _track(music / f"{n:02d}.mp3", title=f"Track {n}", number=n) for n in range(4, last + 1)
    ]
    service.scan(selected_files=extra)
    return extra


# -- the header finding comes from the row the run saw (High) -------------------------------------


@pytest.mark.parametrize("change", ["new_scan", "known_bad_header"])
def test_the_verdict_uses_the_header_finding_of_the_row_seen_before_the_read(
    library: Any, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """While the audit reads the first file, the second is scanned again (or its header is found
    wrong) and a named Verify saves its result. The audit reads the second afterwards: its
    verdict uses the header finding of that moment, so it neither clears the current damage nor
    puts a file with a known wrong header on hold."""

    service, _music, files, _decoder = library
    first, path = sorted(files, key=verification_key)[:2]
    wrong_before = change == "new_scan"
    _header_finding(service, path, wrong=wrong_before)
    expected = "damaged" if wrong_before else "attention"

    def first_then_change(name: str, **_options: Any) -> Any:
        if Path(name) == first:
            if wrong_before:
                _changed(path)
                service.scan(selected_files=[path])
            _header_finding(service, path, wrong=not wrong_before)
            with monkeypatch.context() as nested:
                nested.setattr(decode_verify_runs, "verify_detached", _short)
                fresh = service.check_decodes([path], reverify=True)
            assert fresh["results"][0]["status"] == expected
        return _short(name)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", first_then_change)
    audit = service.audit_decodes(paths=[first, path], mode="all")
    held = verification_key(path) in held_keys(service.session_factory, service._settings())
    assert (_row(service, path).status, held) == (expected, wrong_before), audit


class _Queued:
    """A pool that works each chunk only when its result is asked for (after the parent took
    the paths, as the shared pool's queue does)."""

    def __init__(self, before_open: Any) -> None:
        self.before_open = before_open

    def submit(self, work: Any, function: Any, chunk: list[str]) -> Any:
        def result() -> Any:
            for path in chunk:
                self.before_open(path)
            return work(function, chunk)

        return SimpleNamespace(result=result, cancel=lambda: None)


def test_a_file_scanned_again_after_the_pool_took_it_is_not_saved(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    service.update_settings({"decode_verify_workers": 2})
    target = sorted(files, key=verification_key)[1]

    def before_open(name: str) -> None:
        if verification_key(name) == verification_key(target):
            _changed(target)
            service.scan(selected_files=[target])

    monkeypatch.setattr(parallel_work.SHARED_POOL, "acquire", lambda _n: _Queued(before_open))
    monkeypatch.setattr(parallel_work.SHARED_POOL, "release", lambda *_a, **_k: None)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    result = service.audit_decodes(paths=files)
    assert result["worker_processes"] == 2 and _row(service, target) is None
    assert result["unsaved"] == {"rescanned": 1}


# -- each file once, and a file chosen from the Library stays one (High, Medium) -----------------


def test_a_named_verify_takes_a_file_once_however_its_path_is_spelled(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    alias = path.parent / ".." / path.parent.name / path.name
    assert verification_key(alias) == verification_key(path) and str(alias) != str(path)
    reads: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        reads.append(name)
        return _decoded(name, 9 if name == str(path) else 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    result = service.check_decodes([path, alias], reverify=True)
    assert reads == [str(path)] and result["count"] == 1
    assert _row(service, path).status == "damaged"
    assert verification_key(path) in held_keys(service.session_factory, service._settings())


def test_one_save_settles_a_repeated_file_against_its_earlier_entry(library: Any) -> None:
    service, _music, files, _decoder = library
    path, key = files[0], verification_key(files[0])
    store = _store(service)
    seen = store.observe([key])[key]
    damaged = replace(_earlier(path, decode_errors=9), observed=seen)
    healthy = replace(_earlier(path), observed=seen)
    assert store.put_many([damaged, healthy]) == 1
    assert store.refused == {key: "kept_more_cautious"}
    assert _row(service, path).status == "damaged"


def test_an_audit_saves_nothing_for_a_file_that_left_the_library_before_its_read(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, target = sorted(files, key=verification_key)[:2]

    def decode(name: str, **_options: Any) -> Any:
        if Path(name) == first:
            with service.session_factory.begin() as session:
                session.execute(
                    text("DELETE FROM inventory_records WHERE normalized_path = :key"),
                    {"key": verification_key(target)},
                )
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    result = service.audit_decodes(paths=[first, target])
    assert result["stored"] == 1 and _row(service, target) is None, result
    assert result["unsaved"] == {"left_library": 1}


# -- a checksum study is joined before the verdicts are compared (Medium) ------------------------


def _crc(name: str, *, studied: bool) -> tuple[Any, ...]:
    """40 checksum mismatches; the walk either studied them (all placeholders) or could not
    read the stream."""

    name, document, identity, reason = _decoded(name, 40)
    document["error_kinds"] = {"crc_mismatch": 40}
    document["stream_state"] = "checked" if studied else "unread"
    if studied:
        document.update(crc_frames=4600, crc_placeholders=4600, stream_unwalked_headers=0)
    return name, document, identity, reason


@pytest.mark.parametrize("study_first", [True, False], ids=["study-first", "unread-first"])
def test_a_read_that_could_not_walk_the_stream_never_erases_a_checksum_study(
    library: Any, monkeypatch: pytest.MonkeyPatch, study_first: bool
) -> None:
    service, _music, files, _decoder = library
    path = files[0]

    def decode(name: str, **_options: Any) -> Any:
        with monkeypatch.context() as nested:
            nested.setattr(
                decode_verify_runs,
                "verify_detached",
                lambda name, **_: _crc(name, studied=study_first),
            )
            other = service.check_decodes([path], reverify=True)
        assert other["results"][0]["status"] == ("verified" if study_first else "damaged")
        return _crc(name, studied=not study_first)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    result = service.check_decodes([path], reverify=True)
    row = _row(service, path)
    assert (row.status, row.measurement.empty_checksums) == ("verified", True), result
    assert verification_key(path) not in held_keys(service.session_factory, service._settings())


def test_damage_found_apart_from_the_checksums_still_wins(library: Any) -> None:
    """The study is joined to the result saved meanwhile, whose damage is not the checksums':
    it stays damaged (and keeps the study), and the healthy read is left out."""

    service, _music, files, _decoder = library
    path, key = files[0], verification_key(files[0])
    store = _store(service)
    seen = store.observe([key])[key]
    meanwhile = _earlier(
        path, decode_errors=9, error_kinds={"invalid_frame": 9}, stream_state="unread"
    )
    assert meanwhile.judgement.verdict == "damaged"
    assert store.put_many([meanwhile]) == 1
    studied = DecodeMeasurement.from_document(_crc(str(path), studied=True)[1])
    healthy = replace(
        _earlier(path), measurement=studied, judgement=verdict(studied), observed=seen
    )
    assert healthy.judgement.verdict == "verified"
    assert store.put_many([healthy]) == 0 and store.refused == {key: "kept_more_cautious"}
    row = _row(service, path)
    assert row.status == "damaged" and row.measurement.empty_checksums


def test_verify_answers_with_the_measurement_it_saved(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008k (Low): an overlapping read gave the whole walk; the answer shows it."""

    service, _music, files, _decoder = library
    path = files[0]
    entered = False

    def decode(name: str, **_options: Any) -> Any:
        nonlocal entered
        if entered:
            name, document, identity, reason = _decoded(name, 0)
            document.update(stream_breaks=40, stream_break_seconds=(1.0, 2.0, 3.0))
            return name, document, identity, reason
        entered = True
        other = service.check_decodes([path], reverify=True)
        assert other["stored"] == 1 and other["results"][0]["status"] == "attention"
        name, document, identity, reason = _decoded(name, 1)
        document["stream_state"] = None
        return name, document, identity, reason

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    result = service.check_decodes([path], reverify=True)
    assert result["stored"] == 1 and _row(service, path).measurement.stream_state == "checked"
    assert result["results"][0]["measurement"] == _row(service, path).measurement.document()


# -- Continue takes again what can now be saved (Medium) -----------------------------------------


@pytest.mark.parametrize("cause", ["needs_scan", "rescanned", "unavailable"])
def test_continue_checks_an_unsaved_file_once_its_cause_cleared(
    library: Any, monkeypatch: pytest.MonkeyPatch, cause: str
) -> None:
    service, _music, files, _decoder = library
    path = sorted(files, key=verification_key)[0]
    stop = False
    started = datetime.now(UTC).isoformat()
    if cause == "needs_scan":
        _changed(path)

    def decode(name: str, **_options: Any) -> Any:
        nonlocal stop
        stop = True
        if cause == "unavailable":
            return name, None, None, "unavailable"
        measured = _decoded(name, 0)
        if cause == "rescanned":
            _changed(path)
            service.scan(selected_files=[path])
        return measured

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    paused = service.audit_decodes(paths=[path], limit=1, is_cancelled=lambda: stop)
    assert (paused["cancelled"], paused["stored"], paused["processed"]) == (True, 0, 0), paused
    assert paused["skipped"] == []
    if cause == "needs_scan":
        service.scan(selected_files=[path])
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    resumed = service.audit_decodes(paths=[path], limit=1, continuation=_resume(paused, started))
    assert resumed["stored"] == 1, (paused, resumed)


def test_continue_reads_again_the_files_a_share_could_not_give(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, files, _decoder = library
    every = [*files, *_more_tracks(service, music, 9)]
    _store(service).put_many([_earlier(path) for path in every])
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: True)
    monkeypatch.setattr(
        decode_verify_runs, "check_stream_detached", lambda name, *_: (name, None, 0, "unreadable")
    )
    paused = service.audit_decodes(mode="stream_only", workers=1, limit=9)
    assert paused["paused"] and paused["stop_reason"] == "share_unavailable"
    assert paused["processed"] == 0 and paused["skipped"] == []
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walk_whole)
    resumed = service.audit_decodes(
        mode="stream_only", workers=1, limit=9, continuation=_resume(paused)
    )
    assert resumed["stored"] == 9, (paused, resumed)


def test_a_file_that_keeps_failing_to_be_read_is_tried_a_few_times_only(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    broken = sorted(files, key=verification_key)[0]
    _store(service).put_many([_earlier(path) for path in files])
    reads: list[str] = []

    def walk(name: str, size: int, modified_time_ns: int) -> Any:
        reads.append(name)
        if Path(name) == broken:
            return name, None, 0, "unreadable"
        return _walk_whole(name, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    part = service.audit_decodes(mode="stream_only", workers=1)
    assert (part["stored"], part["processed"], part["unread"]) == (
        2,
        2,
        {verification_key(broken): 1},
    )
    tries = 1
    while True:
        reads.clear()
        part = service.audit_decodes(mode="stream_only", workers=1, continuation=_resume(part))
        if not reads:
            break
        tries += 1
        assert tries <= decode_verify_runs.MAX_READ_TRIES
    assert tries == decode_verify_runs.MAX_READ_TRIES
    assert verification_key(broken) in part["skipped"]


@pytest.mark.parametrize("cause", ["unavailable", "needs_scan"])
def test_continue_tries_a_decode_left_unsaved_a_few_times_only(
    library: Any, monkeypatch: pytest.MonkeyPatch, cause: str
) -> None:
    """A file left unsaved for a cause that does not clear (not there, or changed with no scan
    since) is decoded again by Continue a few times at most; then it counts as done, so a limited
    run is never held on it."""
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    stuck = ordered[0]
    if cause == "needs_scan":
        _changed(stuck)
    reads: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        reads.append(name)
        if cause == "unavailable" and Path(name) == stuck:
            return name, None, None, "unavailable"
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    part = service.audit_decodes(paths=ordered[:2], limit=2)
    assert (part["stored"], part["processed"]) == (1, 1), part
    assert part["unread"] == {verification_key(stuck): 1} and part["skipped"] == []
    tries = 1
    while True:
        reads.clear()
        part = service.audit_decodes(paths=ordered[:2], limit=2, continuation=_resume(part))
        if not reads:
            break
        assert reads == [str(stuck)], reads
        tries += 1
        assert tries <= decode_verify_runs.MAX_READ_TRIES
    assert tries == decode_verify_runs.MAX_READ_TRIES
    assert verification_key(stuck) in part["skipped"]


# -- the limit is spent once per file, after Pause or an interruption (Medium) -------------------


def test_continue_spends_no_turn_on_a_file_it_saved_that_is_still_due(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full decode whose stream could not be read is saved, and stays due for the glitch
    check; Continue with the run's limit takes the file it has not reached instead."""

    service, _music, files, _decoder = library
    path, other = sorted(files, key=verification_key)[:2]
    _store(service).put_many(
        [_earlier(path, decode_warnings=2000, warning_kinds={"overread": 2000})]
    )
    stop = False

    def unread_stream(name: str, **_options: Any) -> Any:
        nonlocal stop
        stop = True
        name, document, identity, reason = _decoded(name, 0)
        document.update(
            stream_state="unread", decode_warnings=2000, warning_kinds={"overread": 2000}
        )
        return name, document, identity, reason

    started = datetime.now(UTC).isoformat()
    monkeypatch.setattr(decode_verify_runs, "verify_detached", unread_stream)
    paused = service.audit_decodes(paths=[path, other], limit=2, is_cancelled=lambda: stop)
    assert paused["stored"] == 1 and paused["cancelled"]
    assert verification_key(path) in _store(service).recheck_reasons()
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    resumed = service.audit_decodes(
        paths=[path, other], limit=2, continuation=_resume(paused, started)
    )
    assert resumed["stored"] == 1 and _row(service, other) is not None, resumed


def test_continue_spends_no_turn_on_a_saved_file_when_the_clock_went_back(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import decode_verify_repository

    service, _music, files, _decoder = library
    path, other = sorted(files, key=verification_key)[:2]
    started = datetime.now(UTC)
    stop = False

    class WallClock:
        @staticmethod
        def now(_zone: Any) -> datetime:
            return started - timedelta(minutes=5)

    def decode_then_pause(name: str, **_options: Any) -> Any:
        nonlocal stop
        stop = True
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_repository, "datetime", WallClock)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_then_pause)
    paused = service.audit_decodes(
        mode="all", paths=[path, other], limit=2, is_cancelled=lambda: stop
    )
    assert paused["stored"] == 1 and _row(service, other) is None
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    resumed = service.audit_decodes(
        mode="all", paths=[path, other], limit=2, continuation=_resume(paused, started.isoformat())
    )
    assert resumed["stored"] == 1 and _row(service, other) is not None, resumed


def test_a_tracked_run_saves_its_position_with_each_batch(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run's key goes with each saved result and its position into the run's row, in the
    same transaction; documents never show the position."""

    service, music, files, decoder = library
    ordered = sorted([*files, *_more_tracks(service, music, 9)], key=verification_key)
    service.operation_runs.background = True
    entered, release = threading.Event(), threading.Event()

    def hold_the_ninth(path: str, **options: Any) -> Any:
        raw = decoder(path, **options)
        if len(decoder.calls) == 9:
            entered.set()
            assert release.wait(15)
        return raw

    monkeypatch.setattr(decode_verify_runs, "verify_detached", hold_the_ninth)
    run = service.submit_operation_run(
        "library.decode_verify.audit", {"paths": [str(path) for path in ordered], "limit": 9}
    )
    try:
        assert entered.wait(10)
        with service.session_factory() as session:
            row = OperationRunRepository(session.connection()).get(run["run_id"])
        assert row is not None and isinstance(row.result, dict)
        position = row.result["checkpoint"]
        assert (position["processed"], position["run"]) == (8, run["run_id"])
        saved = _store(service).saved_by(run["run_id"])
        assert saved == {verification_key(path) for path in ordered[:8]}
    finally:
        release.set()
    finished = service.get_operation_run(run["run_id"], wait_seconds=15)
    assert finished["status"] == "completed" and finished["result"]["stored"] == 9
    assert "checkpoint" not in finished["result"]


def test_a_run_paused_twice_keeps_its_latest_position(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Paused, continued and paused again: the second pause keeps the position its own saves
    reached (not the one it was handed). Review T1008n (the per-part limit ruling): the last
    Continue checks up to the limit again, so it reaches the rest of the 20 files."""

    service, music, files, decoder = library
    ordered = sorted([*files, *_more_tracks(service, music, 20)], key=verification_key)
    service.operation_runs.background = True
    pause_at = {9, 13}
    run_id = ""

    def pausing(path: str, **options: Any) -> Any:
        raw = decoder(path, **options)
        if len(decoder.calls) in pause_at:
            service.pause_operation_run(run_id)
        return raw

    monkeypatch.setattr(decode_verify_runs, "verify_detached", pausing)
    run = service.submit_operation_run(
        "library.decode_verify.audit", {"paths": [str(path) for path in ordered], "limit": 18}
    )
    run_id = run["run_id"]

    def position() -> dict[str, Any]:
        with service.session_factory() as session:
            row = OperationRunRepository(session.connection()).get(run_id)
        assert row is not None and isinstance(row.result, dict), row
        return dict(row.result["checkpoint"])

    for _part in range(2):
        paused = service.get_operation_run(run_id, wait_seconds=15)
        assert paused["status"] == "paused", paused
        saved = _store(service).saved_by(run_id)
        assert position()["processed"] == len(saved) > 0, (position(), len(saved))
        service.resume_operation_run(run_id)
    finished = service.get_operation_run(run_id, wait_seconds=15)
    assert finished["status"] == "completed", finished
    assert len(_store(service).saved_by(run_id)) == len(ordered) == 20


@pytest.mark.parametrize(("mode", "scope"), [("missing", 9), ("missing", 10), ("all", 9)])
def test_an_interrupted_limited_run_decodes_only_the_files_it_had_left(
    library: Any, mode: str, scope: int
) -> None:
    """Codex's crash state: a run with limit 9 saved 8 files and its process ended before its
    segment's result; Continue decodes the files it had left and none it saved (review T1008n,
    the per-part limit ruling: up to 9 more)."""

    service, music, files, decoder = library
    ordered = sorted([*files, *_more_tracks(service, music, scope)], key=verification_key)
    started = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    run_id = uuid4().hex
    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=run_id,
            operation="library.decode_verify.audit",
            lane=None,
            status="running",
            transport="http",
            arguments={"mode": mode, "paths": [str(path) for path in ordered], "limit": 9},
            items=[],
            owner="ended",
            owner_process_id=99999,
            now=started,
            progress={"done": 8, "total": 9},
        )
    saved = service.audit_decodes(mode=mode, paths=ordered, limit=8)
    assert saved["stored"] == saved["processed"] == 8
    decoder.calls.clear()
    assert service.operation_runs.recover_interrupted() == [run_id]
    successor = service.resume_operation_run(run_id)
    finished = service.get_operation_run(successor["run_id"], wait_seconds=15)
    assert finished["status"] == "completed", finished
    assert decoder.calls == [str(path) for path in ordered[8:]], (decoder.calls, finished)
    assert all(_row(service, path) is not None for path in ordered)


# -- the scan a Verify names can be run as given (Low) -------------------------------------------


@pytest.mark.allow_loopback
def test_the_scan_a_verify_names_runs_as_given_over_http(library: Any) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _changed(path)
    token = "synthetic-test-token"
    with TestClient(create_api_app(service, api_token=token)) as client:
        headers = {"Authorization": f"Bearer {token}"}
        checked = client.post(
            "/v1/library/decode-verify/check",
            headers=headers,
            json={"paths": [str(path)], "reverify": True},
        )
        assert checked.status_code == 200, checked.text
        step = checked.json()["results"][0]["next_step"]
        assert step["operation"] == "library.scan"
        scan = client.post("/v1/library/scan", headers=headers, json=step["arguments"])
        assert scan.status_code == 200, scan.text
    assert service.check_decodes([path], reverify=True)["stored"] == 1


@pytest.mark.allow_loopback
def test_the_scan_a_verify_names_runs_as_given_over_mcp(library: Any) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _changed(path)
    server = create_mcp_server(service)
    checked = _mcp(server, "library_decode_verify_check", {"paths": [str(path)], "reverify": True})
    assert not checked.is_error, checked
    step = checked.structured_content["results"][0]["next_step"]
    assert step["operation"] == "library.scan"
    scan = _mcp(server, "library_scan", step["arguments"])
    assert not scan.is_error, scan
    assert service.check_decodes([path], reverify=True)["stored"] == 1


# -- the deep check-up counts only what it saved (Medium) ----------------------------------------


@pytest.mark.parametrize("kind", ["needs_scan", "unavailable", "walk_changed"])
def test_the_deep_check_up_is_not_done_while_its_files_are_left_unsaved(
    library: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _store(service).put_many([_earlier(other, codec="flac") for other in files[1:]])
    if kind == "walk_changed":
        _store(service).put_many([_earlier(path)])
        _changed(path)
    elif kind == "needs_scan":
        _changed(path)
    else:
        monkeypatch.setattr(
            decode_verify_runs,
            "verify_detached",
            lambda name, **_: (name, None, None, "unavailable"),
        )
    progress: list[tuple[int, int]] = []
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=["decode_verify"],
        progress=lambda done, total, _line: progress.append((done, total)),
    )
    assert result["checkpoint"]["scope"]["decode_verify"] == 1
    assert (result["checkpoint"]["done"]["decode_verify"], progress[-1]) == (0, (0, 1)), result
    item = result["items"][0]
    assert item["status"] == "unavailable" and item["saved"] == 0, item
    if kind == "unavailable":
        assert item["reason"] == "not_read", item
    else:  # a decode or a walk of a file changed since its scan
        assert item["reason"] == "needs_scan" and "scan the Library" in item["summary"], item
