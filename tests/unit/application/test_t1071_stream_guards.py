"""File retirement may only discard data the transaction is allowed to replace."""

from __future__ import annotations

import os
import struct
import sys
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.automation.test_kodi_album_cover_files import _execute, _preview, _undo
from tests.unit.automation.test_review_album_cover_recovery import OLD

from beatneat.application import sidecar_streams as streams


def _add_stream(path: Path, key: str, data: bytes) -> Path:
    stream = path.with_name(f"{path.name}:{key}")
    try:
        stream.write_bytes(data)
    except OSError:
        pytest.skip("Temporary volume does not support named streams")
    assert stream.read_bytes() == data
    return stream


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named streams")
@pytest.mark.parametrize("when", ["preview", "execute", "undo"])
def test_do_not_write_or_consume_the_receipt_when_another_program_added_data(tmp_path, when):
    service, track, device, new = saved_album(tmp_path)
    with closing(service):
        target = track.parent / "folder.jpg"
        target.write_bytes(OLD)
        if when != "preview":
            token = _preview(service, track, device, True)["confirmation_id"]
            if when == "undo":
                _execute(service, token)
        unchanged = target.stat()
        note = _add_stream(target, "credit", b"Credit the photographer")
        # Normal revision checks see the original JPEG and timestamp.
        os.utime(target, ns=(unchanged.st_atime_ns, unchanged.st_mtime_ns))
        old = target.stat()
        with pytest.raises(ValueError, match=r"folder\.jpg.*extra data from another program"):
            if when == "preview":
                _preview(service, track, device, True)
            else:
                (_undo if when == "undo" else _execute)(service, token)
        assert os.path.samestat(target.stat(), old)
        assert target.read_bytes() == (new if when == "undo" else OLD)
        assert note.read_bytes() == b"Credit the photographer"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named streams")
@pytest.mark.parametrize(
    ("key", "data"), [("Zone.Identifier", b"[ZoneTransfer]\r\nZoneId=3"), ("empty", b"")]
)
def test_download_marker_or_empty_stream_does_not_prevent_write_and_undo(tmp_path, key, data):
    service, track, device, new = saved_album(tmp_path)
    with closing(service):
        target = track.parent / "folder.jpg"
        target.write_bytes(OLD)
        _add_stream(target, key, data)
        token = _preview(service, track, device, True)["confirmation_id"]
        _execute(service, token)
        assert target.read_bytes() == new
        _undo(service, token)
        assert target.read_bytes() == OLD


def _failure(code):
    def fail(_handle):
        error = OSError("Unavailable")
        error.winerror = code
        raise error

    return fail


@pytest.mark.parametrize("code", [1, 50, 87])
def test_shares_without_stream_support_do_not_require_an_inventory(monkeypatch, code):
    monkeypatch.setattr(streams, "_stream_list", _failure(code))
    monkeypatch.setattr(streams, "_supports_streams", _failure(50))
    assert not streams._has_extra_data(0)
    monkeypatch.setattr(streams, "_supports_streams", lambda _handle: False)
    assert not streams._has_extra_data(0)


@pytest.mark.parametrize("code", [1, 5, 50, 87, 234])
def test_an_unreadable_list_on_a_supporting_drive_fails_closed(monkeypatch, code):
    monkeypatch.setattr(streams, "_stream_list", _failure(code))
    monkeypatch.setattr(streams, "_supports_streams", lambda _handle: True)
    with pytest.raises(OSError):
        streams._has_extra_data(0)


def test_unavailable_share_is_not_assumed_to_lack_streams(monkeypatch):
    monkeypatch.setattr(streams, "_stream_list", _failure(5))
    monkeypatch.setattr(streams, "_supports_streams", _failure(50))
    with pytest.raises(OSError):
        streams._has_extra_data(0)


def _entry(name, size, *, more=False):
    label = name.encode("utf-16-le")
    end = (24 + len(label) + 7) & ~7
    return (struct.pack("<IIqq", end if more else 0, len(label), size, size) + label).ljust(
        end, b"\0"
    )


def test_inspect_the_whole_stream_list_and_only_exempt_the_exact_download_marker():
    prefix = _entry("::$DATA", 1024, more=True) + _entry(":Zone.Identifier:$DATA", 54, more=True)
    assert streams._contains_user_data(prefix + _entry(":Zone.Identifier.2:$DATA", 1))
    assert not streams._contains_user_data(prefix + _entry(":notes:$DATA", 0))
    with pytest.raises(OSError):
        streams._contains_user_data(prefix)
    with pytest.raises(OSError):
        streams._contains_user_data(prefix + _entry(":notes:$DATA", 42)[:25])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named streams")
def test_retirement_checks_the_streams_of_the_already_verified_file(tmp_path):
    from beatneat.application.companion_files import CompanionFileError
    from beatneat.application.plex_nfo_planning import read_sidecar_file
    from beatneat.application.plex_nfo_transactions import _retire

    target = tmp_path / "folder.jpg"
    target.write_bytes(OLD)
    note = _add_stream(target, "credit", b"Attribution")
    expected, _ = read_sidecar_file(target, maximum_bytes=len(OLD))
    with pytest.raises(CompanionFileError, match="extra data"):
        _retire(expected, "f" * 32)
    assert note.read_bytes() == b"Attribution"
    assert target.read_bytes() == OLD
