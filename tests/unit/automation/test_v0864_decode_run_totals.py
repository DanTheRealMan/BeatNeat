"""0.8.64 (review T1008q): credits checked on disk in every mode, a stoppable check of them, the
run's totals per file, follow-up instructions, and a Deep Check-up stage that completes only on
an unchanged count.

* 1. Every credit that would make a file count as current is checked on disk, also one the
  mode's filter left out: a file changed on disk is read and needs a scan, in every mode.
* 2. A Deep Check-up stage completes only when the Library's generation held while it ran and
  nothing it counted became due again; otherwise it stays incomplete, and Continue counts again.
* 3. The check of the credits on disk stops at Pause or Cancel, waits a bounded time for each
  file (review T1008r: then pauses the run) and reports progress.
* 4. A part after Continue gives the run's totals per file (``run_totals``); both desktop paths
  show them, so a file checked again with new bytes counts once.
* 5. Which stage was counted again survives a second pause, and a run that ends with files
  needing a scan says so in ``next_step``.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0864_decode_saves import _header_finding, _more_tracks, _resume
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import _decoded, _earlier, _row, _store

from beatneat.automation import decode_verify_runs
from beatneat.db.decode_verify_repository import verification_key
from beatneat.ui.decode_verify_dialog import RunToken, _follow_server, _with_earlier, result_text

__all__ = ["library"]

RECOUNTED = "The library changed since this check-up counted, so it counted again."


def _decodes(monkeypatch: pytest.MonkeyPatch, *, failing: Path | None = None) -> list[str]:
    calls: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        calls.append(name)
        if failing is not None and name == str(failing):
            return name, None, None, "the synthetic decoder stopped midway"
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    return calls


def _append(path: Path) -> None:
    with path.open("ab") as stream:
        stream.write(b"new synthetic bytes")


def _paused(
    service: Any, paths: list[Path], calls: list[str], *, mode: str = "all", saved: int = 1
) -> tuple[dict[str, Any], dict[str, Any]]:
    options: dict[str, Any] = {"mode": mode, "paths": paths}
    if mode == "not_verified_since":
        options["since"] = "2000-01-01"
    part = service.audit_decodes(**options, is_cancelled=lambda: len(calls) >= saved)
    assert part["stored"] == saved and calls == [str(path) for path in paths[:saved]], part
    calls.clear()
    return options, part


def _checkup(service: Any, **options: Any) -> dict[str, Any]:
    return service.run_library_checkup(deep=True, checks=["decode_verify"], **options)


# -- 1. a credit is checked on disk in every mode (Medium) --------------------------------------


@pytest.mark.parametrize("mode", ["missing", "not_verified_since", "all"])
def test_a_credited_file_changed_on_disk_is_read_and_needs_a_scan_in_every_mode(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    calls = _decodes(monkeypatch)
    options, part = _paused(service, [first, second], calls, mode=mode)
    _append(first)  # no rescan
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    assert str(first) in calls and resumed["status"] == "paused", (calls, resumed)
    assert resumed["unsaved"].get("needs_scan") == 1, resumed
    assert "scan the Library first" in resumed["next_step"], resumed["next_step"]


# -- 3. the check on disk stops, waits a bounded time and reports progress (Medium) -------------


def test_the_check_on_disk_stops_at_cancel_before_the_next_file(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    calls = _decodes(monkeypatch)
    options, part = _paused(service, ordered, calls, saved=2)
    checked: list[str] = []
    real_stat = decode_verify_runs._stat_identity

    def stat(path: str) -> tuple[int, int] | None:
        checked.append(path)
        return real_stat(path)

    monkeypatch.setattr(decode_verify_runs, "_stat_identity", stat)
    messages: list[str] = []
    resumed = service.audit_decodes(
        **options,
        continuation=_resume(part),
        is_cancelled=lambda: bool(checked),
        progress=lambda _done, _total, message: messages.append(message),
    )
    assert len(checked) == 1 and not calls, (checked, calls)
    assert resumed["cancelled"] and resumed["stop_reason"] == "cancelled", resumed
    assert any("on disk" in message for message in messages), messages


def test_a_hung_check_on_disk_does_not_hold_the_run(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    calls = _decodes(monkeypatch)
    options, part = _paused(service, [first, second], calls)
    monkeypatch.setattr(decode_verify_runs, "STAT_TIMEOUT_SECONDS", 0.2)
    real_stat = decode_verify_runs._stat_identity
    release = threading.Event()

    def hung(path: str) -> tuple[int, int] | None:
        if path == str(first):
            release.wait(10)
        return real_stat(path)

    monkeypatch.setattr(decode_verify_runs, "_stat_identity", hung)
    began = time.monotonic()
    try:
        resumed = service.audit_decodes(**options, continuation=_resume(part))
    finally:
        release.set()
    assert time.monotonic() - began < 2.5, "the run waited for a hung check on disk"
    # Review T1008r (the coordinator's ruling): unanswered, the share is taken as unavailable:
    # the run pauses (Continue only) and reads nothing in this part.
    assert not calls and resumed["stop_reason"] == "share_unavailable", (calls, resumed)
    assert resumed["status"] == "paused" and resumed["paused"], resumed


# -- 4. the run's totals per file (Low) -----------------------------------------------------------


def test_a_file_another_check_verified_meanwhile_counts_once_in_the_totals(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    calls = _decodes(monkeypatch)
    options, part = _paused(service, [first, second], calls)
    _append(first)
    service.scan(selected_files=[first])
    assert service.audit_decodes(mode="all", paths=[first])["stored"] == 1  # another check
    calls.clear()
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    assert calls == [str(first), str(second)], calls
    assert resumed["run_totals"]["files"] == 2, resumed["run_totals"]
    merged = _with_earlier(part, resumed)
    assert merged["stored"] == merged["in_scope"] == 2, merged
    assert result_text(merged).startswith("Verified 2 files."), result_text(merged)


def test_a_damaged_file_checked_again_counts_once(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first = sorted(files, key=verification_key)[0]
    calls: list[str] = []

    def damaged(name: str, **_options: Any) -> Any:
        calls.append(name)
        return _decoded(name, 100)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", damaged)
    options, part = _paused(service, [first], calls)
    _append(first)
    service.scan(selected_files=[first])
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    merged = _with_earlier(part, resumed)
    assert merged["by_status"].get("damaged") == 1, merged["by_status"]
    assert "1 damaged" in result_text(merged), result_text(merged)


def test_a_failed_recheck_does_not_take_away_another_files_save(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    calls = _decodes(monkeypatch)
    options, part = _paused(service, [first, second], calls)
    _append(first)
    service.scan(selected_files=[first])
    _decodes(monkeypatch, failing=first)
    resumed = service.audit_decodes(**options, continuation=_resume(part))
    assert resumed["stored"] == 1 and resumed["not_completed"] == 1, resumed
    # Per file: the first keeps the result the run saved (its recheck saved nothing), the
    # second has the one saved now.
    assert _with_earlier(part, resumed)["stored"] == 2


def test_the_server_window_shows_the_runs_totals(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    calls = _decodes(monkeypatch)
    options, part = _paused(service, [first, second], calls)
    last = service.audit_decodes(**options, continuation=_resume(part))
    assert part["stored"] == last["stored"] == 1

    class Server:
        def run_operation(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return last

    shown = _follow_server(Server(), options, RunToken(), lambda *_: None, resume_id="paused")
    assert isinstance(shown, dict)
    assert result_text(shown).startswith("Verified 2 files."), result_text(shown)


# -- 5. follow-up instructions (Low) --------------------------------------------------------------


def test_a_run_that_ends_with_files_needing_a_scan_says_so(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second = sorted(files, key=verification_key)[:2]
    calls = _decodes(monkeypatch)
    options, result = _paused(service, [first, second], calls)
    _append(first)
    for _part in range(decode_verify_runs.MAX_READ_TRIES):
        result = service.audit_decodes(**options, continuation=_resume(result))
    assert result["status"] == "completed" and result["unsaved"].get("needs_scan") == 1, result
    assert "scan" in str(result["next_step"]), result["next_step"]


def test_the_recount_sentence_survives_a_second_pause(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, _files, _decoder = library
    calls = _decodes(monkeypatch)
    first = _checkup(service, is_cancelled=lambda: bool(calls))
    assert first["cancelled"] and not first["items"], first
    _more_tracks(service, music, 4)
    calls.clear()
    second = _checkup(service, previous_result=first, is_cancelled=lambda: bool(calls))
    assert second["cancelled"] and not second["items"], second
    final = _checkup(service, previous_result=second)
    item = final["items"][0]
    assert item.get("recounted") is True and RECOUNTED in item["summary"], item


# -- 2. a stage completes only on an unchanged count (Medium) -----------------------------------


def test_files_joining_while_the_stage_runs_leave_it_incomplete(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, files, _decoder = library
    _first, *current = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path, codec="flac") for path in current])
    _decodes(monkeypatch)
    real_audit = service.audit_decodes
    joined: list[Path] = []

    def audit(**options: Any) -> dict[str, Any]:
        if not options.get("count_only") and not joined:
            joined.extend(_more_tracks(service, music, 5))
        return real_audit(**options)

    monkeypatch.setattr(service, "audit_decodes", audit)
    result = _checkup(service)
    item = result["items"][0]
    assert item.get("incomplete") is True, item
    monkeypatch.setattr(service, "audit_decodes", real_audit)
    resumed = _checkup(service, previous_result=result)
    again = resumed["items"][0]
    assert RECOUNTED in again["summary"] and not again.get("incomplete"), again
    assert all(_row(service, path) is not None for path in joined)


def test_a_counted_file_due_again_makes_continue_count_again(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, second, settled = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(settled, codec="flac")])
    calls = _decodes(monkeypatch)
    paused = _checkup(service, is_cancelled=lambda: bool(calls))
    assert calls == [str(first)] and paused["checkpoint"]["done"]["decode_verify"] == 1
    _header_finding(service, first, wrong=True)  # due again, the generation unchanged
    calls.clear()
    resumed = _checkup(service, previous_result=paused)
    item = resumed["items"][0]
    assert _row(service, second) is not None, (calls, item)
    assert RECOUNTED in item["summary"], item
    assert (
        resumed["checkpoint"]["done"]["decode_verify"]
        == resumed["checkpoint"]["scope"]["decode_verify"]
    )


def test_a_file_due_again_while_the_stage_runs_leaves_it_incomplete(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, *_others = sorted(files, key=verification_key)
    calls: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        calls.append(name)
        if len(calls) == 2:
            _header_finding(service, first, wrong=True)  # the first, saved, is due again
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    monkeypatch.setattr(decode_verify_runs, "SAVE_BATCH", 1)  # the first is saved before
    result = _checkup(service)
    item = result["items"][0]
    assert _row(service, first) is not None and len(calls) == len(files), calls
    assert item.get("incomplete") is True, item


def test_an_unchanged_stage_still_completes(library: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    service, _music, files, _decoder = library
    _decodes(monkeypatch)
    result = _checkup(service)
    item = result["items"][0]
    assert not item.get("incomplete") and RECOUNTED not in item.get("summary", ""), item
    assert result["checkpoint"]["done"]["decode_verify"] == len(files)
