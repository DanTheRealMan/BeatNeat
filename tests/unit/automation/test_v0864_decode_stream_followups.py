"""0.8.64 (review T1008s): one header-currency rule, the scan instruction on the desktop, a busy
helper that never strands another Continue, and a Deep Check-up that pauses when the Library
shrinks.

* 1. An outdated wrong-duration-header finding is no hint anywhere: observing the Library row,
  judging the decode, comparing at the save, and finding a header recheck.
* 2. Both desktop summaries of the glitch check alone show the service's step (a scan first, a
  Full decode check for a changed MP3 scanned again), and ``in_run`` counts every path of the run.
* 3. A helper still blocked on another check never pauses this run: the file is read normally.
* 4. A decode stage that ends incomplete while the Library shrank pauses the check-up, and its
  note never names a file the check-up read.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0864_decode_saves import _resume
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import _decoded, _earlier, _no_decode, _store

from beatneat.application.decode_damage import current_damage
from beatneat.audio.mpeg_stream_continuity import StreamContinuity
from beatneat.automation import decode_verify_runs
from beatneat.db.decode_verify_repository import VerificationEntry, verification_key
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audit_currency import AUDIT_VERSION, V8_AUDIT_VERSION
from beatneat.domain.decode_verify import DecodeMeasurement, verdict
from beatneat.ui.decode_verify_dialog import _with_earlier, result_text

__all__ = ["library"]


def _append(path: Path) -> None:
    with path.open("ab") as stream:
        stream.write(b"new synthetic bytes")


def _finding(service: Any, path: Path, *, current: bool, wrong: bool = True) -> None:
    """A wrong-duration-header finding of today's audit, or of an older audit version."""

    with service.session_factory.begin() as session:
        row = (
            session.query(InventoryRecordModel)
            .filter_by(normalized_path=verification_key(path))
            .one()
        )
        row.audio_integrity_findings = '[{"code": "duration_header_wrong"}]' if wrong else "[]"
        row.audio_integrity_state = "fail" if wrong else "pass"
        row.audio_integrity_version = AUDIT_VERSION if current else V8_AUDIT_VERSION
        row.header_duration_seconds = 600.0
        row.duration_seconds = 120.0


def _short_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    def decode(name: str, *_args: Any, **_options: Any) -> Any:
        info = Path(name).stat()
        measurement = DecodeMeasurement(
            status="decoded",
            codec="mp3",
            header_seconds=600.0,
            decoded_seconds=120.0,
            stream_state="checked",
            stream_frames=4_600,
        )
        return name, measurement.document(), (info.st_size, info.st_mtime_ns), None

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)


def _walks(library: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[Path], list[str]]:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path) for path in ordered])
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _no_decode)
    calls: list[str] = []

    def walk(path: str, size: int, mtime: int) -> Any:
        calls.append(path)
        info = Path(path).stat()
        if (info.st_size, info.st_mtime_ns) != (size, mtime):
            return path, None, 0, "changed_since_scan"
        return path, StreamContinuity(frames=100, state="checked"), size, None

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    return service, ordered, calls


def _stream_part(service: Any, paths: list[Path], calls: list[str]) -> Any:
    before = len(calls)
    part = service.audit_decodes(
        mode="stream_only", paths=paths, workers=1, is_cancelled=lambda: len(calls) > before
    )
    assert part["stored"] == 1, part
    return part


def _go_on(service: Any, paths: list[Path], part: Any, **options: Any) -> Any:
    return service.audit_decodes(
        mode="stream_only", paths=paths, workers=1, continuation=_resume(part), **options
    )


# -- 1. one header-currency rule (High) ----------------------------------------------------------


@pytest.mark.parametrize("named", [False, True], ids=["batch", "named"])
@pytest.mark.parametrize("current", [True, False], ids=["current-audit", "outdated-audit"])
def test_only_todays_header_finding_softens_a_short_decode(
    library: Any, monkeypatch: pytest.MonkeyPatch, named: bool, current: bool
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _finding(service, path, current=current)
    _short_decode(monkeypatch)
    if named:
        service.check_decodes([path], reverify=True)
    else:
        assert service.audit_decodes(mode="all", paths=[path])["stored"] == 1
    row = _store(service).get_many([verification_key(path)])[verification_key(path)]
    info = path.stat()
    held = current_damage(service.session_factory, path, info.st_size, info.st_mtime_ns)
    expected = ("attention", True, False) if current else ("damaged", False, True)
    assert (row.status, row.header_wrong, held is not None) == expected


def test_a_result_judged_with_an_outdated_finding_is_due_for_a_header_recheck(
    library: Any,
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    info = path.stat()
    measurement = DecodeMeasurement(
        status="decoded", codec="mp3", header_seconds=600.0, decoded_seconds=120.0
    )
    judged = verdict(measurement, "standard", header_wrong=True)
    store = _store(service)
    store.put_many(
        [
            VerificationEntry(
                str(path), info.st_size, info.st_mtime_ns, measurement, judged, "standard", True
            )
        ]
    )
    _finding(service, path, current=False)
    assert verification_key(path) in store.header_recheck_keys()
    _finding(service, path, current=True)
    assert verification_key(path) not in store.header_recheck_keys()


# -- 2. the scan instruction on the desktop (Medium) ---------------------------------------------


@pytest.mark.parametrize("finished", [False, True], ids=["paused", "after-its-tries"])
def test_both_desktop_summaries_say_to_scan(
    library: Any, monkeypatch: pytest.MonkeyPatch, finished: bool
) -> None:
    service, ordered, calls = _walks(library, monkeypatch)
    part = _stream_part(service, ordered, calls)
    _append(ordered[0])
    result = _go_on(service, ordered, part)
    while finished and result["status"] != "completed":
        result = _go_on(service, ordered, result)
    local = result_text(_with_earlier(part, result))
    assert "scan the Library" in result["next_step"], result["next_step"]
    assert "scan the library" in local.casefold(), local
    assert result_text(result) == local


@pytest.mark.parametrize("others", [False, True], ids=["alone", "with-others"])
def test_a_changed_walk_scanned_again_needs_a_full_decode_check(
    library: Any, monkeypatch: pytest.MonkeyPatch, others: bool
) -> None:
    service, ordered, calls = _walks(library, monkeypatch)
    scope = ordered if others else ordered[:1]
    part = _stream_part(service, scope, calls)
    _append(scope[0])
    service.scan(selected_files=scope[:1])
    result = _go_on(service, scope, part)
    totals = result["run_totals"]
    assert totals["changed"] == 1 and totals["in_run"] == len(scope), totals
    assert "Full decode check" in str(result["next_step"]), result["next_step"]
    shown = result_text(_with_earlier(part, result))
    assert "Full decode check" in shown and "nothing to do" not in shown, shown
    assert result_text(result) == shown


# -- 3. a busy helper never strands another Continue (Medium) ------------------------------------


@pytest.fixture
def held_helper(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A check on disk of one path held until released (always released at the end)."""

    release = threading.Event()
    held: list[str] = []
    probed: list[str] = []
    real = decode_verify_runs._stat_identity

    def stat(path: str) -> tuple[int, int] | None:
        probed.append(path)
        if path in held:
            release.wait(30)
        return real(path)

    monkeypatch.setattr(decode_verify_runs, "_stat_identity", stat)
    try:
        yield held, probed
    finally:
        release.set()
        deadline = time.monotonic() + 5
        while (
            any(thread.name == "decode-verify-stat" for thread in threading.enumerate())
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)


def test_a_helper_blocked_on_another_run_does_not_pause_a_stream_continue(
    library: Any, monkeypatch: pytest.MonkeyPatch, held_helper: Any
) -> None:
    held, probed = held_helper
    service, ordered, calls = _walks(library, monkeypatch)
    blocked = _stream_part(service, ordered[:1], calls)
    healthy = _stream_part(service, ordered[1:], calls)
    held.append(str(ordered[0]))
    monkeypatch.setattr(decode_verify_runs, "STAT_TIMEOUT_SECONDS", 0.1)
    # The other run's own check times out: that run pauses.
    assert _go_on(service, ordered[:1], blocked)["stop_reason"] == "share_unavailable"
    calls.clear()
    for _ in range(2):
        result = _go_on(service, ordered[1:], healthy)
        assert result["status"] == "completed" and not result.get("share_not_answering"), result
    # Unchecked on disk while the helper is busy, its walk is checked by walking it again.
    assert str(ordered[1]) in calls and str(ordered[1]) not in probed, (calls, probed)
    assert sum(thread.name == "decode-verify-stat" for thread in threading.enumerate()) <= 1


def test_a_helper_blocked_on_another_run_does_not_pause_a_full_decode_continue(
    library: Any, monkeypatch: pytest.MonkeyPatch, held_helper: Any
) -> None:
    held, probed = held_helper
    service, _music, files, _decoder = library
    first, second, third = sorted(files, key=verification_key)
    read: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        read.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    blocked = service.audit_decodes(mode="all", paths=[first], is_cancelled=lambda: bool(read))
    healthy = service.audit_decodes(
        mode="all", paths=[second, third], is_cancelled=lambda: len(read) > 1
    )
    assert blocked["stored"] == healthy["stored"] == 1
    held.append(str(first))
    monkeypatch.setattr(decode_verify_runs, "STAT_TIMEOUT_SECONDS", 0.1)
    other = service.audit_decodes(mode="all", paths=[first], continuation=_resume(blocked))
    assert other["stop_reason"] == "share_unavailable", other
    read.clear()
    result = service.audit_decodes(mode="all", paths=[second, third], continuation=_resume(healthy))
    assert result["status"] == "completed" and read == [str(second), str(third)], (read, result)
    assert str(second) not in probed, probed


# -- 4. a Deep Check-up that saw the Library shrink, and its note (Medium, Low) ------------------


def test_a_stage_left_incomplete_while_the_library_shrank_pauses_the_checkup(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    first, *rest = sorted(files, key=verification_key)
    read: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        read.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    real_audit = service.audit_decodes
    gone: list[str] = []

    def audit(**options: Any) -> dict[str, Any]:
        if not options.get("count_only") and not gone:
            gone.append(str(first))
            with service.session_factory.begin() as session:
                session.query(InventoryRecordModel).filter_by(
                    normalized_path=verification_key(first)
                ).delete()
        return real_audit(**options)

    monkeypatch.setattr(service, "audit_decodes", audit)
    result = service.run_library_checkup(deep=True, checks=["decode_verify"])
    assert read == [str(path) for path in rest], read
    assert result.get("paused") and result["stop_reason"] == "library_changed", result


def test_the_kept_changing_note_never_names_a_file_the_checkup_read(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    target, *settled = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path, codec="flac") for path in settled])
    read: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        read.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    real_audit = service.audit_decodes
    rounds: list[int] = []

    def audit(**options: Any) -> dict[str, Any]:
        result = real_audit(**options)
        if not options.get("count_only") and result.get("stored"):
            # The file just read becomes due again (a new header finding), its bytes the same.
            rounds.append(1)
            _finding(service, target, current=True, wrong=len(rounds) % 2 == 1)
        return result

    monkeypatch.setattr(service, "audit_decodes", audit)
    result = service.run_library_checkup(deep=True, checks=["decode_verify"])
    for _ in range(2):
        assert result.get("paused"), result
        result = service.run_library_checkup(
            deep=True, checks=["decode_verify"], previous_result=result
        )
    item = result["items"][0]
    assert item["reason"] == "library_kept_changing" and read == [str(target)] * 3, (item, read)
    assert item["not_read"] == [] and "it read every file it counted" in item["summary"], item


# -- review T1008t: a walk the busy helper left unchecked never counts (Medium) -------------------


def _busy(
    library: Any, monkeypatch: pytest.MonkeyPatch, held_helper: Any
) -> tuple[Any, list[Path], list[str], Any]:
    """Two MP3s walked by one run that paused, and the check-on-disk helper held on a third
    MP3 of another run (whose own Continue paused when its check timed out)."""

    held, _probed = held_helper
    service, ordered, calls = _walks(library, monkeypatch)
    other = _stream_part(service, ordered[:1], calls)
    before = len(calls)
    earlier = service.audit_decodes(
        mode="stream_only",
        paths=ordered[1:],
        workers=1,
        is_cancelled=lambda: len(calls) >= before + 2,
    )
    assert earlier["stored"] == 2, earlier
    held.append(str(ordered[0]))
    monkeypatch.setattr(decode_verify_runs, "STAT_TIMEOUT_SECONDS", 0.1)
    assert _go_on(service, ordered[:1], other)["stop_reason"] == "share_unavailable"
    calls.clear()
    return service, ordered[1:], calls, earlier


def test_a_walk_left_past_the_limit_while_the_helper_is_busy_is_not_counted(
    library: Any, monkeypatch: pytest.MonkeyPatch, held_helper: Any
) -> None:
    service, paths, calls, earlier = _busy(library, monkeypatch, held_helper)
    _append(paths[1])
    result = _go_on(service, paths, earlier, limit=1)
    assert calls == [str(paths[0])], calls
    totals = result["run_totals"]
    assert totals["files"] == 1 and totals["unchecked"] == 1 and not totals["changed"], totals
    shown = result_text(result)
    assert "Checked 2" not in shown and "not counted as checked" in shown, shown


def test_a_walk_cancelled_before_its_rewalk_is_not_counted(
    library: Any, monkeypatch: pytest.MonkeyPatch, held_helper: Any
) -> None:
    service, paths, calls, earlier = _busy(library, monkeypatch, held_helper)
    stop = threading.Event()

    def progress(_done: int, _total: int, words: str) -> None:
        if "without decoding" in words:
            stop.set()  # the walks begin: Pause before any is read

    result = _go_on(service, paths, earlier, is_cancelled=stop.is_set, progress=progress)
    assert result["cancelled"] and not calls, (result, calls)
    assert result["run_totals"]["files"] == 0 and result["run_totals"]["unchecked"] == 2


def test_a_missing_file_never_counts_as_checked_after_its_tries(
    library: Any, monkeypatch: pytest.MonkeyPatch, held_helper: Any
) -> None:
    service, paths, calls, earlier = _busy(library, monkeypatch, held_helper)
    real_walk = decode_verify_runs.check_stream_detached

    def walk(path: str, size: int, mtime: int) -> Any:
        if not Path(path).exists():
            calls.append(path)
            return path, None, 0, "unavailable"
        return real_walk(path, size, mtime)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    paths[0].unlink()
    result = _go_on(service, paths, earlier)
    while result["status"] == "paused":
        result = _go_on(service, paths, result)
    assert result["status"] == "completed" and calls.count(str(paths[0])) == 3, (result, calls)
    totals = result["run_totals"]
    assert totals["files"] == 1 and totals["unchecked"] == 1, totals
    assert "not counted as checked" in str(result["next_step"]), result["next_step"]
    assert "Checked 2" not in result_text(result), result_text(result)


def test_a_full_decode_credit_left_past_the_limit_while_the_helper_is_busy_is_not_counted(
    library: Any, monkeypatch: pytest.MonkeyPatch, held_helper: Any
) -> None:
    held, _probed = held_helper
    service, _music, files, _decoder = library
    first, second, third = sorted(files, key=verification_key)
    read: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        read.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    other = service.audit_decodes(mode="all", paths=[first], is_cancelled=lambda: bool(read))
    earlier = service.audit_decodes(
        mode="all", paths=[second, third], is_cancelled=lambda: len(read) >= 3
    )
    assert other["stored"] == 1 and earlier["stored"] == 2, (other, earlier)
    held.append(str(first))
    monkeypatch.setattr(decode_verify_runs, "STAT_TIMEOUT_SECONDS", 0.1)
    assert (
        service.audit_decodes(mode="all", paths=[first], continuation=_resume(other))["stop_reason"]
        == "share_unavailable"
    )
    read.clear()
    result = service.audit_decodes(
        mode="all", paths=[second, third], continuation=_resume(earlier), limit=1
    )
    assert read == [str(second)], read
    totals = result["run_totals"]
    assert totals["files"] == 1 and totals["unchecked"] == 1, totals
    assert totals["changed"] == 0, totals
    text = result_text(result)
    assert text.startswith("Verified 1 file."), text
    assert "not counted as checked" in text, text
    assert "not counted as checked" in str(result["next_step"]), result["next_step"]


# -- review T1008t: named Verify and the findings never serve a soft verdict due again (Medium) ----


def test_default_named_verify_checks_again_a_soft_verdict_awaiting_a_header_recheck(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _finding(service, path, current=True)
    _short_decode(monkeypatch)
    service.check_decodes([path], reverify=True)
    key = verification_key(path)
    assert _store(service).get_many([key])[key].status == "attention"
    _finding(service, path, current=False)
    answer = service.check_decodes([path])
    item = answer["results"][0] if "results" in answer else answer["items"][0]
    assert item.get("source") == "decoded", item
    info = path.stat()
    assert current_damage(service.session_factory, path, info.st_size, info.st_mtime_ns)


def test_the_findings_mark_a_result_awaiting_a_header_recheck(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _finding(service, path, current=True)
    _short_decode(monkeypatch)
    service.check_decodes([path], reverify=True)
    listed = service.decode_findings(statuses=["attention"])["items"]
    assert len(listed) == 1 and not listed[0].get("header_recheck"), listed
    _finding(service, path, current=False)
    marked = service.decode_findings(statuses=["attention"])["items"][0]
    assert marked["header_recheck"] is True, marked
    assert "header" in marked["header_recheck_note"], marked
