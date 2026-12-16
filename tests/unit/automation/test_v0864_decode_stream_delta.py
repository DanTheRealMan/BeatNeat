"""0.8.64 (review T1008r): a stream-only Continue checks the walks it saved on disk, a bounded
check of the credits on disk, a Deep Check-up that pauses when the Library changes, and the run's
totals with their own denominator.

* 1. A walk this run saved whose file changed on disk since is never reported as current: it is
  walked again when this part can choose it, else it needs a scan, and the run does not complete
  as clean (with the credits on and off).
* 2. The check of the credits on disk uses one helper at a time, sees Pause or Cancel within a
  quarter second, pauses the run as ``share_unavailable`` when a file does not answer, and reports
  numeric progress.
* 3. A Deep Check-up whose decode stage ends ``library_changed`` pauses for Continue; the stage is
  judged against the generation it was counted at; three such ends in a row complete it with a
  plain note.
* 4. ``run_totals`` carries the run's own denominator (``in_run``), and both desktop paths show the
  run's totals when the last part had nothing left to do.

Synthetic files, databases and transports only; the decoder and the stream walk are fakes.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0864_decode_credit import _settle
from tests.unit.automation.test_v0864_decode_saves import _resume
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import (
    _decoded,
    _earlier,
    _no_decode,
    _row,
    _store,
)

from beatneat.audio.mpeg_stream_continuity import StreamContinuity
from beatneat.automation import checkup_operations, decode_verify_runs
from beatneat.automation.runs import self_paused
from beatneat.db.decode_verify_repository import verification_key
from beatneat.ui.decode_verify_dialog import RunToken, _follow_server, _with_earlier, result_text

__all__ = ["library"]


def _append(path: Path) -> None:
    with path.open("ab") as stream:
        stream.write(b"new synthetic bytes")


def _decodes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def decode(name: str, **_options: Any) -> Any:
        calls.append(name)
        return _decoded(name, 0)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    return calls


def _paused(service: Any, paths: list[Path], calls: list[str], *, saved: int = 1) -> Any:
    options: dict[str, Any] = {"mode": "all", "paths": paths}
    part = service.audit_decodes(**options, is_cancelled=lambda: len(calls) >= saved)
    assert part["stored"] == saved and calls == [str(path) for path in paths[:saved]], part
    calls.clear()
    return options, part


def _walks(library: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[Path], list[str]]:
    """Earlier results for the three MP3s and a walk that compares the file on disk with the
    scanned size and modification time it is given (as the real walk does)."""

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


def _stream_part(service: Any, ordered: list[Path], calls: list[str], *, walked: int) -> Any:
    part = service.audit_decodes(
        mode="stream_only", paths=ordered, workers=1, is_cancelled=lambda: len(calls) >= walked
    )
    assert part["stored"] == walked and len(calls) == walked, (part, calls)
    calls.clear()
    return part


def _go_on(service: Any, ordered: list[Path], part: Any, **options: Any) -> Any:
    return service.audit_decodes(
        mode="stream_only", paths=ordered, workers=1, continuation=_resume(part), **options
    )


@pytest.fixture
def blocked_stats(monkeypatch: pytest.MonkeyPatch) -> Any:
    """``_stat_identity`` held until released (always released at the end of the test)."""

    release = threading.Event()
    begun = threading.Event()
    probed: list[str] = []
    real = decode_verify_runs._stat_identity

    def stat(path: str) -> tuple[int, int] | None:
        probed.append(path)
        begun.set()
        release.wait(30)
        return real(path)

    monkeypatch.setattr(decode_verify_runs, "_stat_identity", stat)
    try:
        yield begun, release, probed
    finally:
        release.set()
        deadline = time.monotonic() + 5
        while (
            any(thread.name == "decode-verify-stat" for thread in threading.enumerate())
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)


def _helpers() -> int:
    return sum(thread.name == "decode-verify-stat" for thread in threading.enumerate())


# -- 1. a stream-only Continue checks its saved walks on disk (Medium) ---------------------------


@pytest.mark.parametrize("credits", [True, False])
def test_a_walk_whose_file_changed_on_disk_is_walked_again_and_not_current(
    library: Any, monkeypatch: pytest.MonkeyPatch, credits: bool
) -> None:
    monkeypatch.setattr(decode_verify_runs, "CREDITS_ACROSS_PARTS", credits)
    service, ordered, calls = _walks(library, monkeypatch)
    part = _stream_part(service, ordered, calls, walked=1)
    _append(ordered[0])  # no rescan
    resumed = _go_on(service, ordered, part)
    assert str(ordered[0]) in calls, calls
    assert resumed["status"] == "paused" and resumed["stop_reason"] == "read_again", resumed
    assert "scan the Library first" in resumed["next_step"], resumed["next_step"]
    # The old walk is no result of the bytes on disk: the totals leave it out.
    assert resumed["run_totals"]["files"] == 2 and resumed["run_totals"]["changed"] == 1
    assert "Checked 3" not in result_text(_with_earlier(part, resumed))


@pytest.mark.parametrize("credits", [True, False])
def test_a_changed_walk_left_after_its_tries_needs_a_scan(
    library: Any, monkeypatch: pytest.MonkeyPatch, credits: bool
) -> None:
    monkeypatch.setattr(decode_verify_runs, "CREDITS_ACROSS_PARTS", credits)
    service, ordered, calls = _walks(library, monkeypatch)
    result = _stream_part(service, ordered, calls, walked=1)
    _append(ordered[0])
    for _part in range(decode_verify_runs.MAX_READ_TRIES):
        result = _go_on(service, ordered, result)
        if result["status"] == "completed":
            break
    assert result["status"] == "completed", result
    assert "scan the Library" in str(result["next_step"]), result["next_step"]
    assert result["run_totals"]["files"] == 2 and result["run_totals"]["changed"] == 1


def test_an_unchanged_walk_is_not_walked_again(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, ordered, calls = _walks(library, monkeypatch)
    part = _stream_part(service, ordered, calls, walked=1)
    resumed = _go_on(service, ordered, part)
    assert calls == [str(path) for path in ordered[1:]], calls
    assert resumed["status"] == "completed" and resumed["next_step"] is None, resumed
    assert resumed["run_totals"]["files"] == 3 and not resumed["run_totals"]["changed"]


def test_a_stream_continue_pauses_when_a_saved_walk_does_not_answer(
    library: Any, monkeypatch: pytest.MonkeyPatch, blocked_stats: Any
) -> None:
    service, ordered, calls = _walks(library, monkeypatch)
    part = _stream_part(service, ordered, calls, walked=1)
    monkeypatch.setattr(decode_verify_runs, "STAT_TIMEOUT_SECONDS", 0.1)
    resumed = _go_on(service, ordered, part)
    assert not calls and resumed["stop_reason"] == "share_unavailable", (calls, resumed)
    assert resumed["status"] == "paused" and self_paused(resumed) == "share_unavailable"
    assert "did not answer" in result_text(resumed), result_text(resumed)


# -- 2. the check of the credits on disk is bounded (Medium) -------------------------------------


def test_pause_during_a_hung_check_on_disk_returns_within_a_second(
    library: Any, monkeypatch: pytest.MonkeyPatch, blocked_stats: Any
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    calls = _decodes(monkeypatch)
    options, part = _paused(service, ordered, calls, saved=2)
    begun, _release, probed = blocked_stats
    stop = threading.Event()
    answer: list[Any] = []
    worker = threading.Thread(
        target=lambda: answer.append(
            service.audit_decodes(**options, continuation=_resume(part), is_cancelled=stop.is_set)
        )
    )
    worker.start()
    assert begun.wait(8)
    asked = time.monotonic()
    stop.set()
    worker.join(5)
    assert answer and time.monotonic() - asked < 1.0, "Pause waited for the hung check on disk"
    assert answer[0]["cancelled"] and not calls, answer
    assert _helpers() <= 1 and len(probed) == 1, probed
    # A Continue while that check still hangs starts no second helper. Review T1008s (the
    # coordinator's ruling): nor does it pause: the credits it cannot check on disk are read
    # normally, and the read checks them.
    monkeypatch.setattr(decode_verify_runs, "STAT_TIMEOUT_SECONDS", 0.3)
    again = service.audit_decodes(**options, continuation=_resume(part))
    assert again["status"] == "completed", again
    assert calls == [str(path) for path in ordered], calls
    assert len(probed) == 1 and _helpers() <= 1, probed


def test_a_check_on_disk_that_does_not_answer_pauses_the_run(
    library: Any, monkeypatch: pytest.MonkeyPatch, blocked_stats: Any
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    calls = _decodes(monkeypatch)
    options, part = _paused(service, ordered, calls, saved=2)
    _begun, release, probed = blocked_stats
    monkeypatch.setattr(decode_verify_runs, "STAT_TIMEOUT_SECONDS", 0.1)
    began = time.monotonic()
    paused = service.audit_decodes(**options, continuation=_resume(part))
    assert time.monotonic() - began < 2, "the run waited past the first file not answering"
    assert probed == [str(ordered[0])] and not calls, (probed, calls)
    assert paused["status"] == "paused" and self_paused(paused) == "share_unavailable", paused
    assert "Continue" in paused["next_step"], paused["next_step"]
    assert "did not answer" in result_text(paused), result_text(paused)
    # Once the share answers, Continue goes on and reads the rest.
    release.set()
    deadline = time.monotonic() + 5
    while _helpers() and time.monotonic() < deadline:
        time.sleep(0.02)
    finished = service.audit_decodes(**options, continuation=_resume(paused))
    assert calls == [str(ordered[2])] and finished["status"] == "completed", (calls, finished)


def test_the_check_on_disk_reports_numeric_progress(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    calls = _decodes(monkeypatch)
    options, part = _paused(service, ordered, calls, saved=2)
    monkeypatch.setattr(decode_verify_runs, "_STAT_PROGRESS_EVERY", 1)
    seen: list[tuple[int, int]] = []
    service.audit_decodes(
        **options,
        continuation=_resume(part),
        progress=lambda done, total, words: (
            seen.append((done, total)) if "on disk" in words else None
        ),
    )
    assert seen == [(0, 2), (1, 2)], seen


# -- 3. a Deep Check-up that saw the Library change pauses for Continue (Medium) -----------------


def _joining(service: Any, music: Path, monkeypatch: pytest.MonkeyPatch, runs: int) -> list[Path]:
    """Each of the next ``runs`` decode stages sees a new MP3 join the Library while it runs."""

    real_audit = service.audit_decodes
    joined: list[Path] = []
    started: list[int] = []

    def audit(**options: Any) -> dict[str, Any]:
        if not options.get("count_only") and not options.get("mode") and len(started) < runs:
            started.append(1)
            # Under a folder that sorts after the others, so the stage reads it last.
            number = 10 + len(joined)
            path = _track(
                music / "Zeta" / f"{number:02d}.mp3", title=f"Joined {number}", number=number
            )
            service.scan(selected_files=[path])
            joined.append(path)
        return real_audit(**options)

    monkeypatch.setattr(service, "audit_decodes", audit)
    return joined


def test_a_stage_that_saw_the_library_change_pauses_the_checkup_for_continue(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, _files, _decoder = library
    _decodes(monkeypatch)
    joined = _joining(service, music, monkeypatch, runs=1)
    run = service.submit_operation_run(
        "library.checkup.run", {"deep": True, "checks": ["decode_verify"]}, transport="http"
    )
    ended = _settle(service, run["run_id"])
    item = ended["result"]["items"][0]
    assert item["reason"] == "library_changed" and "Continue" in item["summary"], item
    assert ended["status"] == "paused" and ended["controls"]["continue"], ended
    assert ended["stop_reason"] == "library_changed", ended
    resumed = _settle(service, service.resume_operation_run(ended["run_id"])["run_id"])
    assert resumed["status"] == "completed", resumed
    again = resumed["result"]["items"][0]
    assert not again.get("incomplete") and again.get("recounted"), again
    assert _row(service, joined[0]) is not None


def test_three_changes_in_a_row_complete_the_stage_with_a_plain_note(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, _files, _decoder = library
    _decodes(monkeypatch)
    joined = _joining(service, music, monkeypatch, runs=3)
    result = service.run_library_checkup(deep=True, checks=["decode_verify"])
    for _ in range(2):
        assert result["paused"] and result["stop_reason"] == "library_changed", result
        result = service.run_library_checkup(
            deep=True, checks=["decode_verify"], previous_result=result
        )
    assert not result.get("paused"), result
    item = result["items"][0]
    assert not item.get("incomplete") and item.get("reason") == "library_kept_changing", item
    assert "kept changing" in item["summary"], item
    assert item["not_read"] == [str(joined[-1])], item


def test_the_stage_is_judged_against_the_generation_it_was_counted_at(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, files, _decoder = library
    first, *settled = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path, codec="flac") for path in settled])
    calls = _decodes(monkeypatch)
    real_generation = checkup_operations._library_generation
    reads: list[int] = []

    def generation(current: Any) -> int:
        value = real_generation(current)
        reads.append(value)
        if len(reads) == 2:
            # Between the check of the count and the stage: a peer verifies the only file due,
            # and a scan adds another.
            assert service.audit_decodes(paths=[first])["stored"] == 1
            path = _track(music / "20.mp3", title="Joined", number=20)
            service.scan(selected_files=[path])
            calls.clear()
        return value

    monkeypatch.setattr(checkup_operations, "_library_generation", generation)
    result = service.run_library_checkup(deep=True, checks=["decode_verify"])
    item = result["items"][0]
    assert item.get("reason") == "library_changed" and result["paused"], item


# -- 4. the run's totals and their denominator (Low) ---------------------------------------------


def test_the_run_totals_carry_the_runs_own_denominator(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, ordered, calls = _walks(library, monkeypatch)
    part = _stream_part(service, ordered, calls, walked=1)
    resumed = _go_on(service, ordered, part)
    totals = resumed["run_totals"]
    assert resumed["in_scope"] == 2 and totals["files"] == totals["in_run"] == 3, resumed


def test_both_windows_show_the_totals_when_a_peer_checked_the_rest(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, ordered, calls = _walks(library, monkeypatch)
    part = _stream_part(service, ordered, calls, walked=1)
    assert service.audit_decodes(mode="stream_only", paths=ordered[1:], workers=1)["stored"] == 2
    last = _go_on(service, ordered, part)
    assert last["selected"] == 0 and last["run_totals"]["in_run"] == 1, last

    class Server:
        def run_operation(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return last

    shown = _follow_server(Server(), {"mode": "stream_only"}, RunToken(), lambda *_: None)
    assert isinstance(shown, dict)
    local = result_text(_with_earlier(part, last))
    assert local.startswith("Checked 1 MP3 for glitches"), local
    assert result_text(shown) == local


def test_the_full_decode_windows_show_the_totals_when_nothing_is_left(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    calls = _decodes(monkeypatch)
    options: dict[str, Any] = {"mode": "missing", "paths": ordered}
    part = service.audit_decodes(**options, is_cancelled=lambda: bool(calls))
    assert service.audit_decodes(mode="missing", paths=ordered[1:])["stored"] == 2
    last = service.audit_decodes(**options, continuation=_resume(part))
    assert last["selected"] == 0 and last["run_totals"]["in_run"] == 1, last
    assert result_text(last).startswith("Verified 1 file."), result_text(last)
    assert result_text(_with_earlier(part, last)) == result_text(last)


def test_nothing_to_do_only_when_the_whole_run_checked_nothing(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, ordered, calls = _walks(library, monkeypatch)
    part = service.audit_decodes(
        mode="stream_only", paths=ordered, workers=1, is_cancelled=lambda: True
    )
    assert part["stored"] == 0 and not calls, part
    assert service.audit_decodes(mode="stream_only", paths=ordered, workers=1)["stored"] == 3
    last = _go_on(service, ordered, part)
    assert last["run_totals"] == {
        "files": 0,
        "in_run": 0,
        "changed": 0,
        "by_status": {},
        "not_fully_checked": 0,
        "glitches": 0,
    }, last["run_totals"]
    assert result_text(last).startswith("Every MP3 is checked for glitches; nothing to do.")
