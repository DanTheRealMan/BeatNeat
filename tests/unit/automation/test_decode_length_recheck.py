"""Only saved clean decodes that could have lost a declared duration need another read."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0864_glitch_recheck import _stored, library

from beatneat.audio import decode_verify
from beatneat.audio.quality_analysis import _Run
from beatneat.audio.synthetic_media import write_matroska
from beatneat.automation import decode_verify_runs
from beatneat.db.decode_verify_repository import (
    DecodeVerifyStore,
    Observed,
    VerificationEntry,
    verification_key,
)
from beatneat.domain.decode_verify import DecodeMeasurement, verdict

__all__ = ["library"]


def _saved(
    path: Path,
    *,
    version: str = "decode-verify-v2",
    length: float | None = None,
    codec: str | None = None,
    errors: int = 0,
) -> VerificationEntry:
    old = DecodeMeasurement(
        status="decoded",
        codec=codec,
        header_seconds=length,
        decoded_seconds=0.5,
        version=version,
        decode_errors=errors,
    )
    info = path.stat()
    return VerificationEntry(
        str(path), info.st_size, info.st_mtime_ns, old, verdict(old), "standard"
    )


def test_only_the_affected_earlier_verified_headers_are_checked_once(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, mp3s, _decoder = library
    wavpack = music / "one.WV"
    fixture = Path(__file__).parents[1] / "audio" / "fixtures" / "tone-hybrid.wv"
    wavpack.write_bytes(fixture.read_bytes())
    mkv = write_matroska(music / "two.MKV")
    mka = write_matroska(music / "three.mka")
    webm = write_matroska(music / "four.webm", doc_type="webm")
    expected = [wavpack, mkv, mka, webm]
    known = write_matroska(music / "known.mka")
    live = write_matroska(music / "live.webm", doc_type="webm", duration=False)
    flagged = write_matroska(music / "flagged.mka")
    service.scan(selected_files=[*expected, known, live, flagged])
    store = DecodeVerifyStore(service.session_factory)
    store.put_many(
        [
            _saved(wavpack),
            _saved(mkv, version="decode-verify-v1"),
            _saved(mka),
            _saved(webm),
            _saved(known, length=0.5, codec="wav"),
            _saved(live, codec="wav"),
            _saved(flagged, errors=3),
            *(_saved(path) for path in mp3s),
        ]
    )
    counted = service.audit_decodes(count_only=True)
    assert counted["selected"] == 4 and counted["already_current"] == 6
    assert set(counted["sample"]) == set(map(str, expected))
    assert counted["header_recheck"] == 4
    dated = service.audit_decodes(mode="not_verified_since", since="2000-01-01", count_only=True)
    assert dated["selected"] == 4
    rows = service.decode_findings(statuses=["verified"])["items"]
    marked = {row["path"] for row in rows if row.get("header_recheck")}
    assert marked == set(map(str, expected))

    calls: list[str] = []

    def play(path: str, **_options: Any) -> Any:
        calls.append(path)
        info = Path(path).stat()
        # One file still has no readable length. It does not stay due forever.
        seconds = None if path == str(webm) else 7.0
        result = DecodeMeasurement(status="decoded", header_seconds=seconds, decoded_seconds=0.5)
        return path, result.document(), (info.st_size, info.st_mtime_ns), None

    monkeypatch.setattr(decode_verify_runs, "verify_detached", play)
    named = service.check_decodes([known, wavpack])
    assert [item["source"] for item in named["results"]] == ["stored", "decoded"]
    assert named["results"][1]["status"] == "damaged"
    checked = service.audit_decodes()
    assert checked["stored"] == 3 and checked["recheck_incomplete"] == 0
    assert checked["by_status"] == {"damaged": 2, "verified": 1}
    assert len(calls) == 4 and set(calls) == set(map(str, expected))
    assert service.audit_decodes(count_only=True)["selected"] == 0
    assert not store.recheck_reasons()
    assert (
        store.get_many([verification_key(flagged)])[verification_key(flagged)].status == "damaged"
    )


def test_an_unfinished_duration_recheck_keeps_the_old_result_due(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, _, _ = library
    path = write_matroska(music / "short.mka")
    service.scan(selected_files=[path])
    store = DecodeVerifyStore(service.session_factory)
    store.put_many([_saved(path)])
    key = verification_key(path)
    old = store.get_many([key])[key]

    def fail(path: str, **_options: Any) -> Any:
        info = Path(path).stat()
        failed = DecodeMeasurement(status="incomplete", error="decoder stopped")
        return path, failed.document(), (info.st_size, info.st_mtime_ns), None

    monkeypatch.setattr(decode_verify_runs, "verify_detached", fail)
    result = service.audit_decodes(paths=[path])
    assert result["kept_earlier"] == 1 and result["stored"] == 0
    assert service.check_decodes([path])["results"][0]["not_stored"]
    assert store.get_many([key])[key] == old
    assert service.audit_decodes(paths=[path], count_only=True)["selected"] == 1


@pytest.mark.parametrize("named", [True, False])
@pytest.mark.parametrize("kind", ["duration", "glitch"])
def test_a_second_matching_decode_can_replace_an_earlier_verified_result(
    library: Any, monkeypatch: pytest.MonkeyPatch, named: bool, kind: str
) -> None:
    service, music, files, _ = library
    store = DecodeVerifyStore(service.session_factory)
    if kind == "duration":
        path = write_matroska(music / "short.mka")
        service.scan(selected_files=[path])
        store.put_many([_saved(path)])
    else:
        path = files[0]
        store.put_many([_stored(path, version="decode-verify-v1", warnings=1)])
    calls = []

    def no_audio(*_args: Any, **_options: Any) -> _Run:
        calls.append(path)
        return _Run(opened=True, no_audio=True, returncode=1)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    monkeypatch.setattr(decode_verify, "_run", no_audio)
    if named:
        result = service.check_decodes([path])
        assert result["results"][0]["status"] == "undecodable"
    else:
        result = service.audit_decodes(paths=[path])
        assert result["by_status"] == {"undecodable": 1}
    assert result["stored"] == 1 and calls == [path, path]
    key = verification_key(path)
    assert store.get_many([key])[key].status == "undecodable"
    assert service.audit_decodes(paths=[path], count_only=True)["selected"] == 0


@pytest.mark.parametrize(
    "second", ["plays", "timeout", "changed", "unreadable", "crash", "missing"]
)
def test_a_second_attempt_that_cannot_confirm_no_audio_keeps_the_old_result(
    library: Any, monkeypatch: pytest.MonkeyPatch, second: str
) -> None:
    service, music, _, _ = library
    path = write_matroska(music / "short.mka")
    service.scan(selected_files=[path])
    store = DecodeVerifyStore(service.session_factory)
    store.put_many([_saved(path)])
    key = verification_key(path)
    before = store.get_many([key])[key]
    calls = []

    def decode(*_args: Any, **options: Any) -> _Run:
        calls.append(path)
        if len(calls) == 2:
            if second == "plays":
                options["on_stdout"](bytes(8000))
                return _Run(opened=True, returncode=0)
            if second == "timeout":
                return _Run(opened=True, no_audio=True, timed_out=True, returncode=1)
            if second == "unreadable":
                return _Run(no_audio=True, read_error="Permission denied", returncode=1)
            if second == "crash":
                return _Run(no_audio=True, returncode=0xC0000005)
            if second == "missing":
                raise FileNotFoundError("The synthetic decoder is missing")
            with path.open("ab") as stream:
                stream.write(b"changed")
        return _Run(opened=True, no_audio=True, returncode=1)

    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    monkeypatch.setattr(decode_verify, "_run", decode)
    result = service.audit_decodes(paths=[path])
    assert calls == [path, path]
    assert result["stored"] == 0 and result["failures"][0]["reason"]
    assert store.get_many([key])[key] == before
    assert service.audit_decodes(paths=[path], count_only=True)["selected"] == 1


@pytest.mark.parametrize("problem", ["missing row", "stale row", "in use"])
def test_a_confirmation_requires_a_readable_file_with_the_library_size_and_date(
    library: Any, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    service, music, _, _ = library
    path = write_matroska(music / "short.mka")
    service.scan(selected_files=[path])
    store = DecodeVerifyStore(service.session_factory)
    store.put_many([_saved(path)])
    key = verification_key(path)
    before = store.get_many([key])[key]
    calls = []

    def in_use(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("The file is in use")

    def no_audio(*_args: Any, **_kwargs: Any) -> _Run:
        calls.append(path)
        return _Run(opened=True, no_audio=True, returncode=1)

    if problem == "in use":
        monkeypatch.setattr(decode_verify_runs, "open", in_use, raising=False)
    else:
        observed = Observed(None if problem == "missing row" else (1, 1), None)
        monkeypatch.setattr(DecodeVerifyStore, "observe", lambda *_args, **_kwargs: {key: observed})
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode_verify.verify_detached)
    monkeypatch.setattr(decode_verify, "_run", no_audio)
    result = service.check_decodes([path])
    assert calls == [path]
    assert result["stored"] == 0 and result["results"][0]["not_stored"]
    assert store.get_many([key])[key] == before
    assert service.audit_decodes(paths=[path], count_only=True)["selected"] == 1
