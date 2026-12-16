"""0.8.64: a decode that was not completed is no result (review T1008b).

A decoder that could not start, stopped midway, ran out of time or could not read the file to its
end says nothing about the audio. The check stored such a run as Verified, "worth a look", Damaged
or "can't be decoded", by how much had come out; now it is not stored (the file stays to be
checked, and an earlier result of the same bytes stays), and the run says so. ffmpeg ends with exit
code 0 after a read error (measured with a dropped connection), so its messages are read as well.
What ffmpeg itself finds undecodable is a result as before. Synthetic files; a temporary library.
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio.test_v0864_stream_limits import FFMPEG, _encode, needs_ffmpeg
from tests.unit.automation.test_v0864_glitch_recheck import _stored, library

from beatneat.application.decode_damage import held_keys
from beatneat.audio import decode_verify
from beatneat.audio.quality_analysis import _Run
from beatneat.automation import decode_verify_runs
from beatneat.db.decode_verify_repository import (
    DecodeVerifyStore,
    VerificationEntry,
    verification_key,
)
from beatneat.domain.decode_verify import (
    EARLIER_VERSION,
    VERIFY_VERSION,
    DecodeMeasurement,
    verdict,
)
from beatneat.ui.decode_verify_dialog import result_text, summary_text

__all__ = ["library"]


def _row(service: Any, path: Path) -> Any:
    key = verification_key(path)
    return DecodeVerifyStore(service.session_factory).get_many([key]).get(key)


def _due(service: Any, path: Path) -> int:
    return int(service.audit_decodes(paths=[path], count_only=True)["selected"])


def _partial(seconds: float, **run: Any) -> Any:
    def decode(*_arguments: Any, on_stdout: Any, **_options: Any) -> _Run:
        on_stdout(b"\x01\x7f" * int(44_100 * 2 * seconds))
        return _Run(**run)

    return decode


def _cannot_start(*_arguments: Any, **_options: Any) -> _Run:
    raise FileNotFoundError("synthetic missing executable")


_FAILED_RUNS = {
    "exit 1 midway": _partial(2.0, returncode=1),
    "crash midway": _partial(2.0, returncode=3221225477),
    "read error, exit 0": _partial(2.0, returncode=0, read_error="I/O error"),
    "out of time": _partial(2.0, returncode=1, timed_out=True),
    "cannot start": _cannot_start,
    "crash at once": lambda *_a, **_o: _Run(returncode=3221225477),
    "rejects its arguments": lambda *_a, **_o: _Run(returncode=1, tail=["Unrecognized option"]),
    "file gone": lambda *_a, **_o: _Run(
        returncode=4294967294, read_error="No such file or directory"
    ),
}


@needs_ffmpeg
@pytest.mark.parametrize("failure", sorted(_FAILED_RUNS))
def test_a_run_that_failed_is_not_stored(
    library: Any, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    service, _music, files, _ = library
    path = files[0]
    _encode(path, 44_100, 2, "-b:a", "128k")  # declares 2.4 seconds
    service.scan(selected_files=[path])
    monkeypatch.setattr(decode_verify, "_run", _FAILED_RUNS[failure])
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    result = service.audit_decodes(paths=[path])
    assert result["by_status"] == {"not_completed": 1} and result["stored"] == 0
    assert result["not_completed"] == 1 and result["kept_earlier"] == 0
    (item,) = result["failures"]
    assert item["status"] == "not_completed" and item["reason"]
    assert _row(service, path) is None and _due(service, path) == 1
    assert held_keys(service.session_factory, service._settings()) == frozenset()
    named = service.invoke("library.decode_verify.check", {"paths": [str(path)]})
    assert named["results"][0]["status"] is None and named["results"][0]["not_stored"]
    assert result_text(result) == (
        "Verified 0 files. 1 file could not be checked: the decode was not completed. "
        "No file changed."
    )


@needs_ffmpeg
@pytest.mark.parametrize("mode", ["missing", "all"])
@pytest.mark.parametrize("failure", sorted(_FAILED_RUNS))
@pytest.mark.parametrize("version", [EARLIER_VERSION, VERIFY_VERSION])
def test_a_failed_run_never_replaces_a_result(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str, failure: str, version: str
) -> None:
    service, _music, files, _ = library
    path = files[0]
    DecodeVerifyStore(service.session_factory).put_many(
        [_stored(path, version=version, warnings=1)]
    )
    before = _row(service, path)
    due = _due(service, path)
    monkeypatch.setattr(decode_verify, "_run", _FAILED_RUNS[failure])
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    result = service.audit_decodes(mode=mode, paths=[path])
    after = _row(service, path)
    assert (after.status, after.version, after.verified_at) == (
        "verified",
        version,
        before.verified_at,
    )
    assert result["stored"] == 0 and _due(service, path) == due
    assert held_keys(service.session_factory, service._settings()) == frozenset()
    if mode == "all" or due:
        assert result["kept_earlier"] == 1
    again = service.invoke("library.decode_verify.check", {"paths": [str(path)], "reverify": True})
    assert again["stored"] == 0 and again["results"][0]["source"] == "stored"
    assert _row(service, path).verified_at == before.verified_at


@needs_ffmpeg
def test_what_ffmpeg_finds_undecodable_still_replaces_a_result(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A working decoder that opens the file and finds no audio: a result, also in a full check."""

    service, _music, files, _ = library
    path = files[0]
    path.write_bytes(b"This is not audio at all. " * 400)
    service.scan(selected_files=[path])
    DecodeVerifyStore(service.session_factory).put_many(
        [_stored(path, version=VERIFY_VERSION, warnings=0)]
    )
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    monkeypatch.setattr(decode_verify_runs, "resolve_ffmpeg", lambda _name: FFMPEG)
    assert service.audit_decodes(mode="all", paths=[path])["by_status"] == {"undecodable": 1}
    row = _row(service, path)
    assert row.status == "undecodable" and "could not decode any audio" in row.judgement.summary


@needs_ffmpeg
@pytest.mark.parametrize(
    ("content", "suffix", "status"),
    [
        (b"This is not audio at all. " * 400, ".mp3", "undecodable"),
        (b"This is not audio at all. " * 400, ".flac", "undecodable"),
        (b"This is not audio at all. " * 400, ".ogg", "undecodable"),
        (b"", ".mp3", "undecodable"),
        (bytes(50_000), ".m4a", "undecodable"),
        (None, ".mp3", "incomplete"),  # the file is not there
    ],
    ids=["mp3 text", "flac text", "ogg text", "empty", "m4a zeros", "gone"],
)
def test_ffmpegs_own_words_tell_bad_audio_from_a_failed_run(
    tmp_path: Path, content: bytes | None, suffix: str, status: str
) -> None:
    path = tmp_path / f"case{suffix}"
    if content is not None:
        path.write_bytes(content)
    measurement = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert measurement.status == status, measurement.error
    assert measurement.error


def test_another_program_in_ffmpegs_place_is_a_failed_run(tmp_path: Path) -> None:
    path = tmp_path / "case.mp3"
    path.write_bytes(bytes(1_000))
    measurement = decode_verify.verify_file(path, ffmpeg=sys.executable)
    assert measurement.status == "incomplete" and measurement.error


@pytest.mark.parametrize(
    ("lines", "read_error"),
    [
        # Recorded from ffmpeg 8.1 when a connection dropped midway: exit code 0, less audio.
        (["[in#0/mp3 @ 0000016e3c6b8580] Error during demuxing: I/O error"], "I/O error"),
        (["[in#0/flac @ 0x55d0] Error during demuxing: Input/output error"], "Input/output error"),
        (["[in#0 @ 000001f6] Error opening input: Permission denied"], "Permission denied"),
        (["Error opening input files: No such file or directory"], "No such file or directory"),
        (["SOURCE: Input/output error"], "Input/output error"),  # ffmpeg 4
        # A damaged container is a finding about the file.
        (
            ["[in#0/flac @ 0x1] Error during demuxing: Invalid data found when processing input"],
            None,
        ),
        (["[in#0 @ 0x1] Error opening input: Invalid data found when processing input"], None),
        (["SOURCE: Invalid data found when processing input"], None),
        # Text of the file that reads like one: metadata stands after spaces and a key.
        (["    title           : Error during demuxing: I/O error"], None),
        (["                    : [in#0/mp3 @ 0x1] Error during demuxing: I/O error"], None),
        (["Input #0, mp3, from 'Error opening input: I/O error.mp3':"], None),
        (["[mp3float @ 0x1] Header missing"], None),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_a_read_error_is_read_from_ffmpegs_own_lines(
    lines: list[str], read_error: str | None
) -> None:
    """A real child process in ffmpeg's place writes the lines and ends well."""

    source = "C:/Music/Error opening input I-O error.mp3"
    said = [line.replace("SOURCE", source) for line in lines]
    script = (
        "import sys; sys.stdout.buffer.write(bytes(4000)); "
        f"[print(line, file=sys.stderr) for line in {said!r}]"
    )
    received: list[int] = []
    run = decode_verify._run(
        [sys.executable, "-c", script, "-i", source],
        timeout=60.0,
        max_stdout=0,
        is_cancelled=None,
        on_stdout=lambda chunk: received.append(len(chunk)),
    )
    assert run.returncode == 0 and sum(received) == 4_000
    assert run.read_error == read_error


@needs_ffmpeg
def test_a_file_whose_tags_and_name_read_like_an_error_is_checked(tmp_path: Path) -> None:
    title = "title=[in#0/mp3 @ 0x1] Error during demuxing: I/O error"
    _encode(tmp_path / "quiet.mp3", 44_100, 2, "-b:a", "128k", "-metadata", title)
    path = tmp_path / "Error opening input I-O error.mp3"
    shutil.copyfile(tmp_path / "quiet.mp3", path)
    measurement = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert measurement.status == "decoded" and measurement.completed


def test_an_incomplete_measurement_cannot_be_stored(library: Any) -> None:
    service, _music, files, _ = library
    measurement = DecodeMeasurement(status="incomplete", codec="mp3", error="it failed")
    judged = verdict(measurement)
    assert judged.verdict == "decoder_missing" and judged.summary == "Not checked: it failed"
    assert DecodeMeasurement.from_document(measurement.document()) == measurement
    with pytest.raises(ValueError, match="not completed"):
        DecodeVerifyStore(service.session_factory).put_many(
            [VerificationEntry(str(files[0]), 1, 1, measurement, judged, "standard")]
        )


# -- Continue ------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["missing", "all"])
def test_continue_goes_on_after_a_file_that_could_not_be_checked(
    library: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    service, _music, files, decoder = library
    paths = sorted(files[:2])
    DecodeVerifyStore(service.session_factory).put_many(
        [_stored(path, version=EARLIER_VERSION, warnings=1) for path in paths]
    )
    service.operation_runs.background = True
    entered, release = threading.Event(), threading.Event()

    def fail_first(path: str, **options: Any) -> Any:
        raw = decoder(path, **options)
        if len(decoder.calls) == 1:
            raw[1]["error"] = "a synthetic incomplete result"
            entered.set()
            assert release.wait(15)
        return raw

    def settle(run_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            run = service.get_operation_run(run_id, items_limit=0, wait_seconds=0.5)
            if run["status"] not in {"queued", "running"}:
                return dict(run)
        pytest.fail("The synthetic decode run did not settle.")

    monkeypatch.setattr(decode_verify_runs, "verify_detached", fail_first)
    run = service.submit_operation_run(
        "library.decode_verify.audit",
        {"paths": [str(path) for path in paths], "limit": 2, "mode": mode},
    )
    try:
        assert entered.wait(10)
        service.pause_operation_run(run["run_id"])
    finally:
        release.set()
    paused = settle(run["run_id"])
    assert paused["status"] == "paused"
    assert paused["result"]["processed"] == paused["result"]["kept_earlier"] == 1
    service.resume_operation_run(run["run_id"])
    resumed = settle(run["run_id"])
    assert resumed["status"] == "completed" and resumed["segment"] == 2
    # The run's scope was both; the failed one was not tried twice in the other's place.
    assert decoder.calls == [str(path) for path in paths]
    assert _row(service, paths[0]).version == EARLIER_VERSION
    assert _row(service, paths[1]).version == VERIFY_VERSION
    # And it is still due for the next audit.
    assert _due(service, paths[0]) == 1 and _due(service, paths[1]) == 0


# -- what is counted as checked ------------------------------------------------------------------


def _decoding(state: str | None, **values: Any) -> Any:
    def decode(path: str, **_options: Any) -> Any:
        measurement = DecodeMeasurement(
            status="decoded", codec="mp3", decoded_seconds=4.0, stream_state=state, **values
        )
        info = Path(path).stat()
        return path, measurement.document(), (int(info.st_size), int(info.st_mtime_ns)), None

    return decode


@pytest.mark.parametrize("state", ["partial", "too_large", "too_slow", "unwalkable", "unread"])
def test_a_stream_not_walked_whole_is_never_counted_as_checked(
    library: Any, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    service, _music, files, _ = library
    path = files[0]
    store = DecodeVerifyStore(service.session_factory)
    store.put_many([_stored(path, version=EARLIER_VERSION, warnings=1)])
    monkeypatch.setattr(decode_verify_runs, "verify_detached", _decoding(state))
    result = service.audit_decodes(paths=[path])
    assert result["by_status"] == {"decoded_not_fully_checked": 1}
    assert result["glitch_recheck"] == 0 and result["recheck_incomplete"] == 1
    assert result["not_fully_checked"] == 1
    assert result_text(result) == (
        "Verified 0 files. 1 file was decoded but not fully checked for glitches. No file changed."
    )
    row = _row(service, path)
    assert row.judgement.findings[0].severity == "note"
    assert row.judgement.summary.startswith("No damage found; ")
    # A file that could not be read for it is tried again; the others would only say the same.
    assert _due(service, path) == (1 if state == "unread" else 0)
    summary = store.summary()
    assert summary["not_fully_checked"] == 1
    assert summary["by_status"] == {"decoded_not_fully_checked": 1}
    assert summary["glitch_check"] == {"mp3": 1, "checked": 0}
    text = summary_text(summary)
    assert text.startswith("Verified 0 of 3 files")
    assert "1 decoded, not fully checked for glitches" in text
    assert "checked for glitches: 0 of 1 MP3 files" in text


def test_a_stream_walked_whole_is_counted(library: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    service, _music, files, _ = library
    store = DecodeVerifyStore(service.session_factory)
    store.put_many([_stored(files[0], version=EARLIER_VERSION, warnings=1)])
    monkeypatch.setattr(
        decode_verify_runs, "verify_detached", _decoding("checked", stream_frames=150)
    )
    result = service.audit_decodes(paths=[files[0]])
    assert result["by_status"] == {"verified": 1} and result["glitch_recheck"] == 1
    assert result["recheck_incomplete"] == 0 and result["not_fully_checked"] == 0
    # An earlier result that was never stream-checked stays current, but is not checked whole.
    store.put_many([_stored(files[1], version=EARLIER_VERSION, warnings=0)])
    summary = store.summary()
    assert summary["by_status"] == {"decoded_not_fully_checked": 1, "verified": 1}
    assert (summary["verified_current"], summary["not_fully_checked"]) == (1, 1)
    assert summary["glitch_check"] == {"mp3": 2, "checked": 1}
    assert "checked for glitches: 1 of 2 MP3 files" in summary_text(summary)
