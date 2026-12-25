"""0.8.64: what is no result is never counted as one (review T1008c).

Without ffmpeg a file had a stored "not checked" result when it had none before: the summary and
Home counted it as verified and no later run took it. The results window counted everything it had
processed as verified, also a file that was not there. Now only what was measured counts: such a
file stays to be checked, an old stored "not checked" row is due again and counts nowhere, and Home
says All good only for a measured file, with the results window's numbers. Synthetic files; a
temporary library.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0864_glitch_recheck import _stored, library

from beatneat.application.decode_damage import health_decode
from beatneat.application.library_analytics import compute_metrics
from beatneat.application.library_checkup_sources import read_projected_audit
from beatneat.audio import decode_verify
from beatneat.automation import decode_verify_runs
from beatneat.db.decode_verify_repository import (
    DecodeVerifyStore,
    VerificationEntry,
    counts_in,
    verification_key,
)
from beatneat.domain.decode_verify import (
    EARLIER_VERSION,
    VERIFY_VERSION,
    DecodeMeasurement,
    verdict,
)
from beatneat.ui.decode_verify_dialog import result_text, summary_text
from beatneat.ui.home_quality import decode_item

__all__ = ["library"]

NO_FFMPEG = (
    " ffmpeg was not found: set it in Settings > Audio and formats > Formats and conversion."
)


def _store(service: Any) -> DecodeVerifyStore:
    return DecodeVerifyStore(service.session_factory)


def _row(service: Any, path: Path) -> Any:
    key = verification_key(path)
    return _store(service).get_many([key]).get(key)


def _due(service: Any, *paths: Path, **options: Any) -> int:
    counted = service.audit_decodes(paths=list(paths), count_only=True, **options)
    return int(counted["selected"])


def _home(service: Any) -> Any:
    facts = health_decode(service.session_factory)
    return decode_item(
        facts.line,
        checked=facts.checked,
        glitches=facts.glitches,
        verified=facts.verified,
        in_scope=facts.in_scope,
    )


def _without_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(decode_verify_runs, "resolve_ffmpeg", lambda _name: None)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)


def _entry(path: Path, measurement: DecodeMeasurement) -> VerificationEntry:
    info = path.stat()
    return VerificationEntry(
        str(path),
        int(info.st_size),
        int(info.st_mtime_ns),
        measurement,
        verdict(measurement),
        "standard",
    )


def _measured(path: Path, *, state: str | None = "checked") -> VerificationEntry:
    return _entry(
        path,
        DecodeMeasurement(
            status="decoded",
            codec="mp3",
            decoded_seconds=4.0,
            stream_state=state,
            stream_frames=150 if state else None,
        ),
    )


def _old_row(service: Any, path: Path, *, version: str = EARLIER_VERSION) -> None:
    """A row an earlier release stored for a file it checked without ffmpeg."""

    _store(service).put_many([_stored(path, version=version, warnings=0)])
    measurement = DecodeMeasurement(
        status="decoder_missing", codec="mp3", error="ffmpeg was not found.", version=version
    )
    judged = verdict(measurement)
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE decode_verifications SET status = 'decoder_missing', "
                "measurement_document = :measurement, findings_document = :findings "
                "WHERE normalized_path = :key"
            ),
            {
                "key": verification_key(path),
                "measurement": json.dumps(measurement.document()),
                "findings": json.dumps([finding.document() for finding in judged.findings]),
            },
        )


# -- no ffmpeg -----------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["missing", "all"])
def test_a_file_without_a_result_stays_to_be_checked_without_ffmpeg(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, _music, files, _ = library
    _without_ffmpeg(monkeypatch)
    result = service.audit_decodes(mode=mode, paths=[files[0]])
    assert result["stored"] == 0 and result["by_status"] == {"not_completed": 1}
    assert result["not_completed"] == 1 and result["decoder_available"] is False
    assert "ffmpeg was not found" in result["failures"][0]["reason"]
    assert result_text(result) == (
        "Verified 0 files. 1 file could not be checked: the decode was not completed."
        + NO_FFMPEG
        + " No file changed."
    )
    assert _row(service, files[0]) is None and _due(service, files[0]) == 1
    summary = _store(service).summary()
    assert summary["verified_current"] == summary["current_results"] == 0
    assert summary["by_status"] == {} and summary["never_verified"] == 3
    assert _store(service).has_results() is False and _home(service).state == "hidden"


@pytest.mark.parametrize("reverify", [False, True])
def test_a_named_check_without_ffmpeg_is_no_result(
    library: Any, monkeypatch: pytest.MonkeyPatch, reverify: bool
) -> None:
    service, _music, files, _ = library
    _store(service).put_many([_stored(files[1], version=VERIFY_VERSION, warnings=0)])
    before = _row(service, files[1]).verified_at
    _without_ffmpeg(monkeypatch)
    named = service.invoke(
        "library.decode_verify.check",
        {"paths": [str(files[0]), str(files[1])], "reverify": reverify},
    )
    fresh, kept = named["results"]
    assert named["stored"] == 0 and named["decoder_available"] is False
    assert fresh["status"] is None and "ffmpeg was not found" in fresh["not_stored"]
    assert kept["status"] == "verified" and kept["source"] == "stored"
    assert _row(service, files[0]) is None and _row(service, files[1]).verified_at == before


def test_a_measurement_without_a_decoder_cannot_be_stored(library: Any) -> None:
    service, _music, files, _ = library
    measurement = DecodeMeasurement(status="decoder_missing", codec="mp3")
    assert measurement.failed and not measurement.completed
    assert verdict(measurement).verdict == "decoder_missing"
    with pytest.raises(ValueError, match="not completed"):
        _store(service).put_many([_entry(files[0], measurement)])


@pytest.mark.parametrize("version", [EARLIER_VERSION, VERIFY_VERSION])
def test_an_old_not_checked_row_counts_nowhere(library: Any, version: str) -> None:
    service, _music, files, _ = library
    _old_row(service, files[0], version=version)
    summary = _store(service).summary()
    assert (summary["verified_current"], summary["current_results"]) == (0, 0)
    assert summary["by_status"] == {} and summary["never_verified"] == 3
    assert summary["changed_since_verified"] == 0
    assert summary["oldest_verified_at"] is None and summary["newest_verified_at"] is None
    assert summary_text(summary) == "Verified 0 of 3 files"
    with service.session_factory() as session:
        assert counts_in(session) == {}
    assert _store(service).has_results() is False and _home(service).state == "hidden"
    assert read_projected_audit(service.session_factory, "decode_verify", None, {}) is None
    listed = service.decode_findings(statuses=["decoder_missing", "verified"])
    assert listed["total"] == 0 and listed["items"] == []
    info = files[0].stat()
    assert not _row(service, files[0]).current_for(info.st_size, info.st_mtime_ns)


def test_an_old_not_checked_row_is_due_in_every_run(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, decoder = library
    _old_row(service, files[0])
    old = _row(service, files[0]).verified_at
    for options in (
        {},
        {"mode": "all"},
        {"mode": "not_verified_since", "since": "2000-01-01"},
        {"include_failed": True},
    ):
        assert _due(service, files[0], **options) == 1, options
    counted = service.audit_decodes(paths=[files[0]], count_only=True)
    assert counted["failed_before"] == 0 and counted["already_current"] == 0
    # Still without ffmpeg: nothing is stored, and the file stays to be checked.
    with monkeypatch.context() as patch:
        _without_ffmpeg(patch)
        result = service.audit_decodes(paths=[files[0]])
        assert result["by_status"] == {"not_completed": 1} and result["kept_earlier"] == 0
        named = service.check_decodes([files[0]])
        assert named["results"][0]["status"] is None and named["stored"] == 0
    assert _row(service, files[0]).verified_at == old and _due(service, files[0]) == 1
    # A named check measures it (no reverify needed), as the next run does.
    named = service.check_decodes([files[0]])
    assert named["results"][0]["source"] == "decoded" and named["stored"] == 1
    assert decoder.calls == [str(files[0])] and _due(service, files[0]) == 0
    _old_row(service, files[0])
    assert service.audit_decodes(paths=[files[0]])["by_status"] == {"verified": 1}
    assert _row(service, files[0]).status == "verified" and _due(service, files[0]) == 0


# -- files that could not be checked -------------------------------------------------------------


def _with(decoder: Any, reasons: dict[str, str]) -> Any:
    """The fake decoder, with a reason in place of a measurement for some paths."""

    def verify(path: str, **options: Any) -> Any:
        reason = reasons.get(path)
        return decoder(path, **options) if reason is None else (path, None, None, reason)

    return verify


def test_a_file_that_is_not_there_is_not_counted_as_verified(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _ = library
    files[0].unlink()
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    result = service.audit_decodes(paths=[files[0]])
    assert result["by_status"] == {"unavailable": 1} and result["unavailable"] == 1
    # Review T1008k: a file not there is not done (Continue or the next run looks for it again).
    assert result["processed"] == 0 and result["stored"] == result["not_completed"] == 0
    # Review T1008l: the run pauses for it, and Continue looks for it again.
    assert result["paused"] and result["stop_reason"] == "read_again"
    assert result_text(result) == (
        "Verified 0 files. 1 file could not be found (moved, deleted or its drive is offline). "
        "1 file couldn't be checked yet; Continue tries it again. No file changed."
    )


@pytest.mark.parametrize("earlier", [False, True], ids=["fresh", "with a result"])
def test_files_gone_or_changed_are_said_apart(
    library: Any, monkeypatch: pytest.MonkeyPatch, earlier: bool
) -> None:
    service, _music, files, decoder = library
    if earlier:
        _store(service).put_many(
            [_stored(path, version=VERIFY_VERSION, warnings=0) for path in files]
        )
    before = {path: _row(service, path) for path in files}
    reasons = {str(files[0]): "unavailable", str(files[1]): "changed_during_verification"}
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _with(decoder, reasons))
    result = service.audit_decodes(mode="all")
    # Review T1008k: the files gone or changed are not done: Continue checks them again.
    assert result["processed"] == 1 and result["stored"] == 1
    assert result["by_status"] == {
        "changed_during_verification": 1,
        "unavailable": 1,
        "verified": 1,
    }
    assert (result["unavailable"], result["changed"]) == (1, 1)
    assert result["not_completed"] == result["kept_earlier"] == 0
    assert result_text(result) == (
        "Verified 1 file. 1 file could not be found (moved, deleted or its drive is offline). "
        "1 file changed while it was checked and has no new result. 2 files couldn't be "
        "checked yet; Continue tries them again. No file changed."
    )
    for path in files[:2]:
        assert (_row(service, path) is None) is not earlier
        if earlier:
            assert _row(service, path).verified_at == before[path].verified_at


@pytest.mark.parametrize("earlier", [False, True], ids=["fresh", "with a result"])
def test_a_worker_error_is_a_check_that_was_not_completed(
    library: Any, monkeypatch: pytest.MonkeyPatch, earlier: bool
) -> None:
    service, _music, files, decoder = library
    path = files[0]
    if earlier:
        _store(service).put_many([_stored(path, version=VERIFY_VERSION, warnings=0)])
    surprise = _with(decoder, {str(path): "ValueError: a synthetic surprise"})
    monkeypatch.setattr(decode_verify_runs, "verify_detached", surprise)
    result = service.audit_decodes(mode="all", paths=[path])
    status = "kept_earlier_result" if earlier else "not_completed"
    assert result["by_status"] == {status: 1} and result["stored"] == 0
    (failure,) = result["failures"]
    assert failure["status"] == status and "synthetic surprise" in failure["reason"]
    assert (result["kept_earlier"], result["not_completed"]) == ((1, 0) if earlier else (0, 1))
    assert (_row(service, path) is None) is not earlier
    assert result_text(result).startswith("Verified 0 files. 1 file ")
    named = service.check_decodes([path], reverify=True)
    (item,) = named["results"]
    assert named["stored"] == 0 and "synthetic surprise" in item["not_stored"]
    assert item["status"] == ("verified" if earlier else None)


def test_the_label_counts_what_was_measured_also_when_cancelled() -> None:
    counts = {
        "selected": 90,
        "processed": 12,
        "stored": 6,
        "not_fully_checked": 1,
        "unavailable": 2,
        "changed": 1,
        "kept_earlier": 1,
        "not_completed": 2,
        "by_status": {},
    }
    done = result_text({"status": "completed", **counts})
    assert done.startswith("Verified 5 files. ")
    ended = result_text({"status": "stopped", **counts})
    assert ended.startswith(
        "Cancelled after 5 files; the results so far are kept and Check takes the rest. "
    )
    for said in (done, ended):
        assert "2 files could not be found" in said and "1 file changed while" in said
        assert "2 files could not be checked" in said and "1 file keeps its earlier" in said
        assert "1 file was decoded but not fully checked" in said
    # Nothing to check is no claim that every file was found good.
    nothing = result_text({"status": "completed", "selected": 0, "stored": 0})
    assert nothing == "Every file has a result; nothing changed since. No file changed."


def test_a_cancelled_run_counts_only_what_it_stored(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, decoder = library
    stop = threading.Event()
    paths = sorted(files)

    def verify(path: str, **options: Any) -> Any:
        if path == str(paths[1]):
            stop.set()
            return path, None, None, "unavailable"
        return decoder(path, **options)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", verify)
    result = service.audit_decodes(paths=paths, is_cancelled=stop.is_set)
    assert result["cancelled"] and (result["processed"], result["stored"]) == (1, 1)
    assert result_text(result).startswith("Cancelled after 1 file;")


# -- Home and the results window -----------------------------------------------------------------


def test_all_good_needs_a_measured_file_and_says_the_windows_numbers(library: Any) -> None:
    service, _music, files, _ = library
    store = _store(service)
    assert _home(service).state == "hidden"
    store.put_many([_measured(files[0])])
    item = _home(service)
    assert item.state == "ok"
    assert item.detail == "No files failed the full decode check · 1 of 3 files verified"
    assert summary_text(store.summary()).startswith("Verified 1 of 3 files")
    # A file decoded but not fully checked for glitches is in neither number.
    store.put_many([_measured(files[1], state="partial")])
    assert _home(service).detail.endswith("· 1 of 3 files verified")
    summary = store.summary()
    assert (summary["verified_current"], summary["current_results"]) == (1, 2)
    assert summary_text(summary).startswith(
        "Verified 1 of 3 files · 1 decoded, not fully checked for glitches"
    )


def test_only_files_not_fully_checked_are_not_all_good(library: Any) -> None:
    service, _music, files, _ = library
    _store(service).put_many([_measured(files[0], state="too_slow")])
    assert summary_text(_store(service).summary()).startswith("Verified 0 of 3 files")
    assert _home(service).state == "hidden"


def test_a_result_of_other_bytes_is_not_all_good(library: Any) -> None:
    service, _music, files, _ = library
    _store(service).put_many([_measured(files[0])])
    with files[0].open("ab") as stream:
        stream.write(b"\0" * 10)
    service.scan(selected_files=[files[0]])
    assert _store(service).summary()["verified_current"] == 0
    assert _store(service).has_results() is False and _home(service).state == "hidden"
    record = read_projected_audit(service.session_factory, "decode_verify", None, {})
    assert record is not None and record.found == 0
    assert "No saved full-decode result" in record.summary


def test_a_file_that_cannot_be_decoded_is_a_result_of_its_own(library: Any) -> None:
    service, _music, files, _ = library
    measurement = DecodeMeasurement(status="undecodable", codec="mp3", error="no audio decoded")
    _store(service).put_many([_entry(files[0], measurement)])
    item = _home(service)
    assert item.state == "damaged" and item.count == 1
    summary = _store(service).summary()
    assert summary["damaged"] == 1 and summary["by_status"] == {"undecodable": 1}
    # It is not verified; it has a result, so it is neither never checked nor due.
    assert (summary["verified_current"], summary["undecodable"]) == (0, 1)
    assert summary["current_results"] == 1 and summary["never_verified"] == 2
    assert _due(service, files[0]) == 0
    assert summary_text(summary).startswith("Verified 0 of 3 files · 1 can't be decoded")
    assert "damaged" not in summary_text(summary)
    record = read_projected_audit(service.session_factory, "decode_verify", None, {})
    assert record is not None and record.found == 1
    assert "1 current result" in record.summary


def test_verified_means_decoded_to_its_end_and_checked_whole(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One file of each kind: the numbers shown add up to the files in scope."""

    service, music, files, _ = library
    more = [_track(music / "Other" / f"0{n} More.mp3", title=f"More {n}", number=n) for n in (4, 5)]
    service.scan(selected_files=more)
    kinds = {
        files[0]: DecodeMeasurement(
            status="decoded", codec="mp3", decoded_seconds=4.0, stream_state="checked"
        ),
        files[1]: DecodeMeasurement(status="undecodable", codec="mp3", error="no audio decoded"),
        files[2]: DecodeMeasurement(
            status="decoded", codec="mp3", decoded_seconds=4.0, stream_state="partial"
        ),
        more[0]: DecodeMeasurement(
            status="decoded",
            codec="mp3",
            decoded_seconds=60.0,
            decode_errors=900,
            stream_state="checked",
        ),
    }

    def verify(path: str, **_options: Any) -> Any:
        if Path(path) == more[1]:
            return path, None, None, "unavailable"
        info = Path(path).stat()
        identity = (int(info.st_size), int(info.st_mtime_ns))
        return path, kinds[Path(path)].document(), identity, None

    monkeypatch.setattr(decode_verify_runs, "verify_detached", verify)
    said: list[str] = []
    result = service.audit_decodes(progress=lambda _done, _total, text: said.append(text))
    assert result["by_status"] == {
        "damaged": 1,
        "decoded_not_fully_checked": 1,
        "unavailable": 1,
        "undecodable": 1,
        "verified": 1,
    }
    assert result_text(result) == (
        "Verified 2 files. 1 file was decoded but not fully checked for glitches. 1 file could "
        "not be found (moved, deleted or its drive is offline). 1 damaged. 1 can't be decoded. "
        "1 file couldn't be checked yet; Continue tries it again. No file changed."
    )
    # Review T1008k: the file not there is not done; Continue looks for it again.
    assert said[-1] == "Checked 4 of 5 files." and not any("Verified" in text for text in said)
    summary = _store(service).summary()
    assert summary["verified_current"] == 2 and summary["undecodable"] == 1
    assert summary_text(summary).startswith(
        "Verified 2 of 5 files · 1 decoded, not fully checked for glitches · 1 damaged · 1 can't "
        "be decoded"
    )
    assert summary["in_scope"] == (
        summary["verified_current"]
        + summary["not_fully_checked"]
        + summary["undecodable"]
        + summary["changed_since_verified"]
        + summary["never_verified"]
    )
    # Home's line and Analytics' bars have the same kinds.
    facts = health_decode(service.session_factory)
    assert facts.line == "2 files failed the full decode check (1 can't be decoded)"
    (metric,) = compute_metrics(service.session_factory, ["decode_check"]).metrics
    assert {row.key: row.values[0] for row in metric.rows} == {
        "damaged": 1.0,
        "decoded_not_fully_checked": 1.0,
        "undecodable": 1.0,
        "verified": 1.0,
    }
    assert {row.label for row in metric.rows} >= {
        "Verified",
        "Decoded, not fully checked",
        "Can't be decoded",
    }


# -- review T1008d ------------------------------------------------------------------------------


@pytest.mark.parametrize("earlier", [False, True], ids=["fresh", "with a result"])
def test_a_named_check_of_a_file_that_changed_meanwhile_is_no_result(
    library: Any, monkeypatch: pytest.MonkeyPatch, earlier: bool
) -> None:
    """Whatever the decode found is about bytes that are no longer there: no verdict, and no
    Replace from backup for the file now at that path."""

    service, _music, files, _ = library
    path = files[0]
    if earlier:
        _store(service).put_many([_stored(path, version=VERIFY_VERSION, warnings=0)])

    def changed_while_decoded(source: Path, **_options: Any) -> DecodeMeasurement:
        with source.open("ab") as stream:
            stream.write(b"synthetic new bytes")
        return DecodeMeasurement(status="undecodable", codec="mp3", error="no audio decoded")

    monkeypatch.setattr(decode_verify, "verify_file", changed_while_decoded)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    result = service.check_decodes([path], reverify=True)
    (item,) = result["results"]
    assert result["stored"] == 0 and item["not_stored"] == "changed_during_verification"
    assert item["status"] is None and "next_step" not in item and "findings" not in item
    assert (_row(service, path) is None) is not earlier


@pytest.mark.parametrize("verdict_of", ["verified", "attention", "damaged"])
def test_an_earlier_mp3_result_without_the_stream_check_is_not_fully_checked(
    library: Any, verdict_of: str
) -> None:
    """Its decode result stays current (it is not decoded again for it), but its glitch check was
    never done, so it is none of the verified files and Home does not say All good for it."""

    service, _music, files, _ = library
    measurement = DecodeMeasurement(
        status="decoded",
        codec="mp3",
        header_seconds=120.0,
        decoded_seconds=120.0,
        dropouts=1 if verdict_of == "attention" else 0,
        decode_errors=900 if verdict_of == "damaged" else 0,
        version=EARLIER_VERSION,
    )
    entry = _entry(files[0], measurement)
    assert entry.judgement.verdict == verdict_of
    _store(service).put_many([entry])
    summary = _store(service).summary()
    assert (summary["current_results"], summary["verified_current"]) == (1, 0)
    assert summary["not_fully_checked"] == 1 and summary["glitch_check"] == {"mp3": 1, "checked": 0}
    expected = "decoded_not_fully_checked" if verdict_of == "verified" else verdict_of
    assert summary["by_status"] == {expected: 1}
    assert summary_text(summary).startswith(
        "Verified 0 of 3 files · 1 decoded, not fully checked for glitches"
    )
    assert _due(service, files[0]) == 0  # no warnings: not decoded again by default
    if verdict_of == "verified":
        assert _home(service).state == "hidden"
        (metric,) = compute_metrics(service.session_factory, ["decode_check"]).metrics
        assert {row.key: row.values[0] for row in metric.rows} == {"decoded_not_fully_checked": 1.0}


def test_earlier_results_of_other_formats_were_checked_whole(library: Any) -> None:
    """The stream check is for MP3 only: an earlier FLAC result was checked whole."""

    service, _music, files, _ = library
    measurement = DecodeMeasurement(
        status="decoded",
        codec="flac",
        header_seconds=120.0,
        decoded_seconds=120.0,
        md5="match",
        version=EARLIER_VERSION,
    )
    _store(service).put_many([_entry(files[0], measurement)])
    summary = _store(service).summary()
    assert (summary["verified_current"], summary["not_fully_checked"]) == (1, 0)
    assert _home(service).detail.endswith("· 1 of 3 files verified")


def test_the_label_leaves_out_what_cannot_be_decoded() -> None:
    counts = {"selected": 9, "processed": 9, "stored": 9, "by_status": {"undecodable": 3}}
    done = result_text({"status": "completed", **counts})
    assert done == "Verified 6 files. 3 can't be decoded. No file changed."
    ended = result_text({"status": "stopped", **counts})
    assert ended.startswith("Cancelled after 6 files; ") and "3 can't be decoded." in ended
