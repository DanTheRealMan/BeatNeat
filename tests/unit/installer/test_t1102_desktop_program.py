"""Exercise Windows program acquisition with only synthetic bytes and a loopback server."""

from __future__ import annotations

import errno
import hashlib
import os
from dataclasses import replace
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from urllib.request import OpenerDirector
from zipfile import ZipFile

import pytest

from beatneat.installer.environment import CommandResult
from beatneat.installer.programs import ProgramArchive
from beatneat.providers.http import UrllibTransport


def archive(*names: str) -> bytes:
    raw = BytesIO()
    with ZipFile(raw, "w") as bundle:
        for name in names:
            bundle.writestr("release/bin/" + name, ("synthetic " + name).encode())
        bundle.writestr("release/bin/other.dll", b"must not be extracted")
        bundle.writestr("release/bin/note.txt", b"ignored")
    return raw.getvalue()


def reviewed(body: bytes, version: str = "1.6.2") -> ProgramArchive:
    return ProgramArchive(
        "Test distributor",
        version,
        "Synthetic licence",
        "https://example.invalid/tool.zip",
        len(body),
        hashlib.sha256(body).hexdigest(),
    )


def test_installer_copies_with_a_cancellation_checkpoint_and_a_byte_proof(tmp_path):
    from beatneat.installer.program_archive import stage_program_binaries
    from beatneat.installer.transaction import StepFailed

    stage = tmp_path / "archive"
    stage.write_bytes(archive("fpcalc.exe"))
    created = {}
    target = tmp_path / "out"
    target.mkdir()
    with pytest.raises(StepFailed):
        stage_program_binaries(stage, target, ["fpcalc.exe"], cancelled=lambda: True)
    assert not list(target.iterdir())
    proofs = stage_program_binaries(stage, target, ["fpcalc.exe"], created=created.__setitem__)
    path = target / "fpcalc.exe"
    assert os.path.samestat(created[path], path.stat())
    assert proofs == {
        path.name: (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
    }


def test_installer_streaming_cancellation_propagates_into_the_request(
    tmp_path, make_env, monkeypatch
):
    from beatneat.installer.program_archive import fetch_program_archive
    from beatneat.installer.transaction import StepFailed

    pin = reviewed(archive("fpcalc.exe"))
    env = replace(make_env(), offline=False, sandbox=None)
    target = tmp_path / "download"
    stopped = False

    def wire(_self, request, receive):
        nonlocal stopped
        assert not request.is_cancelled()
        receive(b"partial")
        stopped = True
        assert request.is_cancelled()
        raise OSError("stopped")

    monkeypatch.setattr(UrllibTransport, "download", wire)
    with pytest.raises(StepFailed):
        fetch_program_archive(pin, target, env, lambda _: None, cancelled=lambda: stopped)
    assert stopped and not target.exists()


@pytest.fixture
def wire(tmp_path, monkeypatch):
    from beatneat.installer import desktop_program as programs

    response = {"body": archive("fpcalc.exe"), "requests": [], "probes": []}
    response["pin"] = reviewed(response["body"])
    response["data"] = tmp_path
    monkeypatch.setattr(programs, "_PLATFORM", "win32")
    monkeypatch.setattr(programs, "program_archive", lambda *_: response["pin"])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            response["requests"].append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(len(response["body"])))
            self.end_headers()
            self.wfile.write(response["body"])

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()

    def synthetic_wire(_opener, request, **_):
        assert request.full_url == response["pin"].url
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        connection.request("GET", "/tool.zip")
        return connection.getresponse()

    def synthetic_probe(argv, *, cwd, env, keep_running, **_):
        path = Path(argv[0])
        assert path.is_relative_to(tmp_path / "programs")
        assert cwd == path.parent and set(env) == {"SYSTEMROOT"}
        assert keep_running()
        assert path.read_bytes() == ("synthetic " + path.name).encode()
        assert list(argv[1:]) == ["-version"]
        response["probes"].append(path.name)
        version = response.get("version", response["pin"].version)
        return CommandResult(tuple(argv), 0, f"{path.stem} version {version}")

    monkeypatch.setattr(UrllibTransport, "_require_public_destination", lambda *_: ())
    monkeypatch.setattr(OpenerDirector, "open", synthetic_wire)
    monkeypatch.setattr(programs, "run_command", synthetic_probe)
    try:
        yield response
    finally:
        server.shutdown()
        thread.join(3)
        server.server_close()


def test_approved_archives_are_limited_to_supported_windows(monkeypatch):
    from beatneat.installer import desktop_program as programs

    monkeypatch.setattr(programs, "_PLATFORM", "win32")
    monkeypatch.setattr(programs.platform, "machine", lambda: "AMD64")
    assert programs.available_program("fpcalc").version == "1.6.2"
    assert programs.available_program("ffmpeg").size == 119_467_219
    assert programs.available_program("unexpected") is None
    monkeypatch.setattr(programs.platform, "machine", lambda: "arm64")
    assert programs.available_program("fpcalc") is None
    monkeypatch.setattr(programs, "_PLATFORM", "linux")
    assert programs.available_program("fpcalc") is None


@pytest.mark.allow_loopback
@pytest.mark.parametrize("name", ["fpcalc", "ffmpeg"])
def test_only_reviewed_binaries_are_kept_and_a_repeat_does_not_accumulate_copies(wire, name):
    from beatneat.installer import desktop_program as programs

    names = ["fpcalc.exe"] if name == "fpcalc" else ["ffmpeg.exe", "ffprobe.exe"]
    wire["body"] = archive(*names)
    wire["pin"] = reviewed(wire["body"], "1.6.2" if name == "fpcalc" else "9.1")
    first = programs.install_program(name, wire["pin"], wire["data"], programs.prepare_download())
    assert wire["requests"] == ["/tool.zip"]
    assert wire["probes"] == [names[0]]
    assert first.parent.parent == wire["data"] / "programs" and first.name == names[0]
    assert sorted(p.name for p in first.parent.iterdir()) == names
    again = programs.install_program(name, wire["pin"], wire["data"], programs.prepare_download())
    assert again == first
    assert list(first.parent.parent.iterdir()) == [first.parent]
    first.write_bytes(b"an existing file")
    with pytest.raises(programs.ProgramDownloadError):
        programs.install_program(name, wire["pin"], wire["data"], programs.prepare_download())
    assert first.read_bytes() == b"an existing file"
    assert list(first.parent.parent.iterdir()) == [first.parent]


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    "failure",
    [
        "changed-pin",
        "cancel-first",
        "cancel-during",
        "offline",
        "short",
        "oversized",
        "checksum",
        "full-disk",
        "unsafe",
        "probe",
        "missing-companion",
    ],
)
def test_failure_never_leaves_a_new_file_or_uses_an_unverified_program(wire, monkeypatch, failure):
    from beatneat.installer import desktop_program as programs

    control = programs.prepare_download()
    pin = wire["pin"]
    name = "fpcalc"
    if failure == "changed-pin":
        pin = replace(pin, url="https://unexpected.invalid/tool.zip")
    elif failure == "cancel-first":
        control.stop()
    elif failure == "cancel-during":
        monkeypatch.setattr(control, "partial", lambda *_: control.stop())
    elif failure == "offline":

        def offline(*_args, **_kwargs):
            raise OSError("private details must not reach the dialog")

        monkeypatch.setattr(OpenerDirector, "open", offline)
    elif failure == "short":
        wire["body"] = wire["body"][:-1]
    elif failure == "oversized":
        wire["body"] += b"x"
    elif failure == "checksum":
        wire["body"] = b"!" + wire["body"][1:]
    elif failure == "full-disk":
        original_open = Path.open

        def out_of_space(path, *args, **kwargs):
            if path.name == "fpcalc.exe" and args[:1] == ("xb",):
                raise OSError(errno.ENOSPC, "synthetic disk full")
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", out_of_space)
    elif failure == "unsafe":
        wire["body"] = archive("fpcalc.exe", "../bad")
        wire["pin"] = pin = reviewed(wire["body"])
    elif failure == "probe":
        wire["version"] = "0.0.1"
    elif failure == "missing-companion":
        name = "ffmpeg"
        wire["body"] = archive("ffmpeg.exe")
        wire["pin"] = pin = reviewed(wire["body"], "9.1")
    with pytest.raises(programs.ProgramDownloadError) as error:
        programs.install_program(name, pin, wire["data"], control)
    assert "private details" not in str(error.value)
    assert not list(wire["data"].iterdir())
    if failure in {"changed-pin", "cancel-first", "offline"}:
        assert not wire["requests"]
    if failure != "probe":
        assert not wire["probes"]


@pytest.mark.allow_loopback
@pytest.mark.parametrize("when", ["after-download", "after-extraction"])
def test_swapped_file_is_not_run_or_removed_as_our_own(wire, monkeypatch, when):
    from beatneat.installer import desktop_program as programs

    swaps = []
    helper = "fetch_program_archive" if when == "after-download" else "stage_program_binaries"
    original = getattr(programs, helper)

    def swap(*args, **kwargs):
        result = original(*args, **kwargs)
        target = args[1] if when == "after-download" else args[1] / "fpcalc.exe"
        new_file = target.with_name("replacement")
        new_file.write_bytes(b"something else")
        os.replace(new_file, target)
        swaps.append(target)
        return result

    monkeypatch.setattr(programs, helper, swap)
    with pytest.raises(programs.ProgramDownloadError):
        programs.install_program("fpcalc", wire["pin"], wire["data"], programs.prepare_download())
    assert not wire["probes"] and swaps[0].read_bytes() == b"something else"


@pytest.mark.allow_loopback
@pytest.mark.parametrize("redirect", [True, False])
def test_the_version_probe_refuses_a_redirect_or_new_neighbor_before_launch(
    wire, monkeypatch, redirect
):
    from beatneat.installer import desktop_program as programs

    def resolve(path, **_):
        if redirect:
            return str(Path(path).with_name("different.exe"))
        Path(path).with_name("unknown.dll").write_bytes(b"outside the request")
        return path

    def unexpected(argv, **_):
        wire["probes"].append(argv)
        return CommandResult(tuple(argv), 0, "fpcalc version 1.6.2")

    monkeypatch.setattr("beatneat.installer.tools.resolve_real_path", resolve)
    monkeypatch.setattr(programs, "run_command", unexpected)
    with pytest.raises(programs.ProgramDownloadError):
        programs.install_program("fpcalc", wire["pin"], wire["data"], programs.prepare_download())
    assert not wire["probes"]


@pytest.mark.allow_loopback
def test_invalid_or_redirected_program_folders_never_start_the_download(wire, monkeypatch):
    from beatneat.installer import desktop_program as programs

    programs_folder = wire["data"] / "programs"
    programs_folder.write_bytes(b"unrelated")
    for root in (wire["data"], Path("."), wire["data"] / "folder" / ".."):
        with pytest.raises(programs.ProgramDownloadError):
            programs.install_program("fpcalc", wire["pin"], root, programs.prepare_download())
    assert programs_folder.read_bytes() == b"unrelated"
    monkeypatch.setattr(programs, "recovery_volume_kind", lambda _: "network")
    with pytest.raises(programs.ProgramDownloadError):
        programs.install_program("fpcalc", wire["pin"], wire["data"], programs.prepare_download())
    assert not wire["requests"]


@pytest.mark.allow_loopback
@pytest.mark.parametrize("when", ["same-file", "added-dll", "during-commit", "occupied"])
def test_only_the_verified_bytes_can_be_selected(wire, when, monkeypatch):
    from beatneat.installer import desktop_program as programs

    control = programs.prepare_download()
    root = wire["data"] / "programs"
    slot = root / ("fpcalc-" + wire["pin"].sha256[:16])
    stage_programs = programs.stage_program_binaries
    finish = control.begin_commit

    def replace_contents(source, target, *args, **kwargs):
        result = stage_programs(source, target, *args, **kwargs)
        if when == "same-file":
            path = target / "fpcalc.exe"
            path.write_bytes(b"!" * path.stat().st_size)
        elif when == "added-dll":
            (target / "unexpected.dll").write_bytes(b"unrelated")
        return result

    def last_instant():
        if when == "during-commit":
            path = next(root.glob(".getting-*/fpcalc.exe"))
            path.write_bytes(b"!" * path.stat().st_size)
        if when == "occupied":
            slot.mkdir()
            (slot / "other").write_bytes(b"unrelated")
        return finish()

    monkeypatch.setattr(programs, "stage_program_binaries", replace_contents)
    monkeypatch.setattr(control, "begin_commit", last_instant)
    with pytest.raises(programs.ProgramDownloadError):
        programs.install_program("fpcalc", wire["pin"], wire["data"], control)
    if when in {"same-file", "added-dll"}:
        assert not wire["probes"]
    if when == "occupied":
        assert (slot / "other").read_bytes() == b"unrelated"
    if when == "added-dll":
        assert next(root.glob(".getting-*/unexpected.dll")).read_bytes() == b"unrelated"
    assert not list(root.glob("*/fpcalc.exe"))
