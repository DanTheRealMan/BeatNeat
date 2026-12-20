"""A failed local launch can explain itself without a server, listener or database client."""

import json
import os
import time

import pytest
import uvicorn
from tests.unit.db.test_newer_library import NOTICE, UNKNOWN, stamp

from beatneat import cli, tray_runtime
from beatneat.automation import desktop_server
from beatneat.automation.browser_review import broker
from beatneat.db.engine import create_database
from beatneat.installer.native_backup import packaged_revision
from beatneat.platform_paths import AppPaths

PORT = 19263
API = ["automation", "api", "--port", str(PORT)]


@pytest.fixture
def refused(tmp_path, monkeypatch, capsys):
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    monkeypatch.setattr(uvicorn.Server, "run", lambda _: pytest.fail("Unexpected listener"))
    stamp(paths.database_path)
    assert cli.main(API) == 2
    assert NOTICE in capsys.readouterr().err
    return paths


@pytest.mark.parametrize("action", ["open", "status"])
def test_review_clients_only_explain_a_missing_server_on_its_own_port(
    action, refused, monkeypatch, capsys
):
    def missing(*_args, **_kw):
        raise desktop_server.DesktopServerDisconnected("Server unavailable")

    monkeypatch.setattr(broker, "launch_from", missing)
    monkeypatch.setattr(broker, "call_from", missing)
    monkeypatch.setattr(broker, "open_launch", lambda _: pytest.fail("Unexpected browser"))
    command = ["automation", "review-browser", action, "--token", "test-key", "--url"]
    assert cli.main([*command, f"http://127.0.0.1:{PORT}"]) == 2
    assert NOTICE in capsys.readouterr().err
    assert cli.main([*command, f"http://127.0.0.1:{PORT + 1}"]) == 2
    assert NOTICE not in capsys.readouterr().err

    def permission(*_args, **_kw):
        raise desktop_server.DesktopServerRefused("Access refused", status=403)

    monkeypatch.setattr(broker, "launch_from", permission)
    monkeypatch.setattr(broker, "call_from", permission)
    assert cli.main([*command, f"http://127.0.0.1:{PORT}"]) == 2
    assert "Access refused" in capsys.readouterr().err


def status_control(monkeypatch, port=PORT):
    monkeypatch.setattr(tray_runtime, "installation_id", lambda _: "a" * 64)
    monkeypatch.setattr(tray_runtime.LocalProgram, "read", lambda _: None)
    monkeypatch.setattr(tray_runtime.LocalProgram, "port_free", lambda _: True)
    return tray_runtime.control_for(port, None)


def test_note_only_carries_numbers_and_expires_or_falls_back_on_bad_input(
    refused, monkeypatch, capsys
):
    from beatneat.application import library_version

    control = status_control(monkeypatch)

    def status():
        view = control.refresh()
        assert view.state == "stopped" and view.can_start and not view.can_stop
        tray_runtime._report(view, PORT, structured=False)
        return capsys.readouterr().out

    assert NOTICE in status()
    path = library_version.refusal_path(PORT)
    expected = {"kind": "newer_library", "stored": 9999, "packaged": int(packaged_revision()[:4])}
    assert json.loads(path.read_bytes()) == expected
    assert UNKNOWN not in path.read_text()
    for age in (901, -300):
        now = time.time() - age
        os.utime(path, (now, now))
        assert NOTICE not in status()
    for bad in (
        {},
        {"kind": "newer_library", "stored": 9999},
        {**expected, "extra": "untrusted"},
        {**expected, "kind": "different"},
        {**expected, "stored": True},
        {**expected, "packaged": 0},
        {**expected, "stored": 1},
        {**expected, "stored": 99999},
    ):
        path.write_text(json.dumps(bad))
        assert NOTICE not in status()
    for damaged in (b"not JSON", b"[" * 2048, b"\xff"):
        path.write_bytes(damaged)
        assert NOTICE not in status()
    path.unlink()
    assert NOTICE not in status()


def test_successful_api_start_removes_an_earlier_refusal(refused, monkeypatch):
    from beatneat.application import library_version

    note = library_version.refusal_path(PORT)
    assert note.is_file()
    refused.database_path.unlink()
    create_database(refused.database_path).dispose()
    started = []
    monkeypatch.setattr(uvicorn.Server, "run", lambda server: started.append(not note.exists()))
    assert cli.main(API) == 0
    assert started == [True] and not note.exists()


def test_damaged_library_cannot_reuse_an_earlier_refusal(refused, monkeypatch, capsys):
    from sqlalchemy.exc import DatabaseError

    refused.database_path.write_bytes(b"damaged database")
    with pytest.raises(DatabaseError):
        cli.main(API)
    assert NOTICE not in capsys.readouterr().err
    assert not status_control(monkeypatch).refresh().newer_library
