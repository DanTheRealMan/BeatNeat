"""0.8.64: the stream check on its own, without a decode (mode ``stream_only``).

An MP3 whose result came from before the stream check keeps its decode result, but its glitch
check was never done. The pass walks its frames as the full check does after a decode, records
what the walk found beside the decode result, and never decodes. The decode's verdict and findings
stay; the walk can only add Plays with glitches (information) or the note that it covered part of
the stream. Synthetic MPEG files and a temporary library; no decoder.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_no_result_counts import _entry, _old_row

from beatneat.application.decode_damage import health_decode
from beatneat.audio import decode_verify
from beatneat.audio.mpeg_stream_continuity import StreamContinuity
from beatneat.automation import decode_verify_runs
from beatneat.automation.decode_verify_runs import DecodeAuditContinuation
from beatneat.db.decode_verify_repository import (
    DecodeVerifyStore,
    SensitivityChanged,
    verification_key,
)
from beatneat.domain.decode_verify import (
    EARLIER_VERSION,
    GLITCH_CODE,
    RECHECK_MIN_WARNINGS,
    VERIFY_VERSION,
    DecodeMeasurement,
    due_again,
    due_for_stream_check,
)
from beatneat.ui.decode_verify_dialog import result_text

__all__ = ["library"]


def _store(service: Any) -> DecodeVerifyStore:
    return DecodeVerifyStore(service.session_factory)


def _row(service: Any, path: Path) -> Any:
    key = verification_key(path)
    return _store(service).get_many([key]).get(key)


def _earlier(path: Path, **values: Any) -> Any:
    """A result of the earlier version: a whole decode, no stream check."""

    fields: dict[str, Any] = {
        "status": "decoded",
        "codec": "mp3",
        "header_seconds": 120.0,
        "decoded_seconds": 120.0,
        "version": EARLIER_VERSION,
        # Stored before the stream check: the document has no stream or checksum fields at all.
        "crc_studied": False,
    }
    fields.update(values)
    return _entry(path, DecodeMeasurement(**fields))


def _no_decode(*_arguments: Any, **_options: Any) -> Any:
    raise AssertionError("The stream check must not decode.")


@pytest.fixture
def walked(library: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The library with earlier results for its three MP3s, the decoder forbidden, one worker."""

    service, music, files, _ = library
    _store(service).put_many([_earlier(path) for path in files])
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _no_decode)
    monkeypatch.setattr(decode_verify, "verify_file", _no_decode)
    return service, music, files


def _walks(found: dict[str, StreamContinuity]) -> Any:
    """A stream check that finds this for these file names (the real walk for the others)."""

    real = decode_verify.check_stream_detached

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        name = Path(path).name
        if name in found:
            return path, found[name], size, None
        return real(path, size, modified_time_ns)

    return check


# -- which files -----------------------------------------------------------------------------------


def test_only_decoded_mp3_results_without_a_stream_check_are_taken(walked: Any) -> None:
    service, music, files = walked
    more = [_track(music / "Other" / f"0{n} More.mp3", title=f"M{n}", number=n) for n in (4, 5, 6)]
    service.scan(selected_files=more)
    store = _store(service)
    store.put_many(
        [
            # Already stream-checked by a full check.
            _earlier(
                more[0],
                version=VERIFY_VERSION,
                stream_state="checked",
                stream_frames=9,
                crc_studied=True,
            ),
            # Not decoded: nothing to add a stream check to.
            _earlier(more[1], status="undecodable", error="no audio decoded"),
            # Another format: no stream check exists for it.
            _earlier(more[2], codec="flac"),
        ]
    )
    # Its checksums are due for a whole decode (it is checked again there, stream and all).
    store.put_many([_earlier(files[2], error_kinds={"crc_mismatch": 40}, decode_errors=40)])
    counted = service.audit_decodes(mode="stream_only", count_only=True)
    assert counted["read_only"] and counted["selected"] == 2
    assert counted["sample"] == sorted([str(files[0]), str(files[1])])
    # The selection in SQL is the rule in the domain, row by row.
    taken = {row[0] for row in store.stream_check_candidates()}
    stored = store.get_many(verification_key(path) for path in [*files, *more])
    assert {key for key, row in stored.items() if due_for_stream_check(row.measurement)} == taken
    # A file changed since its result is not taken (its result is about other bytes).
    with files[1].open("ab") as stream:
        stream.write(b"\0" * 10)
    service.scan(selected_files=[files[1]])
    assert service.audit_decodes(mode="stream_only", count_only=True)["selected"] == 1
    # Nor a row an earlier release stored without ffmpeg.
    _old_row(service, files[0])
    assert service.audit_decodes(mode="stream_only", count_only=True)["selected"] == 0


# -- what it records -------------------------------------------------------------------------------


def test_it_records_the_stream_check_beside_the_decode_result(walked: Any) -> None:
    service, _music, files = walked
    before = {path: _row(service, path) for path in files}
    result = service.audit_decodes(mode="stream_only", workers=1)
    assert result["mode"] == "stream_only" and result["status"] == "completed"
    assert result["processed"] == result["stored"] == 3
    assert result["by_status"] == {"checked": 3} and result["glitches"] == 0
    # The walk reads the audio, not the tags before it.
    assert 0 < result["bytes_read"] <= sum(path.stat().st_size for path in files)
    for path in files:
        after = _row(service, path)
        old = before[path]
        assert (after.version, after.verified_at, after.status) == (
            EARLIER_VERSION,
            old.verified_at,
            "verified",
        )
        assert after.measurement.stream_state == "checked" and after.measurement.stream_frames
        assert after.measurement.stream_breaks == 0
        # The decode's own measurement is what it was.
        assert after.measurement.decoded_seconds == old.measurement.decoded_seconds
        assert after.measurement.decode_errors == old.measurement.decode_errors
        assert not due_again(after.version, after.measurement)
    summary = _store(service).summary()
    assert (summary["verified_current"], summary["not_fully_checked"]) == (3, 0)
    assert summary["glitch_check"] == {"mp3": 3, "checked": 3}
    assert health_decode(service.session_factory).checked is True
    # Nothing left for it, and nothing for the decode either.
    assert service.audit_decodes(mode="stream_only", count_only=True)["selected"] == 0
    assert service.audit_decodes(count_only=True)["selected"] == 0
    assert result_text(result) == (
        "Checked 3 MP3s for glitches without decoding them; none plays with glitches. "
        "No file changed."
    )


@pytest.mark.parametrize(
    ("decoded", "expected"),
    [
        ({}, "attention"),
        ({"dropouts": 1}, "attention"),
        ({"decode_errors": 900}, "damaged"),
    ],
    ids=["verified", "worth a look", "damaged"],
)
def test_glitches_are_added_and_the_decode_verdict_stays(
    walked: Any, monkeypatch: pytest.MonkeyPatch, decoded: dict[str, Any], expected: str
) -> None:
    service, _music, files = walked
    path = files[0]
    _store(service).put_many([_earlier(path, **decoded)])
    before = _row(service, path)
    breaks = StreamContinuity(
        frames=4_600, breaks=40, break_seconds=(2.6, 4.0, 4.7), segments=1, state="checked"
    )
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walks({path.name: breaks}))
    result = service.audit_decodes(mode="stream_only", paths=[path], workers=1)
    assert result["glitches"] == 1 and result["stored"] == 1
    after = _row(service, path)
    assert after.status == expected
    codes = [finding.code for finding in after.judgement.findings]
    assert GLITCH_CODE in codes
    # Every finding of the decode is still there, word for word.
    decode_findings = [f for f in after.judgement.findings if f.code != GLITCH_CODE]
    assert decode_findings == list(before.judgement.findings)
    assert result_text(result).startswith(
        "Checked 1 MP3 for glitches without decoding it; 1 plays with glitches."
    )


def test_it_never_makes_damage_and_checksums_are_not_studied(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty checksums would excuse CRC errors only after a whole decode: the pass keeps them."""

    service, _music, files = walked
    found = StreamContinuity(
        frames=9_000, crc_frames=9_000, crc_placeholders=9_000, segments=1, state="checked"
    )
    monkeypatch.setattr(
        decode_verify_runs,
        "check_stream_detached",
        _walks({path.name: found for path in files}),
    )
    service.audit_decodes(mode="stream_only", workers=1)
    for path in files:
        row = _row(service, path)
        assert row.status == "verified" and row.measurement.crc_frames is None
        assert row.measurement.counted_errors == row.measurement.decode_errors


@pytest.mark.parametrize("state", ["partial", "too_large", "too_slow", "unwalkable"])
def test_a_stream_not_walked_whole_is_recorded_as_not_fully_checked(
    walked: Any, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    service, _music, files = walked
    found = StreamContinuity(frames=10 if state == "partial" else 0, segments=1, state=state)
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walks({files[0].name: found}))
    result = service.audit_decodes(mode="stream_only", paths=[files[0]], workers=1)
    assert result["by_status"] == {state: 1} and result["stored"] == 1
    row = _row(service, files[0])
    assert row.status == "verified" and row.measurement.stream_state == state
    assert row.judgement.findings[0].severity == "note"
    # It, and the two MP3s not walked yet.
    assert _store(service).summary()["not_fully_checked"] == 3
    # Recorded, so not walked again by the pass; a full check would decode it again.
    assert service.audit_decodes(mode="stream_only", count_only=True)["selected"] == 2


# -- what it does not record -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "reason", ["unavailable", "changed_since_scan", "changed_during_check", "unreadable"]
)
def test_a_file_that_was_not_read_as_scanned_is_not_recorded(
    walked: Any, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    service, _music, files = walked
    before = _row(service, files[0])

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        return path, None, 0, reason

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    result = service.audit_decodes(mode="stream_only", paths=[files[0]], workers=1)
    assert result["stored"] == 0 and result["by_status"] == {reason: 1}
    assert _row(service, files[0]) == before
    assert service.audit_decodes(mode="stream_only", count_only=True)["selected"] == 3


def test_the_real_check_says_why_it_read_nothing(tmp_path: Path) -> None:
    path = _track(tmp_path / "a.mp3", title="A", number=1)
    info = path.stat()
    _p, found, read, reason = decode_verify.check_stream_detached(
        str(path), info.st_size, info.st_mtime_ns
    )
    assert reason is None and found is not None and found.state == "checked"
    assert 0 < read <= info.st_size
    assert decode_verify.check_stream_detached(str(path), info.st_size + 1, info.st_mtime_ns)[
        3
    ] == ("changed_since_scan")
    assert decode_verify.check_stream_detached(str(tmp_path / "gone.mp3"), 1, 1)[3] == (
        "unavailable"
    )


def test_a_full_check_that_replaced_the_row_meanwhile_is_kept(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = walked
    path = files[0]
    newer = _entry(
        path,
        DecodeMeasurement(
            status="decoded", codec="mp3", decoded_seconds=4.0, stream_state="checked"
        ),
    )
    real = decode_verify.check_stream_detached

    def check(found_path: str, size: int, modified_time_ns: int) -> Any:
        _store(service).put_many([newer])  # a full check stored its result in the meantime
        return real(found_path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    result = service.audit_decodes(mode="stream_only", paths=[path], workers=1)
    assert result["stored"] == 0
    assert _row(service, path).version == VERIFY_VERSION


# -- the share -------------------------------------------------------------------------------------


def test_it_pauses_when_the_share_drops_and_tries_the_unread_file_first(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = walked
    paths = sorted(files)
    real = decode_verify.check_stream_detached
    gone: list[bool] = [False]

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        if path == str(paths[1]):
            gone[0] = True
        if gone[0]:
            return path, None, 0, "unreadable"
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: not gone[0])
    result = service.audit_decodes(mode="stream_only", workers=1)
    # The shared runner's outage contract: a run stored paused, resumed when the share answers.
    assert result["status"] == "paused" and result["paused"] is True
    assert result["stop_reason"] == "source_unreachable"
    assert result["unreachable"] == {"roots": [paths[1].anchor]}
    # The file the outage left unread is not done: it is not counted, and Continue tries it first.
    assert result["stored"] == 1 and result["processed"] == 1
    assert result["retry_on_continue"] == 1 and result["not_processed"] == 2
    assert result["attempted_through"] == verification_key(paths[0])
    assert result["by_status"] == {"checked": 1} and result["failures"] == []
    assert _row(service, paths[0]).measurement.stream_state == "checked"
    assert _row(service, paths[1]).measurement.stream_state is None
    said = result_text(result)
    assert said.startswith("Paused: the network share could not be reached. ")
    assert "1 MP3 was checked for glitches" in said
    # The share is back: Continue starts with the file the outage left unread.
    gone[0] = False
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", real)
    resumed = service.audit_decodes(
        mode="stream_only",
        workers=1,
        continuation=DecodeAuditContinuation(
            "2000-01-01T00:00:00+00:00", result["processed"], result["attempted_through"]
        ),
    )
    assert resumed["status"] == "completed" and resumed["stored"] == 2
    assert {_row(service, path).measurement.stream_state for path in files} == {"checked"}


def test_a_tracked_run_the_share_paused_offers_continue(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = walked
    real = decode_verify.check_stream_detached
    gone: list[bool] = [True]

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        if gone[0]:
            return path, None, 0, "unreadable"
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: not gone[0])
    run = service.submit_operation_run(
        "library.decode_verify.audit", {"mode": "stream_only", "workers": 1}
    )
    held = service.get_operation_run(run["run_id"], wait_seconds=10)
    assert held["status"] == "paused" and held["controls"]["continue"]
    assert held["stop_reason"] == "source_unreachable"
    gone[0] = False
    resumed = service.resume_operation_run(run["run_id"])
    finished = service.get_operation_run(resumed["run_id"], wait_seconds=10)
    assert finished["status"] == "completed"
    assert {_row(service, path).measurement.stream_state for path in files} == {"checked"}


def test_eight_unreadable_files_in_a_row_pause_it_and_continue_reads_them_again(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, files = walked
    extra = [
        _track(music / "Other" / f"Extra {n}.mp3", title=f"Extra {n}", number=n)
        for n in range(4, 11)
    ]
    service.scan(selected_files=extra)
    _store(service).put_many([_earlier(path) for path in extra])
    ordered = sorted([*files, *extra])
    real = decode_verify.check_stream_detached

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        if path == str(ordered[0]):
            return real(path, size, modified_time_ns)
        return path, None, 0, "unreadable"

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: True)
    result = service.audit_decodes(mode="stream_only", workers=1)
    # The share answers, so no automatic resume (it would read the same files again and again):
    # paused for Continue. Review T1008k: the files not read are not done, and Continue reads
    # them again (each a few times at most: their tries go with the run).
    assert result["paused"] is True and result["stop_reason"] == "share_unavailable"
    assert "unreachable" not in result and result["retry_on_continue"] == 0
    assert (result["processed"], result["stored"], result["not_processed"]) == (1, 1, 9)
    assert result["attempted_through"] == verification_key(ordered[8])
    assert result["unread"] == {verification_key(path): 1 for path in ordered[1:9]}
    assert result["skipped"] == []


def test_one_unreadable_file_on_a_reachable_share_does_not_stop_the_others(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = walked
    real = decode_verify.check_stream_detached

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        if path == str(files[0]):
            return path, None, 0, "unreadable"
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    result = service.audit_decodes(mode="stream_only", workers=1)
    # Review T1008l: the others are walked; the run then pauses so Continue reads it again.
    assert result["stored"] == 2 and result["by_status"] == {"checked": 2, "unreadable": 1}
    assert result["status"] == "paused" and result["stop_reason"] == "read_again"


# -- workers ---------------------------------------------------------------------------------------


def test_workers_default_to_two_and_follow_the_share_lanes(walked: Any) -> None:
    service, _music, _files = walked
    assert service.audit_decodes(mode="stream_only", count_only=True)["workers"] == 2
    assert service.audit_decodes(mode="stream_only", count_only=True, workers=4)["workers"] == 4
    service.update_settings({"nas_read_lanes": 1})
    assert service.audit_decodes(mode="stream_only", count_only=True, workers=4)["workers"] == 1
    for wrong in (0, 9):
        with pytest.raises(ValueError, match="workers"):
            service.audit_decodes(mode="stream_only", workers=wrong)
    with pytest.raises(ValueError, match="workers"):
        service.audit_decodes(mode="missing", workers=2)


def test_two_worker_processes_record_the_same(walked: Any) -> None:
    service, _music, files = walked
    result = service.audit_decodes(mode="stream_only", workers=2)
    assert result["stored"] == 3 and result["worker_processes"] == 2
    assert {_row(service, path).measurement.stream_state for path in files} == {"checked"}


def test_the_operation_takes_the_mode_and_workers(walked: Any) -> None:
    service, _music, _files = walked
    counted = service.invoke(
        "library.decode_verify.audit", {"mode": "stream_only", "workers": 3, "count_only": True}
    )
    assert counted["selected"] == 3 and counted["workers"] == 3


def test_a_stored_document_says_when_the_stream_was_checked(walked: Any) -> None:
    service, _music, files = walked
    service.audit_decodes(mode="stream_only", paths=[files[0]], workers=1)
    with service.session_factory() as session:
        document = session.execute(
            text(
                "SELECT measurement_document FROM decode_verifications WHERE normalized_path = :k"
            ),
            {"k": verification_key(files[0])},
        ).scalar_one()
    stored = json.loads(document)
    assert stored["stream_state"] == "checked" and stored["stream_checked_by"] == "stream_pass"
    assert stored["version"] == EARLIER_VERSION


# -- the weekly deep check-up ----------------------------------------------------------------------


def test_the_deep_check_up_runs_it_after_the_decode(walked: Any) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files = walked
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    assert [item["tool"] for item in result["items"]] == ["decode_verify"]
    assert result["checkpoint"]["scope"]["decode_verify"] == 3
    assert result["checkpoint"]["done"]["decode_verify"] == 3
    assert {_row(service, path).measurement.stream_state for path in files} == {"checked"}
    again = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    assert again["checkpoint"]["scope"]["decode_verify"] == 0


def test_a_cancelled_deep_check_up_keeps_what_the_pass_did(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files = walked
    service.update_settings({"nas_read_lanes": 1})  # in this process, where the test sees it
    real = decode_verify.check_stream_detached
    seen: list[str] = []

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        seen.append(path)
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    result = run_deep_checkup(
        service, service._settings(), checks=["decode_verify"], is_cancelled=lambda: bool(seen)
    )
    assert result["cancelled"] and result["checkpoint"]["done"]["decode_verify"] == 1
    resumed = run_deep_checkup(
        service, service._settings(), checks=["decode_verify"], previous_result=result
    )
    assert not resumed["cancelled"]
    assert {_row(service, path).measurement.stream_state for path in files} == {"checked"}


def test_a_share_drop_in_the_deep_check_up_keeps_what_the_pass_did(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files = walked
    service.update_settings({"nas_read_lanes": 1})  # in this process, where the test sees it
    paths = sorted(files)
    real = decode_verify.check_stream_detached
    gone: list[bool] = [False]

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        if path == str(paths[1]):
            gone[0] = True
        if gone[0]:
            return path, None, 0, "unreadable"
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: not gone[0])
    progress: list[tuple[int, int, str]] = []
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=["decode_verify"],
        progress=lambda *update: progress.append(update),
    )
    item = result["items"][0]
    assert item["status"] == "unavailable" and item["found"] is None
    assert item["summary"] == (
        "Full decode check stopped: the network share could not be reached. What it checked is "
        "kept, and the next check-up goes on with the rest."
    )
    assert _row(service, paths[0]).measurement.stream_state == "checked"
    # The count stays at what was done (1 of 3), not filled to the end.
    assert result["checkpoint"]["done"]["decode_verify"] == 1
    assert progress[-1][:2] == (1, 3)
    # The share is back: the next check-up takes the two left.
    gone[0] = False
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", real)
    again = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    assert again["checkpoint"]["scope"]["decode_verify"] == 2
    assert {_row(service, path).measurement.stream_state for path in files} == {"checked"}


def test_the_deep_check_up_counts_a_file_both_steps_take_once(library: Any) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files, decoder = library
    warned, quiet, missing = files
    # Warned: the decode takes it again (and walks it); quiet: the walk alone; missing: no result.
    _store(service).put_many(
        [_earlier(warned, decode_warnings=RECHECK_MIN_WARNINGS), _earlier(quiet)]
    )
    service.update_settings({"nas_read_lanes": 1})
    progress: list[tuple[int, int, str]] = []
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=["decode_verify"],
        progress=lambda *update: progress.append(update),
    )
    assert sorted(decoder.calls) == sorted([str(warned), str(missing)])
    assert {_row(service, path).measurement.stream_state for path in files} == {"checked"}
    assert result["checkpoint"]["scope"] == {"decode_verify": 3}
    assert result["checkpoint"]["done"] == {"decode_verify": 3}
    assert {total for _done, total, _line in progress} == {3}
    # Both steps say "of 3" in the stage's line.
    details = [line for _done, _total, line in progress if " of " in line]
    assert details and all(line.endswith(" of 3") for line in details), details


# -- information only ------------------------------------------------------------------------------


def test_what_it_finds_holds_nothing_and_changes_no_file(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.decode_damage import current_damage, held_keys

    service, _music, files = walked
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in files}
    breaks = StreamContinuity(
        frames=4_600, breaks=40, break_seconds=(2.6, 4.0, 4.7), segments=1, state="checked"
    )
    monkeypatch.setattr(
        decode_verify_runs, "check_stream_detached", _walks({path.name: breaks for path in files})
    )
    result = service.audit_decodes(mode="stream_only", workers=1)
    assert result["glitches"] == 3
    # Plays with glitches is information: nothing is held for Approve All or Full Auto, nothing
    # is damage, and no file is written, moved or removed.
    assert held_keys(service.session_factory, service._settings()) == frozenset()
    for path in files:
        info = path.stat()
        assert current_damage(service.session_factory, path, info.st_size, info.st_mtime_ns) is None
        assert (path.read_bytes(), info.st_mtime_ns) == before[path]
    listed = service.invoke("library.inventory.list", {"pipeline": "decode_glitches"})["items"]
    assert len(listed) == 3


def test_a_write_of_the_file_it_reads_is_never_held_back(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = walked
    admitted: list[str] = []
    real = decode_verify.check_stream_detached

    def check(path: str, size: int, modified_time_ns: int) -> Any:
        # While the pass has this file's chunk in the research lane, a write of it starts at once.
        activity = service.activity.begin(
            "library.full_auto.execute", transport="test", arguments={"paths": [path]}
        )
        admitted.append(path)
        service.activity.end(activity)
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", check)
    result = service.audit_decodes(mode="stream_only", workers=1)
    assert result["stored"] == 3 and sorted(admitted) == sorted(str(path) for path in files)


# -- only the stream check is merged ---------------------------------------------------------------


@pytest.mark.parametrize("count_only", [True, False], ids=["count", "run"])
def test_it_never_judges_another_file_again(walked: Any, count_only: bool) -> None:
    from beatneat.application.decode_damage import held_keys

    service, _music, files = walked
    selected, other = files[:2]
    _store(service).put_many([_earlier(other, decode_errors=1)])
    service.update_settings({"decode_verify_sensitivity": "strict"})
    before = _row(service, other)
    assert before.status == "attention" and before.rules == "standard"
    service.audit_decodes(mode="stream_only", paths=[selected], workers=1, count_only=count_only)
    after = _row(service, other)
    assert (after.status, after.rules, after.judgement) == (
        before.status,
        before.rules,
        before.judgement,
    )
    assert held_keys(service.session_factory, service._settings()) == frozenset()


def test_the_walked_file_keeps_its_stored_judgement(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Words of an older release: only the stream's findings join. (Review T1008h: while its
    sensitivity is the chosen one; another chosen since, its decode is judged again under the
    chosen one first, see the test of the glitch check alone and a decode of other rules.)"""

    from beatneat.application.decode_damage import held_keys

    service, _music, files = walked
    path = files[0]
    _store(service).put_many([_earlier(path, decode_errors=1)])
    older = [{"code": "decoder_errors", "severity": "attention", "text": "1 error (older words)"}]
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE decode_verifications SET findings_document = :f WHERE normalized_path = :k"
            ),
            {"f": json.dumps(older), "k": verification_key(path)},
        )
    before = _row(service, path)
    breaks = StreamContinuity(
        frames=4_600, breaks=40, break_seconds=(2.6, 4.0, 4.7), segments=1, state="checked"
    )
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walks({path.name: breaks}))
    result = service.audit_decodes(mode="stream_only", paths=[path], workers=1)
    after = _row(service, path)
    assert result["stored"] == 1 and after.measurement.stream_state == "checked"
    assert (after.status, after.rules) == ("attention", "standard")
    assert after.judgement.findings[:1] == before.judgement.findings
    assert [finding.code for finding in after.judgement.findings] == ["decoder_errors", GLITCH_CODE]
    assert held_keys(service.session_factory, service._settings()) == frozenset()


def test_counting_a_full_check_writes_nothing(walked: Any) -> None:
    service, _music, files = walked
    _store(service).put_many([_earlier(files[0], decode_errors=1)])
    service.update_settings({"decode_verify_sensitivity": "strict"})
    before = _row(service, files[0])
    counted = service.audit_decodes(count_only=True)
    assert counted["read_only"] and counted["rejudged"] == 0
    after = _row(service, files[0])
    assert (after.status, after.rules) == (before.status, before.rules)


# -- one file from the open to the end of the read -------------------------------------------------


def test_a_file_put_at_the_name_before_the_open_is_not_walked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _track(tmp_path / "Track.mp3", title="Track", number=1)
    info = path.stat()
    stand_in = tmp_path / "Other.mp3"
    stand_in.write_bytes(b"Z" * info.st_size)
    os.utime(stand_in, ns=(info.st_atime_ns, info.st_mtime_ns))
    aside = tmp_path / "Original.mp3"
    walked: list[str] = []
    real_open = open

    @contextmanager
    def swapped_open(name: str, *args: Any, **kwargs: Any) -> Any:
        path.rename(aside)
        stand_in.rename(path)
        try:
            with real_open(name, *args, **kwargs) as stream:
                yield stream
        finally:
            path.rename(stand_in)
            aside.rename(path)

    monkeypatch.setattr(decode_verify, "open", swapped_open, raising=False)
    monkeypatch.setattr(
        decode_verify, "walk_stream", lambda *_a: walked.append("walked") or StreamContinuity()
    )
    _p, found, read, reason = decode_verify.check_stream_detached(
        str(path), info.st_size, info.st_mtime_ns
    )
    assert (found, read, reason, walked) == (None, 0, "changed_since_scan", [])


def test_a_file_put_at_the_name_after_the_read_gives_no_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _track(tmp_path / "Track.mp3", title="Track", number=1)
    info = path.stat()
    stand_in = tmp_path / "Other.mp3"
    stand_in.write_bytes(b"Z" * info.st_size)
    os.utime(stand_in, ns=(info.st_atime_ns, info.st_mtime_ns))
    aside = tmp_path / "Original.mp3"
    real = decode_verify._name_state
    looks: list[int] = []

    def name_state(name: str) -> Any:
        looks.append(1)
        if len(looks) == 2:  # after the read: the stand-in holds the name (same size and time)
            path.rename(aside)
            stand_in.rename(path)
            try:
                return real(name)
            finally:
                path.rename(stand_in)
                aside.rename(path)
        return real(name)

    monkeypatch.setattr(decode_verify, "_name_state", name_state)
    _p, found, read, reason = decode_verify.check_stream_detached(
        str(path), info.st_size, info.st_mtime_ns
    )
    assert found is None and read > 0 and reason == "changed_during_check"
    assert len(looks) == 2


def test_only_a_plain_file_is_walked(tmp_path: Path) -> None:
    folder = tmp_path / "Folder.mp3"
    folder.mkdir()
    assert decode_verify.check_stream_detached(str(folder), 0, 0)[1:] == (
        None,
        0,
        "not_a_plain_file",
    )


# -- reading findings writes nothing (review T1008f) -----------------------------------------------


def test_reading_findings_judges_under_the_new_sensitivity_without_saving(walked: Any) -> None:
    from beatneat.application.decode_damage import held_keys

    service, _music, files = walked
    path = files[0]
    _store(service).put_many([_earlier(path, decode_errors=1)])
    service.update_settings({"decode_verify_sensitivity": "strict"})
    before = _row(service, path)
    found = service.decode_findings(statuses=["damaged", "undecodable", "attention"])
    # Shown as Strict judges it ...
    assert found["rejudged"] == 1
    assert [(item["path"], item["status"]) for item in found["items"]] == [(str(path), "damaged")]
    assert found["summary"]["by_status"].get("damaged") == 1
    assert "attention" not in found["summary"]["by_status"]
    assert found["summary"]["damaged"] == 1
    # ... and nothing saved: no new verdict, no hold.
    after = _row(service, path)
    assert (after.status, after.rules, after.judgement) == (
        before.status,
        before.rules,
        before.judgement,
    )
    assert held_keys(service.session_factory, service._settings()) == frozenset()
    attention = service.decode_findings(statuses=["attention"])
    assert attention["items"] == [] and attention["total"] == 0


# -- a judgement made again beside the stream check (review T1008f) --------------------------------


def test_judging_again_keeps_a_glitch_finding_saved_meanwhile(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import decode_verify_repository

    service, _music, files = walked
    path = files[0]
    store = _store(service)
    store.put_many([_earlier(path, decode_errors=1)])
    service.update_settings({"decode_verify_sensitivity": "strict"})
    breaks = StreamContinuity(
        frames=4_600, breaks=40, break_seconds=(2.6, 4.0, 4.7), segments=1, state="checked"
    )
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walks({path.name: breaks}))
    real = decode_verify_repository.verdict
    walked_once: list[bool] = []

    def verdict_then_walk(*arguments: Any, **options: Any) -> Any:
        judged = real(*arguments, **options)
        if not walked_once:  # after the read of the old measurement, before the write
            walked_once.append(True)
            # Review T1008h: the stream check alone saves beside a verdict of the chosen rules:
            # Standard is chosen while it walks, then Strict again.
            service.update_settings({"decode_verify_sensitivity": "standard"})
            walked_now = service.audit_decodes(mode="stream_only", paths=[path], workers=1)
            assert walked_now["stored"] == 1
            service.update_settings({"decode_verify_sensitivity": "strict"})
        return judged

    monkeypatch.setattr(decode_verify_repository, "verdict", verdict_then_walk)
    assert store.rejudge("strict") == 1
    row = _row(service, path)
    assert row.measurement.stream_state == "checked" and row.measurement.glitches
    assert (row.status, row.rules) == ("damaged", "strict")
    assert [finding.code for finding in row.judgement.findings] == ["decoder_errors", GLITCH_CODE]


def test_judging_again_leaves_a_result_a_full_check_saved_meanwhile(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import decode_verify_repository

    service, _music, files = walked
    path = files[0]
    store = _store(service)
    store.put_many([_earlier(path, decode_errors=1)])
    newer = _entry(
        path,
        DecodeMeasurement(
            status="decoded", codec="mp3", decoded_seconds=4.0, stream_state="checked"
        ),
    )
    service.update_settings({"decode_verify_sensitivity": "strict"})
    real = decode_verify_repository.verdict
    saved: list[bool] = []

    def verdict_then_save(*arguments: Any, **options: Any) -> Any:
        judged = real(*arguments, **options)
        if not saved:
            saved.append(True)
            # Review T1008j: a full check carries what it saw before it read the file.
            seen = store.observe([verification_key(path)])[verification_key(path)]
            decode_verify_runs._put_judged(
                store, [replace(newer, observed=seen)], newer.rules, lambda: False
            )
        return judged

    monkeypatch.setattr(decode_verify_repository, "verdict", verdict_then_save)
    assert store.rejudge("strict") == 0
    row = _row(service, path)
    assert (row.version, row.status, row.measurement.stream_state) == (
        VERIFY_VERSION,
        "verified",
        "checked",
    )


# -- the deep check-up's distinct files (review T1008f) --------------------------------------------


def test_a_failed_decode_does_not_take_another_files_turn_in_the_deep_check_up(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files, decoder = library
    warned, quiet, missing = files
    _store(service).put_many(
        [_earlier(warned, decode_warnings=RECHECK_MIN_WARNINGS), _earlier(quiet)]
    )
    service.update_settings({"nas_read_lanes": 1})

    def decode(path: str, *arguments: Any, **options: Any) -> Any:
        if Path(path) == warned:
            return path, None, None, "synthetic transient decoder error"
        return decoder(path, *arguments, **options)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    progress: list[tuple[int, int, str]] = []
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=["decode_verify"],
        progress=lambda *update: progress.append(update),
    )
    assert result["checkpoint"]["scope"] == {"decode_verify": 3}
    # The quiet MP3 gets its turn; the warned one, whose decode failed, is walked besides
    # (it was counted once, in the decode).
    assert _row(service, quiet).measurement.stream_state == "checked"
    assert _row(service, warned).measurement.stream_state == "checked"
    assert _row(service, missing).measurement.stream_state == "checked"
    assert all(done <= total == 3 for done, total, _line in progress)


# -- the share gone after the read (review T1008f) -------------------------------------------------


def test_a_share_gone_after_the_read_pauses_and_tries_the_file_again(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = walked
    path = sorted(files)[0]
    read: list[bool] = []
    real_name = decode_verify._name_state
    real_walk = decode_verify.walk_stream

    def name_state(name: str) -> Any:
        return None if read else real_name(name)

    def walk(stream: Any, size: int) -> Any:
        found = real_walk(stream, size)
        read.append(True)
        return found

    monkeypatch.setattr(decode_verify, "_name_state", name_state)
    monkeypatch.setattr(decode_verify, "walk_stream", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: not read)
    # The check itself: nothing to record, the name answers nothing.
    info = path.stat()
    reason = decode_verify.check_stream_detached(str(path), info.st_size, info.st_mtime_ns)[3]
    assert reason == "unavailable"
    read.clear()
    result = service.audit_decodes(mode="stream_only", paths=[path], workers=1)
    assert (result["status"], result["stop_reason"]) == ("paused", "source_unreachable")
    assert result["retry_on_continue"] == 1 and result["stored"] == 0
    assert _row(service, path).measurement.stream_state is None


# -- review T1008g: a judgement made again saves only what it read ---------------------------------


def test_each_findings_item_names_the_sensitivity_of_its_verdict(walked: Any) -> None:
    service, _music, files = walked
    path = files[0]
    _store(service).put_many([_earlier(path, decode_errors=1)])
    service.update_settings({"decode_verify_sensitivity": "strict"})
    found = service.decode_findings()
    item = found["items"][0]
    assert found["sensitivity"] == "strict" and item["status"] == "damaged"
    assert (item["sensitivity"], item["saved_sensitivity"]) == ("strict", "standard")
    assert _row(service, path).rules == "standard"


def test_findings_read_one_snapshot_and_count_a_concurrent_save_once(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    store = _store(service)
    store.put_many([_earlier(path, decode_errors=1)])
    service.update_settings({"decode_verify_sensitivity": "strict"})
    fetch = DecodeVerifyStore.judged_page

    def page_after_save(self: DecodeVerifyStore, *arguments: Any, **options: Any) -> Any:
        assert store.rejudge("strict") == 1  # a run saves Strict between the reads
        return fetch(self, *arguments, **options)

    monkeypatch.setattr(DecodeVerifyStore, "judged_page", page_after_save)
    found = service.decode_findings()
    assert (found["count"], found["total"], found["summary"]["by_status"]) == (
        1,
        1,
        {"damaged": 1},
    )


def test_judging_again_keeps_a_header_correction_saved_meanwhile(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.decode_damage import held_keys
    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files = walked
    path = files[0]
    store = _store(service)
    first = _earlier(path, header_seconds=120.0, decoded_seconds=117.0)
    corrected = replace(
        first, header_wrong=True, judgement=verdict(first.measurement, header_wrong=True)
    )
    assert verdict(first.measurement, "strict").verdict == "damaged"
    assert verdict(first.measurement, "strict", header_wrong=True).verdict == "attention"
    store.put_many([first])
    service.update_settings({"decode_verify_sensitivity": "strict"})

    saved: list[int] = []

    def judge_after_a_full_check(*arguments: Any, **options: Any) -> Any:
        if not saved:  # a full check saves the header finding meanwhile (under Strict, T1008h)
            # Review T1008j: it carries what it saw before it read the file.
            seen = store.observe([verification_key(path)])[verification_key(path)]
            fresh = replace(corrected, observed=seen)
            saved.append(
                len(decode_verify_runs._put_judged(store, [fresh], "standard", lambda: False)[0])
            )
        return verdict(*arguments, **options)

    with monkeypatch.context() as patch:
        patch.setattr(decode_verify_repository, "verdict", judge_after_a_full_check)
        assert store.rejudge("strict") == 0
    assert saved == [1] and store.rejudge("strict") == 0
    row = _row(service, path)
    assert (row.header_wrong, row.status, row.rules) == (True, "attention", "strict")
    assert held_keys(service.session_factory, service._settings()) == frozenset()


@pytest.mark.parametrize(
    ("started", "latest", "status", "held"),
    [("strict", "lenient", "attention", False), ("lenient", "strict", "damaged", True)],
)
def test_judging_again_never_replaces_a_newer_sensitivity(
    walked: Any,
    monkeypatch: pytest.MonkeyPatch,
    started: str,
    latest: str,
    status: str,
    held: bool,
) -> None:
    from beatneat.application.decode_damage import held_keys
    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files = walked
    path = files[0]
    store = _store(service)
    store.put_many([_earlier(path, decode_errors=1)])
    service.update_settings({"nas_read_lanes": 1, "decode_verify_sensitivity": started})
    interposed: list[bool] = []

    def judge_after_another_run(*arguments: Any, **options: Any) -> Any:
        if not interposed:
            interposed.append(True)
            service.update_settings({"decode_verify_sensitivity": latest})
            assert store.rejudge(latest) == 1
            walked_now = service.audit_decodes(mode="stream_only", paths=[path], workers=1)
            assert walked_now["stored"] == 1
        return verdict(*arguments, **options)

    monkeypatch.setattr(decode_verify_repository, "verdict", judge_after_another_run)
    # Review T1008h: the judgement made again under a sensitivity no longer chosen saves nothing.
    with pytest.raises(SensitivityChanged) as stopped:
        store.rejudge(started)
    assert (stopped.value.active, stopped.value.saved) == (latest, 0)
    row = _row(service, path)
    assert row.measurement.stream_state == "checked"
    assert (row.rules, row.status) == (latest, status)
    assert bool(held_keys(service.session_factory, service._settings())) is held


# -- review T1008g: the deep check-up walks the failed MP3s it counted -----------------------------


def _three_warned_and_a_flac(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, list[Path], Path]:
    from beatneat.audio.synthetic_media import flac_bytes

    service, music, files, decoder = library
    flac = music / "Elsewhere" / "A lossless track.flac"
    flac.parent.mkdir()
    flac.write_bytes(flac_bytes(comments={"TITLE": "Lossless track"}, seconds=2.0))
    service.scan(selected_files=[flac])
    _store(service).put_many([_earlier(path, decode_warnings=1) for path in files])
    service.update_settings({"nas_read_lanes": 1})

    def decode(path: str, *arguments: Any, **options: Any) -> Any:
        if Path(path) in files:
            return path, None, None, "synthetic decode interrupted"
        if Path(path) == flac:
            info = flac.stat()
            measured = DecodeMeasurement(
                status="decoded", codec="flac", header_seconds=2.0, decoded_seconds=2.0
            )
            return path, measured.document(), (info.st_size, info.st_mtime_ns), None
        return decoder(path, *arguments, **options)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    return service, files, flac


def test_the_deep_check_up_walks_failed_mp3s_when_the_decode_took_the_whole_count(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, mp3s, flac = _three_warned_and_a_flac(library, monkeypatch)
    progress: list[tuple[int, int, str]] = []
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=["decode_verify"],
        progress=lambda *update: progress.append(update),
    )
    assert _row(service, flac).measurement.codec == "flac"
    assert result["checkpoint"]["scope"] == {"decode_verify": 4}
    assert progress[-1][:2] == (4, 4)
    assert [_row(service, path).measurement.stream_state for path in mp3s] == ["checked"] * 3


def test_the_deep_check_up_walks_only_the_failed_mp3s_its_count_reached(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import _decode_then_glitch_check

    service, mp3s, _flac = _three_warned_and_a_flac(library, monkeypatch)
    walked: list[Path] = []
    real = decode_verify.check_stream_detached

    def record(path: str, size: int, modified_time_ns: int) -> Any:
        walked.append(Path(path))
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", record)
    # The FLAC sorts first; of the three warned MP3s only the next one fits a count of two.
    result = _decode_then_glitch_check(service)(limit=2)
    assert result["processed"] == 2
    assert walked == sorted(mp3s, key=verification_key)[:1]


# -- review T1008h: a saved verdict is judged under the sensitivity chosen when it is saved -------


def test_a_verdict_judged_under_another_sensitivity_is_never_saved(walked: Any) -> None:
    service, _music, files = walked
    path = files[0]
    store = _store(service)
    before = _row(service, path)
    service.update_settings({"decode_verify_sensitivity": "strict"})
    with pytest.raises(SensitivityChanged) as refused:
        store.put_many([_earlier(path, decode_errors=1)])  # judged under Standard
    assert refused.value.active == "strict"
    assert _row(service, path) == before
    # A judgement made again under a sensitivity no longer chosen saves nothing either.
    service.update_settings({"decode_verify_sensitivity": "standard"})
    store.put_many([_earlier(path, decode_errors=1)])
    service.update_settings({"decode_verify_sensitivity": "strict"})
    with pytest.raises(SensitivityChanged) as stopped:
        store.rejudge("lenient")
    assert (stopped.value.active, stopped.value.saved) == ("strict", 0)
    assert (_row(service, path).rules, _row(service, path).status) == ("standard", "attention")
    # Nor the glitch check alone's record of a verdict of other rules.
    walked_row = _row(service, path)
    found = decode_verify.with_stream_check(
        walked_row.measurement, StreamContinuity(frames=4_600, segments=1, state="checked")
    )
    stale = _entry(path, found)
    with pytest.raises(SensitivityChanged):
        store.put_stream_checks([stale], "2026-12-04T00:00:00Z")
    # Under the chosen rules, but beside findings judged under others: left as it is.
    assert store.put_stream_checks([replace(stale, rules="strict")], "2026-12-04T00:00:00Z") == 0
    assert _row(service, path) == walked_row


def test_an_older_verify_saves_nothing_after_a_newer_one_under_the_chosen_sensitivity(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008h (High, first case): a Lenient Verify reads the row; the owner chooses
    Standard again and a Verify finishes with nothing to judge; the Lenient one must not save
    Lenient Attention over the Standard damage, which keeps its hold."""

    from beatneat.application.decode_damage import held_keys
    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files, decoder = library
    path = files[0]
    key = verification_key(path)
    store = _store(service)
    before = _earlier(path, decode_errors=3)
    assert before.judgement.verdict == "damaged"
    store.put_many([before])
    service.update_settings({"decode_verify_sensitivity": "lenient"})
    later: list[dict[str, Any]] = []
    arguments = {"paths": [str(path)]}

    def verify_again_before_the_old_save(*values: Any, **options: Any) -> Any:
        if not later:
            service.update_settings({"decode_verify_sensitivity": "standard"})
            later.append(service.invoke("library.decode_verify.audit", arguments))
            assert later[0]["sensitivity"] == "standard"
            assert later[0]["selected"] == later[0]["rejudged"] == 0
            assert held_keys(service.session_factory, service._settings()) == {key}
        return verdict(*values, **options)

    with monkeypatch.context() as patch:
        patch.setattr(decode_verify_repository, "verdict", verify_again_before_the_old_save)
        older = service.invoke("library.decode_verify.audit", arguments)
    assert len(later) == 1 and not decoder.calls
    row = _row(service, path)
    assert (row.rules, row.status) == ("standard", "damaged")
    assert service.decode_findings()["items"][0]["status"] == "damaged"
    assert held_keys(service.session_factory, service._settings()) == {key}
    # The older run went on under the chosen sensitivity, with nothing left to judge.
    assert (older["sensitivity"], older["rejudged"]) == ("standard", 0)


def test_a_full_decode_saves_under_the_sensitivity_chosen_when_it_saves(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008h (High, second case): a Lenient full decode is reading the file when the owner
    chooses Strict and a Verify saves Strict Damaged with its hold; the decode's result is saved
    judged under Strict, so the hold stays."""

    from beatneat.application.decode_damage import held_keys

    service, _music, files, _decoder = library
    path = files[0]
    key = verification_key(path)
    _store(service).put_many([_earlier(path, decode_errors=1)])
    service.update_settings({"decode_verify_sensitivity": "lenient"})
    arguments = {"paths": [str(path)]}

    def verify_under_a_new_setting(name: str, **_options: Any) -> Any:
        assert Path(name) == path
        service.update_settings({"decode_verify_sensitivity": "strict"})
        newer = service.invoke("library.decode_verify.audit", arguments)
        assert (newer["selected"], newer["rejudged"]) == (0, 1)
        assert held_keys(service.session_factory, service._settings()) == {key}
        info = path.stat()
        measured = DecodeMeasurement(
            status="decoded",
            codec="mp3",
            decoded_seconds=120,
            decode_errors=1,
            stream_state="checked",
            stream_frames=4_600,
        )
        return name, measured.document(), (info.st_size, info.st_mtime_ns), None

    monkeypatch.setattr(decode_verify_runs, "verify_detached", verify_under_a_new_setting)
    report = service.invoke("library.decode_verify.audit", {**arguments, "mode": "all"})
    row = _row(service, path)
    assert (row.version, row.rules, row.status) == (VERIFY_VERSION, "strict", "damaged")
    assert service.decode_findings()["items"][0]["status"] == "damaged"
    assert held_keys(service.session_factory, service._settings()) == {key}
    assert (report["status"], report["stored"], report["sensitivity"]) == (
        "completed",
        1,
        "strict",
    )


def test_a_named_check_saves_and_reports_under_the_sensitivity_chosen_when_it_saves(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]

    def decode_while_strict_is_chosen(name: str, **_options: Any) -> Any:
        service.update_settings({"decode_verify_sensitivity": "strict"})
        info = path.stat()
        measured = DecodeMeasurement(
            status="decoded",
            codec="mp3",
            decoded_seconds=120,
            decode_errors=1,
            stream_state="checked",
            stream_frames=4_600,
        )
        return name, measured.document(), (info.st_size, info.st_mtime_ns), None

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_while_strict_is_chosen)
    checked = service.check_decodes([path])
    assert (checked["stored"], checked["sensitivity"]) == (1, "strict")
    item = checked["results"][0]
    assert (item["status"], item["sensitivity"]) == ("damaged", "strict")
    row = _row(service, path)
    assert (row.rules, row.status) == ("strict", "damaged")


def _save_original_decode(store: DecodeVerifyStore, path: Path) -> None:
    """Give the first decode a distinct time without sleeping between saves."""
    from unittest.mock import patch

    from beatneat.db import decode_verify_repository

    with patch.object(decode_verify_repository, "datetime", wraps=datetime) as clock:
        clock.now.return_value = datetime(2001, 1, 1, tzinfo=UTC)
        store.put_many([_earlier(path, decode_errors=1)])


def test_a_full_save_while_judging_again_is_saved_under_the_chosen_sensitivity(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008h: the T1008h control (a full save during a judgement made again) now saves
    under the chosen sensitivity at once; the judgement made again keeps it."""

    from beatneat.application.decode_damage import held_keys
    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files, _decoder = library
    path = files[0]
    store = _store(service)
    _save_original_decode(store, path)
    service.update_settings({"decode_verify_sensitivity": "strict"})
    saved_at = _row(service, path).verified_at
    refreshed = _earlier(path, decode_errors=1)  # a full check judged under Standard
    saved: list[int] = []

    def refresh_after_the_read(*values: Any, **options: Any) -> Any:
        if not saved:
            saved.append(
                len(
                    decode_verify_runs._put_judged(
                        store, [refreshed], refreshed.rules, lambda: False
                    )[0]
                )
            )
        return verdict(*values, **options)

    with monkeypatch.context() as patch:
        patch.setattr(decode_verify_repository, "verdict", refresh_after_the_read)
        assert store.rejudge("strict") == 0
    assert saved == [1]
    row = _row(service, path)
    assert row.verified_at != saved_at
    assert (row.rules, row.status) == ("strict", "damaged")
    assert health_decode(service.session_factory).damaged == 1
    assert held_keys(service.session_factory, service._settings()) == {verification_key(path)}
    assert store.rejudge("strict") == 0


def test_the_glitch_check_alone_leaves_a_decode_judged_under_other_rules_to_the_full_check(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008h: what the glitch check alone saves is judged under the chosen sensitivity,
    and it never judges a decode (nor makes or clears a hold): a decode with findings judged under
    other rules waits for the next run of the full check, which judges it again."""

    from beatneat.application.decode_damage import held_keys

    service, _music, files = walked
    flagged, quiet = sorted(files, key=verification_key)[:2]
    store = _store(service)
    store.put_many([_earlier(flagged, decode_errors=1)])
    assert _row(service, flagged).status == "attention"
    service.update_settings({"nas_read_lanes": 1, "decode_verify_sensitivity": "strict"})
    breaks = StreamContinuity(frames=4_600, breaks=40, segments=1, state="checked")
    walks = _walks({flagged.name: breaks, quiet.name: breaks})
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walks)
    counted = service.audit_decodes(mode="stream_only", paths=[flagged, quiet], count_only=True)
    assert (counted["selected"], counted["waiting_for_full_check"]) == (1, 1)
    result = service.audit_decodes(mode="stream_only", paths=[flagged, quiet], workers=1)
    assert (result["stored"], result["glitches"], result["waiting_for_full_check"]) == (1, 1, 1)
    assert "1 MP3 waits for the next Full decode check" in result_text(result)
    left = _row(service, flagged)
    assert (left.rules, left.status) == ("standard", "attention")
    assert left.measurement.stream_state is None
    assert held_keys(service.session_factory, service._settings()) == frozenset()
    # Nothing found by the decode is so under every sensitivity: glitches only, worth a look, and
    # saved under the chosen rules.
    other = _row(service, quiet)
    assert (other.rules, other.status) == ("strict", "attention")
    assert [finding.code for finding in other.judgement.findings] == [GLITCH_CODE]
    # The full check judges it again under Strict (its hold is its own), then the glitch check
    # alone takes it.
    assert service.audit_decodes(paths=[flagged])["rejudged"] == 1
    assert held_keys(service.session_factory, service._settings()) == {verification_key(flagged)}
    again = service.audit_decodes(mode="stream_only", paths=[flagged], workers=1)
    assert (again["stored"], again["waiting_for_full_check"]) == (1, 0)
    row = _row(service, flagged)
    assert (row.rules, row.status) == ("strict", "damaged")
    assert [finding.code for finding in row.judgement.findings] == ["decoder_errors", GLITCH_CODE]


def test_a_stream_check_after_the_sensitivity_changed_is_left_for_the_full_check(
    walked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.decode_damage import held_keys

    service, _music, files = walked
    path, quiet = sorted(files, key=verification_key)[:2]
    _store(service).put_many([_earlier(path, decode_errors=1)])
    service.update_settings({"nas_read_lanes": 1})
    real = decode_verify.check_stream_detached

    def walk_while_strict_is_chosen(name: str, size: int, modified_time_ns: int) -> Any:
        service.update_settings({"decode_verify_sensitivity": "strict"})
        return real(name, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk_while_strict_is_chosen)
    result = service.audit_decodes(mode="stream_only", paths=[path, quiet], workers=1)
    assert (result["stored"], result["waiting_for_full_check"]) == (1, 1)
    row = _row(service, path)
    assert (row.rules, row.status, row.measurement.stream_state) == ("standard", "attention", None)
    assert held_keys(service.session_factory, service._settings()) == frozenset()
    saved = _row(service, quiet)
    assert (saved.rules, saved.status, saved.measurement.stream_state) == (
        "strict",
        "verified",
        "checked",
    )


# -- review T1008h: the deep check-up counts an MP3 walked again only once walked -----------------


def test_an_outage_while_walking_failed_mp3s_again_keeps_them_to_do(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, mp3s, flac = _three_warned_and_a_flac(library, monkeypatch)
    walked: list[Path] = []

    def share_gone(path: str, *_values: Any) -> Any:
        walked.append(Path(path))
        return path, None, 0, "unreadable"

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", share_gone)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: False)
    progress: list[tuple[int, int, str]] = []
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=["decode_verify"],
        progress=lambda *update: progress.append(update),
    )
    assert walked == sorted(mp3s, key=verification_key)[:1]
    assert _row(service, flac).measurement.codec == "flac"
    assert all(_row(service, path).measurement.stream_state is None for path in mp3s)
    assert result["items"][0]["status"] == "unavailable"
    # Only the FLAC is done: the three MP3s still need their stream check.
    assert result["checkpoint"]["done"] == {"decode_verify": 1}
    assert progress[-1][:2] == (1, 4)


def test_a_continued_check_up_walks_only_the_failed_mp3s_of_its_remainder(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, mp3s, flac = _three_warned_and_a_flac(library, monkeypatch)
    ordered = sorted(mp3s, key=verification_key)
    walked: list[Path] = []
    real = decode_verify.check_stream_detached

    def record(path: str, size: int, modified_time_ns: int) -> Any:
        walked.append(Path(path))
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", record)
    key = "decode_verify"
    previous = {"checkpoint": {"scope": {key: 4}, "done": {key: 2}}, "items": []}
    progress: list[tuple[int, int, str]] = []
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=[key],
        previous_result=previous,
        progress=lambda *update: progress.append(update),
    )
    assert walked == ordered[:1]
    assert _row(service, flac).measurement.codec == "flac"
    assert [_row(service, path).measurement.stream_state for path in ordered] == [
        "checked",
        None,
        None,
    ]
    assert result["checkpoint"]["done"] == {key: 4}
    assert progress[0][:2] == (2, 4) and progress[-1][:2] == (4, 4)


# -- review T1008i: saves by identity, bounded retries, totals as saved, walks kept ---------------


def _choose(service: Any, sensitivity: str) -> None:
    service.update_settings({"decode_verify_sensitivity": sensitivity})


def _decoded(path: str, errors: int = 1) -> tuple[Any, ...]:
    """A completed decode of ``path`` as the worker returns it (the decoder is not run)."""

    info = Path(path).stat()
    measurement = DecodeMeasurement(
        status="decoded",
        codec="mp3",
        decoded_seconds=120,
        decode_errors=errors,
        stream_state="checked",
        stream_frames=4_600,
    )
    return path, measurement.document(), (info.st_size, info.st_mtime_ns), None


@pytest.mark.parametrize("operation", ["audit", "check"])
def test_a_retried_decode_reports_the_verdict_it_saved(
    library: Any, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    from beatneat.application.decode_damage import held_keys

    service, _music, files, _decoder = library
    chosen = files[0]
    calls: list[str] = []

    def read(path: str, **_options: Any) -> tuple[Any, ...]:
        calls.append(path)
        _choose(service, "strict")
        return _decoded(path)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", read)
    arguments = {"paths": [str(chosen)]}
    result = service.invoke(f"library.decode_verify.{operation}", arguments)
    saved = _row(service, chosen)
    assert calls == [str(chosen)]
    assert (saved.rules, saved.status, saved.measurement.decode_errors) == ("strict", "damaged", 1)
    assert held_keys(service.session_factory, service._settings()) == {verification_key(chosen)}
    assert (result["stored"], result["sensitivity"]) == (1, "strict")
    if operation == "audit":
        assert (result["by_status"], result["damaged_paths"]) == ({"damaged": 1}, [str(chosen)])
    else:
        item = result["results"][0]
        assert (item["status"], item["sensitivity"]) == ("damaged", "strict")
        assert item["findings"] == [finding.document() for finding in saved.judgement.findings]


def test_cancel_ends_a_judgement_made_again_while_the_setting_keeps_changing(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files, decoder = library
    path = files[0]
    _store(service).put_many([_earlier(path, decode_errors=3)])
    before = _row(service, path)
    _choose(service, "strict")
    flips: list[str] = []

    def change_the_setting(measurement: Any, rules: str, **options: Any) -> Any:
        flips.append(rules)
        if len(flips) <= 6:
            _choose(service, "lenient" if rules == "strict" else "strict")
        return verdict(measurement, rules, **options)

    monkeypatch.setattr(decode_verify_repository, "verdict", change_the_setting)
    result = service.audit_decodes(paths=[path], is_cancelled=lambda: bool(flips))
    assert not decoder.calls
    assert result["cancelled"] and result["status"] == "stopped" and flips == ["strict"]
    assert _row(service, path) == before


def test_judging_again_stops_after_a_few_setting_changes(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files, _decoder = library
    path = files[0]
    _store(service).put_many([_earlier(path, decode_errors=3)])
    before = _row(service, path)
    _choose(service, "strict")
    flips: list[str] = []

    def change_the_setting(measurement: Any, rules: str, **options: Any) -> Any:
        flips.append(rules)
        _choose(service, "lenient" if rules == "strict" else "strict")
        return verdict(measurement, rules, **options)

    monkeypatch.setattr(decode_verify_repository, "verdict", change_the_setting)
    result = service.audit_decodes(paths=[path])
    assert result["status"] == "completed"
    assert len(flips) == decode_verify_runs.MAX_SENSITIVITY_RETRIES + 1
    assert _row(service, path) == before


def test_a_decode_is_kept_through_several_setting_changes(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import decode_verify_repository

    service, _music, files, _decoder = library
    path = files[0]
    reads: list[str] = []
    rules: list[str] = []
    put_many = decode_verify_repository.DecodeVerifyStore.put_many

    def read(name: str, **_options: Any) -> tuple[Any, ...]:
        reads.append(name)
        return _decoded(name, errors=2)

    def change_then_save(store: Any, entries: Any) -> int:
        rules.append(entries[0].rules)
        if len(rules) <= 4:
            _choose(service, "strict" if entries[0].rules != "strict" else "standard")
        return put_many(store, entries)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", read)
    monkeypatch.setattr(decode_verify_repository.DecodeVerifyStore, "put_many", change_then_save)
    result = service.audit_decodes(paths=[path])
    saved = _row(service, path)
    assert reads == [str(path)]
    assert rules == ["standard", "strict", "standard", "strict", "standard"]
    assert (result["stored"], saved.rules, saved.measurement.decode_errors) == (1, "standard", 2)


def test_a_save_that_the_setting_keeps_refusing_is_given_up(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import decode_verify_repository

    service, _music, files, _decoder = library
    path = files[0]
    put_many = decode_verify_repository.DecodeVerifyStore.put_many
    tries: list[str] = []

    def change_then_save(store: Any, entries: Any) -> int:
        tries.append(entries[0].rules)
        _choose(service, "strict" if entries[0].rules != "strict" else "standard")
        return put_many(store, entries)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name))
    monkeypatch.setattr(decode_verify_repository.DecodeVerifyStore, "put_many", change_then_save)
    result = service.audit_decodes(paths=[path])
    assert len(tries) == decode_verify_runs.MAX_SENSITIVITY_RETRIES + 1
    assert (result["stored"], result["by_status"]) == (0, {"not_saved": 1})
    assert _row(service, path) is None


@pytest.mark.parametrize("all_wait", [True, False], ids=["all-wait", "mixed"])
def test_the_deep_check_up_walks_what_its_own_judgement_made_ready(
    library: Any, all_wait: bool
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files, decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(path, decode_errors=int(all_wait or n == 0)) for n, path in enumerate(ordered)]
    )
    service.update_settings({"decode_verify_sensitivity": "strict", "nas_read_lanes": 1})
    assert service.audit_decodes(count_only=True)["selected"] == 0
    counted = service.audit_decodes(mode="stream_only", count_only=True)
    assert counted["waiting_for_full_check"] == (3 if all_wait else 1)
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    rows = [_row(service, path) for path in ordered]
    assert not decoder.calls
    assert result["checkpoint"]["scope"]["decode_verify"] == 3
    assert result["checkpoint"]["done"]["decode_verify"] == 3
    assert [row.measurement.stream_state for row in rows] == ["checked"] * 3
    assert {row.rules for row in rows if row.status != "verified"} == {"strict"}


def test_a_waiting_file_is_judged_by_verify_then_walked(library: Any) -> None:
    from beatneat.application.decode_damage import decode_damaged_rows, held_keys

    service, _music, files, decoder = library
    path = files[0]
    key = verification_key(path)
    _store(service).put_many([_earlier(path, decode_errors=1)])
    _choose(service, "strict")
    waiting = service.audit_decodes(mode="stream_only", workers=1, paths=[path])
    assert (waiting["stored"], waiting["waiting_for_full_check"]) == (0, 1)
    assert _row(service, path).rules == "standard"
    assert health_decode(service.session_factory).damaged == 0
    assert not held_keys(service.session_factory, service._settings())
    item = service.decode_findings()["items"][0]
    assert (item["status"], item["sensitivity"], item["saved_sensitivity"]) == (
        "damaged",
        "strict",
        "standard",
    )
    verifies = service.audit_decodes(paths=[path])
    assert (verifies["selected"], verifies["rejudged"], verifies["stored"]) == (0, 1, 0)
    assert not decoder.calls
    assert [row.path for row in decode_damaged_rows(service.session_factory)] == [path]
    assert held_keys(service.session_factory, service._settings()) == {key}
    ready = service.audit_decodes(mode="stream_only", workers=1, paths=[path])
    assert (ready["stored"], ready["waiting_for_full_check"]) == (1, 0)
    assert held_keys(service.session_factory, service._settings()) == {key}


@pytest.mark.parametrize("by", ["verify", "store"])
def test_a_walk_joins_a_judgement_made_again_while_it_walked(
    library: Any, monkeypatch: pytest.MonkeyPatch, by: str
) -> None:
    """Review T1008i: a Verify (or, as the T1008f case did, a judgement made again) under a
    newly chosen sensitivity during the walk: the walk is saved beside the newer judgement."""

    service, _music, files, decoder = library
    path = files[0]
    store = _store(service)
    store.put_many([_earlier(path, decode_errors=1)])
    judged: list[int] = []

    def judge_while_walking(name: str, size: int, modified_time_ns: int) -> Any:
        _choose(service, "strict")
        if by == "verify":
            judged.append(service.audit_decodes(paths=[path])["rejudged"])
        else:
            judged.append(store.rejudge("strict"))
        return decode_verify.check_stream_detached(name, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", judge_while_walking)
    result = service.audit_decodes(mode="stream_only", workers=1, paths=[path])
    saved = _row(service, path)
    assert not decoder.calls and judged == [1]
    assert (saved.rules, saved.status, saved.measurement.stream_state) == (
        "strict",
        "damaged",
        "checked",
    )
    now = service.audit_decodes(mode="stream_only", count_only=True, paths=[path])
    assert (result["stored"], result["waiting_for_full_check"], now["selected"]) == (1, 0, 0)


def test_the_deep_check_up_credits_no_failed_mp3_before_its_walk(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files, _decoder = library
    _store(service).put_many([_earlier(path, decode_warnings=1) for path in files])
    service.update_settings({"nas_read_lanes": 1})
    monkeypatch.setattr(
        decode_verify_runs, "verify_detached", lambda path, **_: (path, None, None, "interrupted")
    )
    monkeypatch.setattr(
        decode_verify_runs, "check_stream_detached", lambda path, *_: (path, None, 0, "unreadable")
    )
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: False)
    progress: list[tuple[int, int]] = []
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=["decode_verify"],
        progress=lambda done, total, _line: progress.append((done, total)),
    )
    assert result["checkpoint"]["done"] == {"decode_verify": 0}
    assert result["items"][0]["status"] == "unavailable"
    assert progress and all(done == 0 for done, _total in progress), progress


@pytest.mark.parametrize("sensitivity_changes", [True, False], ids=["retry", "single-save"])
def test_a_late_decode_never_replaces_a_newer_result_of_new_bytes(
    library: Any, monkeypatch: pytest.MonkeyPatch, sensitivity_changes: bool
) -> None:
    """Review T1008i (High): while a decode is saved (or tried again after a setting change),
    the file changes, is scanned and decoded again with damage; the late decode of the old
    bytes is left out and the newer result keeps its hold."""

    from beatneat.application.decode_damage import decode_damaged_rows, held_keys
    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files, _decoder = library
    path = files[0]
    key = verification_key(path)
    put_many = decode_verify_repository.DecodeVerifyStore.put_many
    newer: list[Any] = []

    def change_scan_and_decode(store: Any, rules: str) -> None:
        with path.open("ab") as audio:
            audio.write(b"\x00" * 16)
        service.scan(selected_files=[path])
        measured = DecodeMeasurement.from_document(_decoded(str(path), errors=8)[1])
        entry = replace(
            _earlier(path), measurement=measured, judgement=verdict(measured, rules), rules=rules
        )
        assert put_many(store, [entry]) == 1
        newer.append(_row(service, path))
        assert held_keys(service.session_factory, service._settings()) == {key}

    def interleave(store: Any, entries: Any) -> int:
        if newer or entries[0].rules != "standard":
            return put_many(store, entries)
        if not sensitivity_changes:
            change_scan_and_decode(store, "standard")
            return put_many(store, entries)
        _choose(service, "strict")
        try:
            return put_many(store, entries)
        except SensitivityChanged:
            change_scan_and_decode(store, "strict")
            raise

    monkeypatch.setattr(decode_verify_repository.DecodeVerifyStore, "put_many", interleave)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    result = service.audit_decodes(paths=[path])
    assert len(newer) == 1
    assert _row(service, path) == newer[0]
    assert held_keys(service.session_factory, service._settings()) == {key}
    assert health_decode(service.session_factory).damaged == 1
    assert [row.path for row in decode_damaged_rows(service.session_factory)] == [path]
    assert (result["stored"], result["by_status"]) == (0, {"superseded": 1})


def test_a_decode_of_bytes_the_library_has_not_scanned_is_left_out(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _store(service).put_many([_earlier(path)])
    before = _row(service, path)

    def decode_after_a_change(name: str, **_options: Any) -> Any:
        with path.open("ab") as audio:  # written after the scan, not scanned yet
            audio.write(b"\x00" * 16)
        return _decoded(name, 9)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_after_a_change)
    checked = service.check_decodes([path], reverify=True)
    assert checked["stored"] == 0
    # Review T1008j: it says a scan is needed (before: "the file has a newer scan or result").
    assert checked["results"][0]["not_stored"] == (
        "the file changed since the Library last scanned it: scan again, then check it"
    )
    assert _row(service, path) == before


def test_a_result_saved_after_a_decode_began_is_kept(library: Any) -> None:
    """Review T1008j: told by what the decode saw before its read (no clock): a result of the
    same bytes saved after the read began is kept when it found more; a read that began after
    it replaces it."""

    service, _music, files, _decoder = library
    path, key = files[0], verification_key(files[0])
    store = _store(service)
    store.put_many([_earlier(path)])
    began = store.observe([key])[key]
    store.put_many([_earlier(path, decode_errors=1)])
    late = replace(_earlier(path), observed=began)
    assert store.put_many([late]) == 0
    assert store.refused == {key: "kept_more_cautious"}
    assert _row(service, path).status == "attention"
    assert store.put_many([replace(late, observed=store.observe([key])[key])]) == 1


def test_continue_goes_back_for_a_walk_left_waiting_before_the_pause(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(path, decode_errors=int(n == 0)) for n, path in enumerate(ordered)]
    )
    online: list[bool] = [False]

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        if not online[0]:
            if Path(path) != ordered[0]:
                return path, None, 0, "unreadable"
            _choose(service, "strict")
        return decode_verify.check_stream_detached(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: online[0])
    paused = service.audit_decodes(mode="stream_only", workers=1)
    assert (paused["paused"], paused["stored"], paused["waiting_for_full_check"]) == (True, 0, 1)
    assert paused["attempted_through"] == verification_key(ordered[0])
    assert paused["deferred"] == [verification_key(ordered[0])]
    assert service.audit_decodes(paths=[ordered[0]])["rejudged"] == 1
    online[0] = True
    resumed = service.audit_decodes(
        mode="stream_only",
        workers=1,
        continuation=DecodeAuditContinuation(
            "2026-12-04T00:00:00Z",
            paused["processed"],
            paused["attempted_through"],
            tuple(paused["deferred"]),
        ),
    )
    assert resumed["status"] == "completed"
    assert [_row(service, path).measurement.stream_state for path in ordered] == ["checked"] * 3


def test_a_tracked_run_goes_back_for_a_walk_left_waiting_before_the_pause(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(path, decode_errors=int(n == 0)) for n, path in enumerate(ordered)]
    )
    online: list[bool] = [False]

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        if not online[0]:
            if Path(path) != ordered[0]:
                return path, None, 0, "unreadable"
            _choose(service, "strict")
        return decode_verify.check_stream_detached(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: online[0])
    run = service.submit_operation_run(
        "library.decode_verify.audit", {"mode": "stream_only", "workers": 1}
    )
    held = service.get_operation_run(run["run_id"], wait_seconds=10)
    assert held["status"] == "paused" and held["stop_reason"] == "source_unreachable"
    assert service.audit_decodes(paths=[ordered[0]])["rejudged"] == 1
    online[0] = True
    resumed = service.resume_operation_run(run["run_id"])
    finished = service.get_operation_run(resumed["run_id"], wait_seconds=10)
    assert finished["status"] == "completed"
    assert [_row(service, path).measurement.stream_state for path in ordered] == ["checked"] * 3


# -- review T1008i: the earlier rounds' cases under the commit-time rule (Codex's adaptations) ----


@pytest.mark.parametrize("target", ["strict", "lenient"])
def test_reading_and_counting_leave_the_saved_verdict_alone(library: Any, target: str) -> None:
    """T1008g's case: a waiting row is counted as waiting, not selected; reading writes nothing;
    the next Verify saves the chosen verdict and its hold."""

    from sqlalchemy import event

    from beatneat.application.decode_damage import decode_damaged_rows, held_keys

    service, _music, files, _decoder = library
    path = files[0]
    entry = _earlier(path, decode_errors=3)
    _store(service).put_many([entry])
    assert entry.judgement.verdict == "damaged"
    _choose(service, target)
    key = verification_key(path)
    before = _row(service, path)
    writes: list[str] = []
    with service.session_factory() as session:
        engine = session.get_bind()

    def watch(_connection: Any, _cursor: Any, statement: str, *_values: Any) -> None:
        first = statement.split(maxsplit=1)[0].upper()
        if first in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
            writes.append(first)

    event.listen(engine, "before_cursor_execute", watch)
    try:
        view = service.invoke(
            "library.decode_verify.findings", {"statuses": ["damaged", "attention"]}
        )
        assert view["read_only"] and view["rejudged"] == 1
        expected = "attention" if target == "lenient" else "damaged"
        assert view["items"][0]["status"] == expected
        assert service.audit_decodes(count_only=True)["rejudged"] == 0
        counted = service.audit_decodes(mode="stream_only", count_only=True)
        assert (counted["selected"], counted["waiting_for_full_check"]) == (0, 1)
        assert health_decode(service.session_factory).damaged == 1
        assert [row.path for row in decode_damaged_rows(service.session_factory)] == [path]
        assert held_keys(service.session_factory, service._settings()) == {key}
        assert not writes
        assert _row(service, path) == before
    finally:
        event.remove(engine, "before_cursor_execute", watch)
    saved = service.audit_decodes(paths=[path])
    assert saved["rejudged"] == 1 and saved["selected"] == 0
    assert _row(service, path).status == expected
    assert held_keys(service.session_factory, service._settings()) == (
        {key} if target == "strict" else set()
    )


@pytest.mark.parametrize("identity_changes", [False, True])
def test_a_full_save_while_judging_again_converges_on_the_next_verify(
    library: Any, monkeypatch: pytest.MonkeyPatch, identity_changes: bool
) -> None:
    """T1008h's case: the full save happens under Standard (chosen then), and Strict is chosen
    again before the pending judgement made again saves; the newer row stays, and the next
    quiet Verify judges it under Strict."""

    from beatneat.application.decode_damage import held_keys
    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files, _decoder = library
    path = files[0]
    store = _store(service)
    _save_original_decode(store, path)
    _choose(service, "strict")
    saved_at = _row(service, path).verified_at
    if identity_changes:
        info = path.stat()
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
        service.scan(selected_files=[path])
    refreshed = _earlier(path, decode_errors=1)
    saves: list[int] = []

    def refresh_after_the_read(*values: Any, **options: Any) -> Any:
        if not saves:
            _choose(service, "standard")
            saves.append(store.put_many([refreshed]))
            _choose(service, "strict")
        return verdict(*values, **options)

    with monkeypatch.context() as patch:
        patch.setattr(decode_verify_repository, "verdict", refresh_after_the_read)
        assert store.rejudge("strict") == 0
    row = _row(service, path)
    assert saves == [1] and row.verified_at != saved_at
    assert (row.rules, row.modified_time_ns) == ("standard", refreshed.modified_time_ns)
    assert health_decode(service.session_factory).damaged == 0
    assert store.rejudge("strict") == 1
    assert health_decode(service.session_factory).damaged == 1
    assert held_keys(service.session_factory, service._settings()) == {verification_key(path)}
    assert store.rejudge("strict") == 0


@pytest.mark.parametrize("replace_full", [False, True], ids=["merge-stream", "keep-full"])
def test_judging_again_keeps_the_writes_made_meanwhile_under_the_chosen_rules(
    library: Any, monkeypatch: pytest.MonkeyPatch, replace_full: bool
) -> None:
    """T1008h's stream and replacement cases: a glitch check alone (and a full check) saved
    under Standard while the judgement made again was pending, Strict chosen after them."""

    from beatneat.db import decode_verify_repository
    from beatneat.domain.decode_verify import verdict

    service, _music, files, _decoder = library
    path = files[0]
    store = _store(service)
    before = _earlier(path, decode_errors=1)
    store.put_many([before])
    stream = StreamContinuity(frames=4_600, breaks=40, segments=1, state="checked")
    monkeypatch.setattr(
        decode_verify_runs,
        "check_stream_detached",
        lambda name, size, _: (name, stream, size, None),
    )
    captured: list[Any] = []

    def write_meanwhile(measurement: Any, rules: str, **options: Any) -> Any:
        if not captured:
            assert service.audit_decodes(mode="stream_only", workers=1, paths=[path])["stored"] == 1
            walked_row = _row(service, path)
            assert any(f.code == GLITCH_CODE for f in walked_row.judgement.findings)
            if replace_full:
                full = replace(
                    walked_row.measurement,
                    version=VERIFY_VERSION,
                    decode_errors=0,
                    stream_breaks=0,
                )
                # Review T1008j: the full check carries what it saw before it read the file.
                seen = store.observe([verification_key(path)])[verification_key(path)]
                fresh = replace(before, measurement=full, judgement=verdict(full), observed=seen)
                assert store.put_many([fresh])
            captured.append(_row(service, path))
            _choose(service, "strict")
        return verdict(measurement, rules, **options)

    monkeypatch.setattr(decode_verify_repository, "verdict", write_meanwhile)
    assert store.rejudge("strict") == int(not replace_full)
    saved = _row(service, path)
    if replace_full:
        assert saved == captured[0]
    else:
        assert saved.measurement == captured[0].measurement
        assert (saved.rules, saved.status) == ("strict", "damaged")
        assert any(finding.code == GLITCH_CODE for finding in saved.judgement.findings)


def test_findings_read_one_snapshot_while_writers_save_under_the_chosen_rules(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T1008h's WAL case, its writes under Strict while Strict is chosen: the page, total and
    summary come from one snapshot, and the checkpoint catches up after the read."""

    from contextlib import closing

    from beatneat.db import sqlite_library
    from beatneat.domain.decode_verify import verdict

    service, _music, files, _decoder = library
    path = files[0]
    store = _store(service)
    store.put_many([_earlier(path, decode_errors=1)])
    _choose(service, "strict")
    observe_page = DecodeVerifyStore.judged_page
    checkpoints: list[tuple[int, ...]] = []

    def strict(errors: int) -> Any:
        entry = _earlier(path, decode_errors=errors)
        return replace(entry, judgement=verdict(entry.measurement, "strict"), rules="strict")

    with closing(sqlite_library.connect(service.paths.database_path)) as observer:
        assert observer.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        observer.execute("PRAGMA busy_timeout=0")
        assert tuple(observer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()) == (0, 0, 0)

        def page_after_commits(self: DecodeVerifyStore, *values: Any, **options: Any) -> Any:
            for errors in range(3, 11):
                assert store.put_many([strict(errors)]) == 1
            checkpoints.append(tuple(observer.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()))
            assert observer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 1
            return observe_page(self, *values, **options)

        with monkeypatch.context() as patch:
            patch.setattr(DecodeVerifyStore, "judged_page", page_after_commits)
            snapshot = service.decode_findings(statuses=["damaged"])
        assert snapshot["count"] == snapshot["total"] == snapshot["summary"]["damaged"] == 1
        assert snapshot["items"][0]["measurement"]["decode_errors"] == 1
        busy, frames, copied = checkpoints[0]
        assert busy == 0 and frames > copied >= 0
        assert tuple(observer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()) == (0, 0, 0)
    assert service.decode_findings()["items"][0]["measurement"]["decode_errors"] == 10


# -- review T1008j: saves compared with what was seen before the read, Continue from the database --


def _touch(path: Path, change: str) -> None:
    """Change the file after its scan: a new modification time, and with ``tag`` new tags."""

    before = path.stat()
    if change == "tag":
        from mutagen.id3 import ID3, TIT2

        tags = ID3(path)
        tags.add(TIT2(encoding=3, text=["A title written after the scan"]))
        tags.save(path)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))


def _walk_whole(path: str, size: int, _modified_time_ns: int) -> Any:
    return path, StreamContinuity(frames=28, breaks=0, segments=1, state="checked"), size, None


def _resume(paused: dict[str, Any]) -> DecodeAuditContinuation:
    """Continue as the window and the tracked run hand it over (what the paused result says)."""

    return DecodeAuditContinuation(
        "2026-12-04T00:00:00+00:00",
        paused["processed"],
        paused["attempted_through"],
        tuple(paused.get("deferred", [])),
        tuple(paused.get("skipped", [])),
    )


def _flipping(service: Any, method: str, tries: list[str]) -> Any:
    """A save that chooses the other sensitivity before each try (so each try is refused)."""

    original = getattr(DecodeVerifyStore, method)

    def flip(store: DecodeVerifyStore, entries: Any, *rest: Any) -> Any:
        if entries:
            tries.append(entries[0].rules)
            _choose(service, "strict" if entries[0].rules != "strict" else "standard")
        return original(store, entries, *rest)

    return flip


@pytest.mark.parametrize("change", ["touch", "tag"])
def test_a_check_of_a_file_changed_since_its_scan_asks_for_a_scan(
    library: Any, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """Review T1008j (Low): Verify of a file touched or retagged after the scan saves nothing
    and says to scan it again (and names the scan); after the scan it saves."""

    service, _music, files, _decoder = library
    path = files[0]
    _touch(path, change)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    named = service.check_decodes([path], reverify=True)
    audited = service.audit_decodes(paths=[path])
    assert (named["stored"], audited["stored"]) == (0, 0)
    note = named["results"][0]["not_stored"]
    assert "scan again" in note, note
    assert named["results"][0]["next_step"]["operation"] == "library.scan"
    # Review T1008k: callable as given over MCP too (its ``roots`` is required there).
    assert named["results"][0]["next_step"]["arguments"] == {
        "roots": [],
        "selected_files": [str(path)],
    }
    assert audited["by_status"] == {"needs_scan": 1}
    assert "scan" in result_text(audited)
    service.scan(selected_files=[path])
    assert service.check_decodes([path], reverify=True)["stored"] == 1
    assert _row(service, path).modified_time_ns == path.stat().st_mtime_ns


def test_a_named_file_outside_the_library_is_still_measured(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, files, _decoder = library
    outside = music.parent / "Unscanned.mp3"
    outside.write_bytes(files[0].read_bytes())
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    assert service.check_decodes([outside], reverify=True)["stored"] == 1
    assert _row(service, outside) is not None


def test_a_full_audit_saves_nothing_for_a_file_that_left_the_library_while_read(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008j (Medium): the Library row is checked when the result is saved."""

    service, _music, files, _decoder = library
    path = files[0]

    def read_then_remove(name: str, **_options: Any) -> Any:
        measured = _decoded(name, 0)
        with service.session_factory.begin() as session:
            session.execute(
                text("DELETE FROM inventory_records WHERE normalized_path = :key"),
                {"key": verification_key(path)},
            )
        return measured

    monkeypatch.setattr(decode_verify_runs, "verify_detached", read_then_remove)
    checked = service.audit_decodes(paths=[path])
    assert (checked["stored"], _row(service, path)) == (0, None)
    assert checked["by_status"] == {"superseded": 1}


def test_damage_found_by_an_overlapping_read_is_never_cleared_by_a_healthy_one(
    library: Any,
) -> None:
    """Review T1008j (High): with no clock to order them, two results of the same bytes whose
    reads overlapped keep the more cautious verdict: damage replaces a healthy result, a
    healthy result never clears damage (and its hold)."""

    from beatneat.application.decode_damage import held_keys

    service, _music, files, _decoder = library
    path, key = files[0], verification_key(files[0])
    store = _store(service)
    healthy, damaged = _earlier(path), _earlier(path, decode_errors=9)
    assert store.put_many([healthy]) == 1
    assert store.put_many([damaged]) == 1
    assert store.put_many([healthy]) == 0
    assert store.refused == {key: "kept_more_cautious"}
    assert _row(service, path).status == "damaged"
    assert held_keys(service.session_factory, service._settings()) == {key}


def test_a_read_that_began_after_the_saved_result_replaces_it(library: Any) -> None:
    """Review T1008j (High): what a check saw of the file just before it read it decides:
    unchanged since, its result is saved, whatever the clocks say."""

    service, _music, files, _decoder = library
    path, key = files[0], verification_key(files[0])
    store = _store(service)
    assert store.put_many([_earlier(path, decode_errors=9)]) == 1
    seen = store.observe([key])[key]
    assert store.put_many([replace(_earlier(path), observed=seen)]) == 1
    assert _row(service, path).status == "verified"
    # A read that began before a save of the same bytes is an overlapping one.
    late = store.observe([key])[key]
    assert store.put_many([_earlier(path, decode_errors=9)]) == 1
    assert store.put_many([replace(_earlier(path), observed=late)]) == 0
    assert _row(service, path).status == "damaged"


def test_a_fresh_check_after_the_clock_went_back_saves_its_damage(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    from beatneat.db import decode_verify_repository

    class Clock:
        current = datetime(2026, 12, 4, 12, 0, 50, tzinfo=UTC)

        @classmethod
        def now(cls, tz: Any) -> datetime:
            return cls.current

    service, _music, files, _decoder = library
    path = files[0]
    monkeypatch.setattr(decode_verify_repository, "datetime", Clock)
    monkeypatch.setattr(decode_verify_runs, "datetime", Clock)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 9))
    assert _store(service).put_many([_earlier(path)]) == 1
    Clock.current = datetime(2026, 12, 4, 12, 0, 5, tzinfo=UTC)
    result = service.check_decodes([path], reverify=True)
    assert (result["stored"], _row(service, path).status) == (1, "damaged"), result


def test_an_audit_keeps_damage_it_read_after_a_named_check_saved(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008j (High): a named Verify of the second file commits while the audit reads
    the first; the audit reads the second afterwards, finds damage and saves it."""

    from beatneat.application.decode_damage import held_keys

    service, _music, files, _decoder = library
    first, later = sorted(files, key=verification_key)[:2]
    named: list[dict[str, Any]] = []
    reads: list[Path] = []

    def interleave(name: str, **_options: Any) -> Any:
        path = Path(name)
        reads.append(path)
        if path == first:
            named.append(
                service.invoke(
                    "library.decode_verify.check", {"paths": [str(later)], "reverify": True}
                )
            )
            return _decoded(name, 0)
        return _decoded(name, 0 if len(reads) == 2 else 9)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", interleave)
    result = service.invoke(
        "library.decode_verify.audit", {"mode": "all", "paths": [str(first), str(later)]}
    )
    assert reads == [first, later, later] and named[0]["stored"] == 1
    assert (result["stored"], result["by_status"]) == (2, {"damaged": 1, "verified": 1})
    assert _row(service, later).status == "damaged"
    assert held_keys(service.session_factory, service._settings()) == {verification_key(later)}


def test_continue_measures_again_a_file_whose_save_the_pause_ended(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008j (Medium): a file not saved (the setting kept changing, then Pause) is not
    counted, and Continue measures it again."""

    service, _music, files, _decoder = library
    path = files[0]
    tries: list[str] = []
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    with monkeypatch.context() as patch:
        patch.setattr(DecodeVerifyStore, "put_many", _flipping(service, "put_many", tries))
        paused = service.audit_decodes(paths=[path], limit=1, is_cancelled=lambda: bool(tries))
    assert (paused["cancelled"], paused["stored"], paused["processed"]) == (True, 0, 0)
    assert paused["by_status"] == {"not_saved": 1} and len(tries) == 2
    resumed = service.audit_decodes(paths=[path], limit=1, continuation=_resume(paused))
    assert resumed["stored"] == 1


def test_a_decode_the_setting_kept_refusing_is_reported_as_not_saved(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    tries: list[str] = []
    monkeypatch.setattr(decode_verify_runs, "verify_detached", lambda name, **_: _decoded(name, 0))
    with monkeypatch.context() as patch:
        patch.setattr(DecodeVerifyStore, "put_many", _flipping(service, "put_many", tries))
        first = service.audit_decodes(paths=[path])
    assert len(tries) == decode_verify_runs.MAX_SENSITIVITY_RETRIES + 1
    assert (first["stored"], first["by_status"]) == (0, {"not_saved": 1})
    words = result_text(first)
    assert "sensitivity" in words and "Verified 0" not in words, words
    assert service.audit_decodes(paths=[path])["stored"] == 1


def test_a_walk_the_setting_kept_refusing_is_reported_as_not_saved(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _decoder = library
    path = files[0]
    _store(service).put_many([_earlier(path)])
    tries: list[str] = []
    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", _walk_whole)
    arguments = {"mode": "stream_only", "paths": [path], "workers": 1}
    with monkeypatch.context() as patch:
        patch.setattr(
            DecodeVerifyStore, "put_stream_checks", _flipping(service, "put_stream_checks", tries)
        )
        stopped = service.audit_decodes(**arguments)
    assert len(tries) == decode_verify_runs.MAX_SENSITIVITY_RETRIES + 1
    assert (stopped["stored"], stopped["by_status"]) == (0, {"not_saved": 1})
    assert stopped["failures"][0]["reason"] == "the sensitivity kept changing"
    assert "sensitivity" in result_text(stopped), result_text(stopped)
    assert _row(service, path).measurement.stream_state is None
    assert service.audit_decodes(**arguments)["stored"] == 1


def test_a_walk_of_a_file_scanned_again_meanwhile_is_not_saved(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008j (Medium): the stream check's save checks the Library row too."""

    service, _music, files, _decoder = library
    path = files[0]
    _store(service).put_many([_earlier(path)])
    before = _row(service, path)

    def walk_then_scan(name: str, size: int, modified_time_ns: int) -> Any:
        walked = _walk_whole(name, size, modified_time_ns)
        _touch(path, "touch")
        service.scan(selected_files=[path])
        return walked

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk_then_scan)
    result = service.audit_decodes(mode="stream_only", paths=[path], workers=1)
    assert (result["stored"], _row(service, path)) == (0, before), result
    assert result["by_status"] == {"superseded": 1}


def _deferred_then_paused(
    library: Any, monkeypatch: pytest.MonkeyPatch, **options: Any
) -> tuple[Any, list[Path], dict[str, Any], list[bool]]:
    """The first MP3 is walked and left waiting (the setting changed while it was walked), then
    the share drops on the second."""

    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(path, decode_errors=int(n == 0)) for n, path in enumerate(ordered)]
    )
    online = [False]

    def walk(name: str, size: int, modified_time_ns: int) -> Any:
        if not online[0]:
            if Path(name) != ordered[0]:
                return name, None, 0, "unreadable"
            _choose(service, "strict")
        return _walk_whole(name, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: online[0])
    paused = service.audit_decodes(mode="stream_only", workers=1, **options)
    assert (paused["paused"], paused["stored"], paused["processed"]) == (True, 0, 0)
    assert paused["deferred"] == [verification_key(ordered[0])]
    return service, ordered, paused, online


def test_a_limited_continue_walks_a_waiting_file_in_its_one_turn(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008j (Medium): the file left waiting was not counted before the pause, so a
    limited Continue walks it without taking the turn of a file it has not reached."""

    service, ordered, paused, online = _deferred_then_paused(library, monkeypatch, limit=3)
    assert service.audit_decodes(paths=[ordered[0]])["rejudged"] == 1
    online[0] = True
    resumed = service.audit_decodes(
        mode="stream_only", workers=1, limit=3, continuation=_resume(paused)
    )
    assert resumed["stored"] == 3
    assert [_row(service, path).measurement.stream_state for path in ordered] == ["checked"] * 3


def test_continue_finds_every_waiting_file_beyond_the_listed_ones(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008j (Medium): Continue chooses from the saved results, so a waiting file past
    the result's list (``deferred``, capped) is walked too."""

    service, music, files, _decoder = library
    monkeypatch.setattr(decode_verify_runs, "MAX_DEFERRED", 2)
    more = [_track(music / "More" / f"0{n} More.mp3", title=f"M{n}", number=n) for n in (4, 5, 6)]
    quiet = _track(music / "Zz" / "07 Quiet.mp3", title="Quiet", number=7)
    service.scan(selected_files=[*more, quiet])
    waiting = [*files, *more]
    _store(service).put_many([_earlier(path, decode_errors=1) for path in waiting])
    _store(service).put_many([_earlier(quiet)])
    _choose(service, "strict")
    reads: list[str] = []

    def walk(name: str, size: int, modified_time_ns: int) -> Any:
        reads.append(name)
        return _walk_whole(name, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    paused = service.audit_decodes(mode="stream_only", workers=1, is_cancelled=lambda: bool(reads))
    assert (paused["waiting_for_full_check"], len(paused["deferred"]), paused["stored"]) == (
        6,
        2,
        1,
    )
    _choose(service, "standard")
    resumed = service.audit_decodes(mode="stream_only", workers=1, continuation=_resume(paused))
    assert resumed["stored"] == 6
    assert service.audit_decodes(mode="stream_only", count_only=True)["selected"] == 0


def test_a_cancel_during_a_decode_counts_no_file_in_the_check_up(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008j (Low): a decode Cancel cut short is no file done: the progress, the
    checkpoint and the result agree on none."""

    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files, _decoder = library
    first = min(files, key=verification_key)
    cancelled = [False]
    progress: list[tuple[int, int]] = []

    def cut_short(name: str, **_options: Any) -> Any:
        assert Path(name) == first
        cancelled[0] = True
        return name, None, None, "the decoder did not finish"

    monkeypatch.setattr(decode_verify_runs, "verify_detached", cut_short)
    result = run_deep_checkup(
        service,
        service._settings(),
        checks=["decode_verify"],
        is_cancelled=lambda: cancelled[0],
        progress=lambda done, total, _text: progress.append((done, total)),
    )
    assert result["cancelled"] and result["checkpoint"]["done"]["decode_verify"] == 0
    assert progress[-1] == (0, 3), progress
    cancelled[0] = False
    alone = service.audit_decodes(is_cancelled=lambda: cancelled[0])
    assert (alone["processed"], alone["not_processed"], alone["by_status"]) == (0, 3, {})


def test_the_deep_check_up_is_not_done_while_its_walks_wait(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review T1008j (Medium): the sensitivity changes between the stage's decode and its walk,
    so every walk waits: the stage is not complete, says why, and its files stay to do."""

    from beatneat.automation.checkup_operations import run_deep_checkup

    service, _music, files, _decoder = library
    _store(service).put_many([_earlier(path, decode_errors=1) for path in files])
    original = decode_verify_runs.DecodeVerifyRuns._stream_pass

    def choose_before_walk(runner: Any, **options: Any) -> dict[str, Any]:
        if not options["count_only"]:
            _choose(service, "strict")
        return original(runner, **options)

    monkeypatch.setattr(decode_verify_runs.DecodeVerifyRuns, "_stream_pass", choose_before_walk)
    result = run_deep_checkup(service, service._settings(), checks=["decode_verify"])
    assert result["checkpoint"]["scope"]["decode_verify"] == 3
    assert result["checkpoint"]["done"]["decode_verify"] == 0, result
    assert all(_row(service, path).measurement.stream_state is None for path in files)
    item = result["items"][0]
    assert item["status"] == "unavailable" and item["reason"] == "waiting_for_full_check"
    assert "judged again" in item["summary"], item
