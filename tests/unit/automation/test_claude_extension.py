"""BeatNeat.mcpb: the playback bridge as an extension for the Claude app."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from jsonschema import Draft7Validator

from beatneat import __version__
from beatneat.automation import access, claude_extension
from beatneat.automation.playback_bridge import TOOLS
from beatneat.cli import main

_TEXT = {"type": "string"}
# The members of the MCPB 0.3 manifest that BeatNeat writes, with the specification's own rules:
# https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md. Nothing else is allowed.
_MANIFEST = {
    "type": "object",
    "additionalProperties": False,
    "required": ["manifest_version", "name", "version", "description", "author", "server"],
    "properties": {
        "manifest_version": {"const": "0.3"},
        **dict.fromkeys(
            (
                "name",
                "display_name",
                "version",
                "description",
                "long_description",
                "homepage",
                "support",
                "icon",
                "license",
            ),
            _TEXT,
        ),
        "author": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {"name": _TEXT},
        },
        "server": {
            "type": "object",
            "additionalProperties": False,
            "required": ["type", "entry_point", "mcp_config"],
            "properties": {
                "type": {"enum": ["python", "node", "binary"]},
                "entry_point": _TEXT,
                "mcp_config": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["command"],
                    "properties": {"command": _TEXT, "args": {"type": "array", "items": _TEXT}},
                },
            },
        },
        "tools": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name"],
                "properties": {"name": _TEXT, "description": _TEXT},
            },
        },
        "compatibility": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "platforms": {
                    "type": "array",
                    "items": {"enum": ["darwin", "win32", "linux"]},
                }
            },
        },
    },
}


def _open(package: bytes) -> tuple[dict[str, Any], zipfile.ZipFile]:
    files = zipfile.ZipFile(io.BytesIO(package))
    return json.loads(files.read("manifest.json")), files


def test_the_package_shows_beatneat_its_version_and_its_icon() -> None:
    manifest, files = _open(claude_extension.package())

    Draft7Validator(_MANIFEST).validate(manifest)
    # A page reaches the server as host:NAME. One spelling leaves no doubt about which name.
    assert manifest["name"] == manifest["display_name"] == "BeatNeat"
    assert manifest["version"] == __version__
    icon = files.read(manifest["icon"])
    assert icon.startswith(b"\x89PNG\r\n\x1a\n")
    assert int.from_bytes(icon[16:20]) == int.from_bytes(icon[20:24]) == 512
    assert [tool["name"] for tool in manifest["tools"]] == [tool["name"] for tool in TOOLS]
    assert {"library_play", "library_play_stop", "library_play_status"} <= {
        tool["name"] for tool in manifest["tools"]
    }


def test_the_same_version_gives_the_same_bytes() -> None:
    first = claude_extension.package()
    assert claude_extension.package() == first
    _manifest, files = _open(first)
    assert {entry.date_time for entry in files.infolist()} == {(1980, 1, 1, 0, 0, 0)}
    assert {entry.compress_type for entry in files.infolist()} == {zipfile.ZIP_STORED}


def test_the_bridge_starts_with_the_python_outside_beatneats_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "_base_executable", str(tmp_path / "pythonw.exe"))
    manifest, files = _open(claude_extension.package())

    server = manifest["server"]
    assert server["type"] == "python"
    assert server["mcp_config"] == {
        "command": str(tmp_path / "python.exe"),
        "args": ["-I", "${__dirname}/" + server["entry_point"]],
    }
    source = files.read(server["entry_point"]).decode("utf-8")
    assert "import beatneat" not in source and "from beatneat" not in source
    assert "from .." not in source


def test_the_installed_program_needs_no_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "BeatNeat Desktop.exe"))
    manifest, files = _open(claude_extension.package())

    server = manifest["server"]
    assert server["type"] == "binary"
    assert server["mcp_config"] == {
        "command": str(tmp_path / "beatneat.exe"),
        "args": ["automation", "mcp", "--client"],
    }
    # The official check refuses a manifest whose entry point is not in the package.
    assert server["entry_point"] in files.namelist()
    assert not [name for name in files.namelist() if name.endswith(".py")]


class _Server(BaseHTTPRequestHandler):
    """Stands in for BeatNeat's server: it accepts one token and knows one question."""

    token = ""
    asked: ClassVar[list[tuple[str, str]]] = []

    def do_GET(self) -> None:
        self.asked.append((self.command, self.path))
        accepted = self.headers["Authorization"] == f"Bearer {self.token}"
        body = json.dumps({"state": "idle"} if accepted else {"detail": "wrong token"}).encode()
        self.send_response(200 if accepted else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_arguments: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[HTTPServer]:
    _Server.asked = []
    with HTTPServer(("127.0.0.1", 0), _Server) as listening:
        worker = threading.Thread(target=listening.serve_forever, daemon=True)
        worker.start()
        yield listening
        listening.shutdown()
        worker.join()


@pytest.mark.allow_loopback
def test_the_unpacked_extension_answers_claude_and_reads_the_token_at_each_call(
    tmp_path: Path, server: HTTPServer
) -> None:
    folder = tmp_path / "extension"
    manifest, files = _open(claude_extension.package())
    files.extractall(folder)
    published = tmp_path / "local" / "DanTheRealMan" / "BeatNeat"
    (published / "v0").mkdir(parents=True)
    token_file = published / "automation-api-playback-token.txt"
    (published / "automation-api.json").write_text(
        json.dumps(
            {
                "url": f"http://127.0.0.1:{server.server_address[1]}",
                "playback_token_file": str(token_file),
                "client_retry_seconds": 0,
            }
        ),
        encoding="utf-8",
    )
    config = manifest["server"]["mcp_config"]
    command = [config["command"], *(a.replace("${__dirname}", str(folder)) for a in config["args"])]
    with subprocess.Popen(
        command,
        cwd=tmp_path,
        env={**os.environ, "LOCALAPPDATA": str(tmp_path / "local")},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as bridge:

        def ask(method: str, **params: Any) -> Any:
            assert bridge.stdin is not None and bridge.stdout is not None
            request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            bridge.stdin.write(json.dumps(request) + "\n")
            bridge.stdin.flush()
            return json.loads(bridge.stdout.readline())["result"]

        started = ask("initialize", protocolVersion="2025-06-18", capabilities={})
        assert started["serverInfo"] == {
            "name": "beatneat-playback-bridge",
            "title": "BeatNeat",
            "version": __version__,
        }
        assert ask("tools/list")["tools"] == list(TOOLS)
        for token in ("first-synthetic-token", "second-synthetic-token"):
            token_file.write_text(token, encoding="utf-8")
            _Server.token = token
            status = ask("tools/call", name="library_play_status", arguments={})
            assert status["structuredContent"] == {"state": "idle"}
        output, errors = bridge.communicate(timeout=30)
    assert (bridge.returncode, output, errors) == (0, "", "")
    assert _Server.asked == [("GET", "/v1/library/play/status")] * 2


def test_the_terminal_saves_the_package_for_this_person_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["automation", "claude-extension"]) == 0
    saved = tmp_path / "BeatNeat.mcpb"
    assert saved.read_bytes() == claude_extension.package()
    assert access.file_is_user_only(saved)
    answer = capsys.readouterr().out
    assert str(saved) in answer and "Settings > Extensions" in answer

    other = tmp_path / "other"
    other.mkdir()
    assert main(["automation", "claude-extension", "--output", str(other)]) == 0
    assert (other / "BeatNeat.mcpb").read_bytes() == saved.read_bytes()


def test_the_terminal_replaces_no_file_of_another_kind(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(b"synthetic")
    assert main(["automation", "claude-extension", "--output", str(song)]) == 2
    assert ".mcpb" in capsys.readouterr().err
    assert song.read_bytes() == b"synthetic"


def test_the_extension_is_a_declared_exception_for_calling_clients() -> None:
    from beatneat.automation.interface_map import TRANSPORT_EXCEPTIONS

    assert "claude-extension" in TRANSPORT_EXCEPTIONS["claude_app.extension"]
