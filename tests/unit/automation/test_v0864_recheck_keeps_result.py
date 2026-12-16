"""0.8.64: a targeted re-check that could not take place keeps the earlier result and stays due
(review T1008).

The re-check of an earlier version's result replaced it with whatever came out: without ffmpeg,
``decoder_missing``, which the next run does not select, so a verified file lost its result and was
never checked. Now a re-check replaces a result only by a measurement that was completed; a run
without a decoder never replaces a completed result of the same bytes. A temporary library only.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0864_glitch_recheck import _stored, library

from beatneat.audio import decode_verify
from beatneat.audio.quality_analysis import AnalysisCancelled
from beatneat.automation import decode_verify_runs
from beatneat.db.decode_verify_repository import DecodeVerifyStore, verification_key
from beatneat.domain.decode_verify import (
    EARLIER_VERSION,
    VERIFY_VERSION,
    DecodeMeasurement,
)

__all__ = ["library"]  # the temporary library with its fake decoder, as a fixture here too


def _row(service: Any, path: Path) -> Any:
    key = verification_key(path)
    return DecodeVerifyStore(service.session_factory).get_many([key])[key]


def _due(service: Any, path: Path) -> int:
    return int(service.audit_decodes(paths=[path], count_only=True)["selected"])


def _decoder(outcome: str, real: Any) -> tuple[str | None, Any]:
    """(the ffmpeg the run resolves, the verify_detached it uses) for one way of failing."""

    if outcome == "absent":
        return None, real
    if outcome == "cannot start":
        return str(Path(sys.executable).with_name("no-such-ffmpeg.exe")), real
    if outcome == "fails at once":  # a program that rejects ffmpeg's arguments
        return sys.executable, real

    def midway(path: str, ffmpeg: str | None, timeout_seconds: float | None = None) -> Any:
        info = Path(path).stat()
        measurement = DecodeMeasurement(
            status="incomplete",
            codec="mp3",
            header_seconds=120.0,
            decoded_seconds=20.0,
            error="ffmpeg ended with exit code 1 before the decode was complete",
        )
        return path, measurement.document(), (int(info.st_size), int(info.st_mtime_ns)), None

    return "ffmpeg", midway


@pytest.mark.parametrize("outcome", ["absent", "cannot start", "fails at once", "fails midway"])
def test_a_recheck_that_fails_keeps_the_result_and_stays_due(
    library: Any, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    service, _music, files, decoder = library
    path = files[0]
    DecodeVerifyStore(service.session_factory).put_many(
        [_stored(path, version=EARLIER_VERSION, warnings=1)]
    )
    before = _row(service, path)
    ffmpeg, verify = _decoder(outcome, decode_verify.verify_detached)
    with monkeypatch.context() as patch:
        patch.setattr(decode_verify_runs, "resolve_ffmpeg", lambda _name: ffmpeg)
        patch.setattr(decode_verify_runs, "verify_detached", verify)
        result = service.audit_decodes(paths=[path])
        assert result["processed"] == 1 and result["stored"] == 0
        assert result["kept_earlier"] == 1
        # It was due and could not be done: it is not among those checked again.
        assert result["selected"] == 1 and result["glitch_recheck"] == 0
        (failure,) = result["failures"]
        assert failure["path"] == str(path) and failure["status"] == "kept_earlier_result"
        assert failure["reason"]
        named = service.invoke("library.decode_verify.check", {"paths": [str(path)]})
        (item,) = named["results"]
        assert item["source"] == "stored" and item["status"] == "verified"
        assert item["not_stored"] and named["stored"] == 0
    after = _row(service, path)
    assert (after.version, after.status, after.verified_at) == (
        EARLIER_VERSION,
        "verified",
        before.verified_at,
    )
    assert _due(service, path) == 1
    # The next run that can decode replaces it, and it is due no more.
    assert service.audit_decodes(paths=[path])["stored"] == 1
    assert _row(service, path).version == VERIFY_VERSION and _due(service, path) == 0
    assert decoder.calls == [str(path)]


def test_a_recheck_cancelled_in_the_middle_of_a_file_stays_due(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, _ = library
    path = files[0]
    DecodeVerifyStore(service.session_factory).put_many(
        [_stored(path, version=EARLIER_VERSION, warnings=1)]
    )

    def cancelled(*_arguments: Any, **_options: Any) -> Any:
        raise AnalysisCancelled("Cancelled while decoding.")

    with monkeypatch.context() as patch:
        patch.setattr(decode_verify, "verify_file", cancelled)
        patch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
        assert service.audit_decodes(paths=[path])["stored"] == 0
    assert _row(service, path).version == EARLIER_VERSION and _due(service, path) == 1


def test_a_cancelled_run_leaves_the_files_it_did_not_reach_due(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files, decoder = library
    paths = files[:2]
    DecodeVerifyStore(service.session_factory).put_many(
        [_stored(path, version=EARLIER_VERSION, warnings=1) for path in paths]
    )
    cancelled = False

    def verify_one(path: str, **options: Any) -> Any:
        nonlocal cancelled
        result = decoder(path, **options)
        cancelled = True
        return result

    with monkeypatch.context() as patch:
        patch.setattr(decode_verify_runs, "verify_detached", verify_one)
        result = service.audit_decodes(paths=paths, is_cancelled=lambda: cancelled)
    assert result["cancelled"] and result["stored"] == 1
    assert _row(service, paths[0]).version == VERIFY_VERSION
    assert _row(service, paths[1]).version == EARLIER_VERSION
    assert service.audit_decodes(paths=paths)["stored"] == 1
    assert service.audit_decodes(paths=paths, count_only=True)["selected"] == 0


def test_a_run_without_a_decoder_never_replaces_a_completed_result(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever the run: "every file again" without ffmpeg would have wiped every result."""

    service, _music, files, _ = library
    assert service.audit_decodes()["stored"] == 3
    monkeypatch.setattr(decode_verify_runs, "resolve_ffmpeg", lambda _name: None)
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    result = service.audit_decodes(mode="all")
    assert result["stored"] == 0 and result["kept_earlier"] == 3
    assert {_row(service, path).status for path in files} == {"verified"}
    # A file without a completed result of these bytes has none now either: it stays to be checked.
    with files[2].open("ab") as stream:
        stream.write(b"\x00" * 10)
    service.scan(selected_files=[files[2]])
    before = _row(service, files[2])
    assert service.audit_decodes()["by_status"] == {"not_completed": 1}
    assert _row(service, files[2]) == before  # the one of the former bytes
    assert service.audit_decodes(paths=[files[2]], count_only=True)["selected"] == 1


def test_a_file_that_no_longer_decodes_is_said_by_a_full_check(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kept result is the targeted re-check's only: every file again still replaces a verified
    result by "can't be decoded" (bytes gone bad under the same size and date)."""

    service, _music, files, _ = library
    service.audit_decodes()

    def rotten(path: str, ffmpeg: str | None, timeout_seconds: float | None = None) -> Any:
        info = Path(path).stat()
        measurement = DecodeMeasurement(status="undecodable", codec="mp3", error="no audio")
        return path, measurement.document(), (int(info.st_size), int(info.st_mtime_ns)), None

    monkeypatch.setattr(decode_verify_runs, "verify_detached", rotten)
    assert service.audit_decodes(mode="all")["by_status"] == {"undecodable": 3}
    assert {_row(service, path).status for path in files} == {"undecodable"}
