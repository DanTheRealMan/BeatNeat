"""0.8.37 part RP: ``library.decode_verify.check``, ``.audit`` and ``.findings``.

A full decode is costly (a read of the whole file over the share and an ffmpeg decode), so the
audit verifies each file once, keeps the result by path, size and modification time, and selects
only the files without a current result ("missing"), also those verified before a date
("not_verified_since") or every file ("all"). It runs in chunks admitted to the research lane,
stops between files and Continue selects again. A fake decoder and a temporary library only.
"""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track

from beatneat.automation import decode_verify_runs
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.decode_verify_repository import DecodeVerifyStore, verification_key
from beatneat.domain.decode_verify import DecodeMeasurement


class _Decoder:
    """A fake verify_detached: clean audio, except 'bad' (decoder errors) and 'junk' (no audio)
    in the file name."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.lock = threading.Lock()

    def __call__(
        self, path: str, ffmpeg: str | None, timeout_seconds: float | None = None
    ) -> tuple[str, dict[str, Any] | None, tuple[int, int] | None, str | None]:
        with self.lock:
            self.calls.append(path)
        name = Path(path).name.casefold()
        if "junk" in name:
            measurement = DecodeMeasurement(status="undecodable", error="no audio decoded")
        elif "bad" in name:
            measurement = DecodeMeasurement(
                status="decoded", header_seconds=120.0, decoded_seconds=120.0, decode_errors=40
            )
        else:
            measurement = DecodeMeasurement(
                status="decoded", header_seconds=120.0, decoded_seconds=120.0
            )
        info = os.stat(path)
        return path, measurement.document(), (int(info.st_size), int(info.st_mtime_ns)), None


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = [
        _track(music / "Sorted" / "Rush" / "01 Xanadu.mp3", title="Xanadu", number=1),
        _track(music / "Sorted" / "Rush" / "02 Bad Song.mp3", title="Bad Song", number=2),
        _track(music / "Other" / "03 Cygnus.mp3", title="Cygnus", number=3, frames=500),
    ]
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings({"decode_verify_workers": 1})
    decoder = _Decoder()
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decoder)
    monkeypatch.setattr(decode_verify_runs, "resolve_ffmpeg", lambda _name: "ffmpeg")
    try:
        yield service, music, files, decoder
    finally:
        service.close()


def test_the_audit_is_a_resumable_run_and_check_a_cache_only_research_operation() -> None:
    spec = RUN_SPECS["library.decode_verify.audit"]
    assert spec.stop == "between_items" and spec.resume == "all" and spec.hooks == "decode_verify"
    from beatneat.automation.lanes import CACHE_ONLY_OPERATIONS, RESEARCH_OPERATIONS

    assert "library.decode_verify.check" in RESEARCH_OPERATIONS
    assert "library.decode_verify.check" in CACHE_ONLY_OPERATIONS


def test_a_run_verifies_once_and_a_changed_file_again(library: Any) -> None:
    service, music, files, decoder = library
    counted = service.invoke("library.decode_verify.audit", {"count_only": True})
    assert counted["read_only"] and counted["selected"] == 3 and counted["in_scope"] == 3
    result = service.invoke("library.decode_verify.audit", {})
    assert result["status"] == "completed" and result["processed"] == 3
    assert result["stored"] == 3 and result["by_status"] == {"damaged": 1, "verified": 2}
    assert result["damaged_paths"] == [str(files[1])]
    assert result["next_step"].startswith("library.decode_verify.findings")
    again = service.audit_decodes()
    assert again["selected"] == 0 and again["already_current"] == 3 and len(decoder.calls) == 3
    # A written file (new size and time, scanned again) is verified again.
    with files[2].open("ab") as stream:
        stream.write(b"\x00" * 10)
    os.utime(files[2], ns=(time.time_ns(), time.time_ns()))
    service.scan(selected_files=[files[2]])
    third = service.audit_decodes()
    assert third["selected"] == 1 and decoder.calls[-1] == str(files[2])
    # Only below a folder, and every file again.
    below = service.audit_decodes(mode="all", roots=[music / "Sorted"], count_only=True)
    assert below["selected"] == 2
    assert service.audit_decodes(mode="all", count_only=True)["selected"] == 3


def test_not_verified_since_takes_the_older_results(library: Any) -> None:
    service, _music, _files, _decoder = library
    service.audit_decodes()
    assert (
        service.audit_decodes(mode="not_verified_since", since="2000-01-01", count_only=True)[
            "selected"
        ]
        == 0
    )
    assert (
        service.audit_decodes(mode="not_verified_since", since="2999-01-01", count_only=True)[
            "selected"
        ]
        == 3
    )
    with pytest.raises(ValueError, match="since"):
        service.audit_decodes(mode="not_verified_since")
    with pytest.raises(ValueError, match="ISO date"):
        service.audit_decodes(mode="not_verified_since", since="last tuesday")
    with pytest.raises(ValueError, match="mode"):
        service.audit_decodes(mode="sometimes")


def test_undecodable_files_wait_for_include_failed(library: Any) -> None:
    service, music, _files, _decoder = library
    junk = _track(music / "Other" / "04 Junk.mp3", title="Junk", number=4, frames=320)
    service.scan(selected_files=[junk])
    first = service.audit_decodes()
    assert first["by_status"]["undecodable"] == 1
    assert service.audit_decodes(count_only=True)["selected"] == 0
    assert service.audit_decodes(count_only=True)["failed_before"] == 1
    assert service.audit_decodes(count_only=True, include_failed=True)["selected"] == 1


def test_a_stopped_run_continues_by_selecting_again(library: Any) -> None:
    service, _music, _files, decoder = library
    stop = threading.Event()

    def cancelled() -> bool:
        if decoder.calls:
            stop.set()
        return stop.is_set()

    progress: list[tuple[int, int]] = []
    stopped = service.audit_decodes(
        is_cancelled=cancelled, progress=lambda done, total, _text: progress.append((done, total))
    )
    assert stopped["status"] == "stopped" and stopped["cancelled"]
    assert stopped["processed"] < 3 and "Continue the Full decode check" in stopped["next_step"]
    assert progress and all(total == 3 for _done, total in progress)
    resumed = service.audit_decodes()
    assert resumed["status"] == "completed"
    assert stopped["processed"] + resumed["processed"] == 3


@pytest.mark.parametrize("mode", ["all", "not_verified_since"])
def test_paused_audit_resumes_the_original_scope_without_decoding_saved_results_again(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, music, files, decoder = library
    service.audit_decodes()
    # The earlier audit's results are an hour old. Stamped now, they shared one clock tick with
    # the run's start whenever the clock was coarse (Python 3.12 on Windows reads a 1-15.6 ms
    # system clock), and Continue then counted them as this run's own ("verified at or after the
    # run started"): it decoded nothing.
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE decode_verifications SET verified_at = :earlier"),
            {"earlier": (datetime.now(UTC) - timedelta(hours=1)).isoformat()},
        )
    decoder.calls.clear()
    entered = threading.Event()
    resume_decode = threading.Event()

    def block_first(path: str, ffmpeg: str | None) -> tuple[Any, ...]:
        result = decoder(path, ffmpeg)
        if len(decoder.calls) == 1:
            entered.set()
            if not resume_decode.wait(15):
                raise RuntimeError("The synthetic decoder did not receive its test release.")
        return result

    def settle(run_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            run = service.get_operation_run(run_id, items_limit=0, wait_seconds=0.5)
            if run["status"] not in {"queued", "running"}:
                return run
        pytest.fail("The synthetic decode run did not settle.")

    monkeypatch.setattr(decode_verify_runs, "verify_detached", block_first)
    service.operation_runs.background = True
    arguments: dict[str, Any] = {"mode": mode, "roots": [str(music)], "limit": 2}
    if mode == "not_verified_since":
        arguments["since"] = "2999-01-01"
    run = service.submit_operation_run("library.decode_verify.audit", arguments)
    try:
        assert entered.wait(10)
        service.pause_operation_run(run["run_id"])
    finally:
        resume_decode.set()
    paused = settle(run["run_id"])
    assert paused["status"] == "paused" and paused["result"]["stored"] == 1
    with pytest.raises(ValueError, match="original Full decode check scope"):
        service.resume_operation_run(run["run_id"], arguments={"limit": 4})

    service.resume_operation_run(run["run_id"])
    resumed = settle(run["run_id"])
    assert resumed["status"] == "completed" and resumed["segment"] == 2
    assert resumed["arguments"] == arguments
    # 0.8.64 (review T1008n, the per-part limit ruling): Continue checks up to 2 more files, and
    # never the one the run saved.
    assert resumed["result"]["processed"] == 2
    assert decoder.calls == [str(path) for path in sorted(files)]


def test_findings_list_the_damage_and_name_the_backup_replacement(library: Any) -> None:
    service, _music, files, _decoder = library
    service.audit_decodes()
    found = service.invoke("library.decode_verify.findings", {})
    assert found["read_only"] and found["total"] == 1
    item = found["items"][0]
    assert item["path"] == str(files[1]) and item["status"] == "damaged"
    assert "decoder errors" in item["summary"]
    assert item["next_step"]["operation"] == "audio.replace_from_backup.preview"
    summary = found["summary"]
    assert summary["in_scope"] == 3 and summary["verified_current"] == 3
    assert summary["never_verified"] == 0 and summary["damaged"] == 1
    everything = service.decode_findings(statuses=["verified", "damaged"], limit=1)
    assert everything["total"] == 3 and everything["count"] == 1
    with pytest.raises(ValueError, match="statuses"):
        service.decode_findings(statuses=["fine"])
    # A lenient sensitivity re-judges the stored measurement (40 errors in 2 minutes: 20 a
    # minute is still damage), a strict one keeps it; no decode either way.
    service.update_settings({"decode_verify_sensitivity": "lenient"})
    assert service.decode_findings()["total"] == 1


def test_named_findings_read_only_selected_current_results_and_share_one_summary(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from beatneat.db import decode_verify_repository as repository

    service, _, files, decoder = library
    service.audit_decodes()
    service.update_settings({"decode_verify_sensitivity": "lenient"})
    summary = Mock(wraps=repository.summary_in)
    monkeypatch.setattr(repository, "summary_in", summary)
    operation = "library.decode_verify.findings"
    options = {"statuses": ["verified", "damaged"], "paths": [str(files[-1])]}
    page = service.invoke(operation, options)
    assert [item["path"] for item in page["items"]] == options["paths"]
    assert page["total"] == 1 and page["summary"]["in_scope"] == 3
    following = service.invoke(
        operation, {**options, "paths": [str(files[1])], "include_summary": False}
    )
    assert following["total"] == 1 and following["items"][0]["status"] == "damaged"
    assert following["items"][0]["saved_sensitivity"] != following["sensitivity"]
    assert not following.get("summary") and summary.call_count == 1
    assert len(decoder.calls) == 3
    with pytest.raises(ValueError):
        service.invoke(operation, {"paths": []})
    files[1].write_bytes(files[0].read_bytes() + b"changed")
    service.scan(selected_files=[files[1]])
    assert not service.invoke(operation, {"paths": [str(files[1])]})["items"]


def test_named_page_looks_up_paths_even_when_every_file_has_the_same_verdict(library: Any) -> None:
    from sqlalchemy import event

    service, _, files, _ = library
    service.audit_decodes()
    plans = []

    def capture(connection, cursor, sql, parameters, context, many):
        if "FROM decode_verifications AS v" in sql and "v.status IN" in sql:
            cursor.execute("EXPLAIN QUERY PLAN " + sql, parameters)
            plans.append([row[3] for row in cursor.fetchall()])

    with service.session_factory() as session:
        engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = service.decode_findings(
            paths=[files[-1]], statuses=["verified"], include_summary=False
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert result["total"] == 1
    assert len(plans) == 2
    for plan in plans:
        assert any("SEARCH v " in step and "normalized_path=?" in step for step in plan), plan


def test_check_named_files_reuses_a_current_result(library: Any) -> None:
    service, _music, files, decoder = library
    first = service.invoke("library.decode_verify.check", {"paths": [str(files[1])]})
    assert first["stored"] == 1 and first["results"][0]["source"] == "decoded"
    assert first["results"][0]["next_step"]["operation"] == "audio.replace_from_backup.preview"
    second = service.check_decodes([files[1]])
    assert second["results"][0]["source"] == "stored" and len(decoder.calls) == 1
    third = service.check_decodes([files[1]], reverify=True)
    assert third["results"][0]["source"] == "decoded" and len(decoder.calls) == 2
    stored = DecodeVerifyStore(service.session_factory).get_many([verification_key(files[1])])
    assert stored[verification_key(files[1])].status == "damaged"
    with pytest.raises(ValueError, match="audio"):
        service.check_decodes([files[1].with_suffix(".txt")])


def test_the_share_pause_follows_network_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    pacer = decode_verify_runs._NetworkPacer(250, sleep=slept.append)
    pacer.after(r"\\nas\share\Music\Artist\01 Title.mp3")
    assert slept == [0.25] and pacer.paused_seconds == 0.25
    from beatneat.application import duplicate_recycle

    monkeypatch.setattr(duplicate_recycle, "is_network_path", lambda _path: False)
    pacer.after(r"M:\Music\Artist\01 Title.mp3")
    assert slept == [0.25]
    off = decode_verify_runs._NetworkPacer(0, sleep=slept.append)
    off.after(r"\\nas\share\Music\Artist\01 Title.mp3")
    assert slept == [0.25]


def test_the_findings_feed_damaged_sources_full_auto_home_and_analytics(library: Any) -> None:
    from beatneat.application.decode_damage import health_decode, held_keys
    from beatneat.application.library_analytics import METRICS, TABS
    from beatneat.db.repositories import InventoryRepository

    service, music, files, _decoder = library
    junk = _track(music / "Other" / "04 Junk.mp3", title="Junk", number=4, frames=320)
    service.scan(selected_files=[junk])
    service.audit_decodes()
    # Review > Damaged sources.
    damaged = service.invoke("review.damaged_sources.list", {})
    block = damaged["decode_damaged"]
    assert block["held"] is True
    assert {item["path"] for item in block["items"]} == {str(files[1]), str(junk)}
    assert all(line.startswith("Full decode: ") for line in block["items"][0]["findings"])
    # Approve All's held set, and Full Auto's source health.
    assert len(held_keys(service.session_factory, service._settings())) == 2
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(files[1])
    outcome = service._full_auto_source_health_outcome(files[1], inventory=record)
    assert outcome is not None and outcome["outcome"] == "source_recovery_required"
    assert outcome["classification"]["decode_verify"]["status"] == "damaged"
    assert "full decode found damage" in outcome["classification"]["signals"]
    service.update_settings({"decode_verify_damaged_files": "list"})
    assert held_keys(service.session_factory, service._settings()) == frozenset()
    assert service._full_auto_source_health_outcome(files[1], inventory=record) is None
    # Home's line, the Unreadable files list and Analytics.
    assert health_decode(service.session_factory).line == (
        "2 files failed the full decode check (1 can't be decoded)"
    )
    unreadable = service.invoke("library.unreadable.list", {})
    assert [item["path"] for item in unreadable["decode_failures"]["items"]] == [str(junk)]
    assert "decode_check" in next(tab for tab in TABS if tab.tab == "health").metrics
    assert METRICS["decode_check"].source == "journals"


def test_analytics_counts_the_latest_results(library: Any) -> None:
    from beatneat.application.library_analytics import compute_metrics

    service, _music, _files, _decoder = library
    empty = compute_metrics(service.session_factory, ["decode_check"])
    assert empty.metrics[0].rows == ()
    service.audit_decodes()
    result = compute_metrics(service.session_factory, ["decode_check"])
    rows = {row.key: row.values[0] for row in result.metrics[0].rows}
    assert rows == {"verified": 2.0, "damaged": 1.0}
