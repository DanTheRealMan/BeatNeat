"""Independent review of the AI app file changes, using only invented app folders."""

from __future__ import annotations

import json
from codecs import BOM_UTF8
from pathlib import Path
from typing import Any

import pytest
from tests.unit.installer.test_ai_apps import COMMAND, _Computer, _file

from beatneat.installer import ai_app_files
from beatneat.installer.layout import InstallLayout

_OTHER = {"command": "other", "args": ["serve"]}
_MINE = {"command": COMMAND[0], "args": COMMAND[1:]}


def _save(path: Path, servers: dict[str, Any]) -> None:
    path.write_bytes(json.dumps({"mcpServers": servers}).encode())


def _servers(path: Path) -> dict[str, Any]:
    return dict(json.loads(path.read_bytes())["mcpServers"])


def test_third_name_is_already_taken(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    original = dict.fromkeys(("beatneat", "beatneat-library", "beatneat-3"), _OTHER)
    _save(path, original)
    pc.apps().connect("grok_build", COMMAND)
    assert _servers(path).items() >= original.items()


def test_another_program_with_a_similar_name_stays(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    original = {"archive": {"command": "beatneat-archive", "args": ["automation", "mcp"]}}
    _save(path, original)
    pc.apps().disconnect("grok_build")
    assert _servers(path) == original


def test_custom_install_location_need_not_include_brand(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    # The temporary test tree itself might happen to contain the brand.
    root = tmp_path / "Tools"
    layout = InstallLayout(root)
    layout.bin.mkdir(parents=True)
    layout.marker.touch()
    command = ["python", str(root / "bin" / "launcher.py"), "mcp"]
    apps = pc.apps()
    changed = apps.connect("grok_build", command)
    assert changed.ok
    assert apps.disconnect("grok_build", only_in=root).ok
    assert not _servers(path)


@pytest.mark.parametrize("when", ["retry", "promotion"])
def test_other_save_keeps_the_name_it_claimed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    _save(path, {})
    put = ai_app_files._put
    promote = ai_app_files._exchange

    def app_save() -> None:
        _save(path, {"beatneat": _OTHER})

    def at_retry(target: Path, before: bytes | None, after: bytes) -> bool:
        monkeypatch.setattr(ai_app_files, "_put", put)
        app_save()
        return put(target, before, after)

    def at_promotion(source: Path, destination: Path) -> bool:
        monkeypatch.setattr(ai_app_files, "_exchange", promote)
        app_save()
        return promote(source, destination)

    if when == "retry":
        monkeypatch.setattr(ai_app_files, "_put", at_retry)
    else:
        monkeypatch.setattr(ai_app_files, "_exchange", at_promotion)
    pc.apps().connect("grok_build", COMMAND)
    assert _servers(path)["beatneat"] == _OTHER


def test_undo_does_not_overwrite_a_reassigned_name(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    _save(path, {"music": _MINE})
    apps = pc.apps()
    before = apps.entries("grok_build")
    assert apps.disconnect("grok_build").ok
    _save(path, {"music": _OTHER})
    apps.restore("grok_build", before)
    assert _servers(path) == {"music": _OTHER}


def test_undo_keeps_app_preferences_and_separate_store_copy(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    one = _file(pc, "claude_app")
    two = pc.local / "Packages/Claude_sample/LocalCache/Roaming/Claude" / one.name
    two.parent.mkdir(parents=True)
    desktop = {"songs": {**_MINE, "disabled": True, "timeout": 60}}
    store = {"songs": {"command": "beatneat", "args": ["automation", "mcp"]}}
    _save(one, desktop)
    _save(two, store)
    apps = pc.apps()
    before = apps.entries("claude_app")
    assert apps.disconnect("claude_app").ok
    assert apps.restore("claude_app", before).ok
    assert (_servers(one), _servers(two)) == (desktop, store)


def test_removing_a_table_keeps_the_next_tables_comment(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "codex")
    other = b'# Leave the following server enabled\r\n[mcp_servers.helper]\r\ncommand = "other"\r\n'
    path.write_bytes(
        b'[mcp_servers.music]\r\ncommand = "beatneat"\r\nargs = ["automation","mcp"]\r\n' + other
    )
    assert pc.apps().disconnect("codex").ok
    assert other in path.read_bytes()


@pytest.mark.parametrize("app", ["grok_build", "codex"])
def test_connect_keeps_the_byte_order_mark(tmp_path: Path, app: str) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, app)
    path.write_bytes(BOM_UTF8 + (b'language = "en"\r\n' if app == "codex" else b"{}\r\n"))
    assert pc.apps().connect(app, COMMAND).ok
    assert path.read_bytes().startswith(BOM_UTF8)


def test_unrelated_decimal_keeps_its_value(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    number = b"0.1234567890123456789"
    path.write_bytes(b'{"threshold":' + number + b"}")
    pc.apps().connect("grok_build", COMMAND)
    assert number in path.read_bytes()


def test_a_hard_link_is_never_silently_split(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    _save(path, {"other": _OTHER})
    other = tmp_path / "shared.json"
    other.hardlink_to(path)
    pc.apps().connect("grok_build", COMMAND)
    assert other.samefile(path)


@pytest.mark.parametrize("initial", [b'{"partial":', b'{"key":1,"key":2}', b"\xff\xfe{\x00}"])
def test_unreadable_file_remains_untouched(tmp_path: Path, initial: bytes) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    path.write_bytes(initial)
    assert not pc.apps().connect("grok_build", COMMAND).ok
    assert path.read_bytes() == initial


def test_read_only_file_remains_untouched(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    _save(path, {"other": _OTHER})
    before = path.read_bytes()
    path.chmod(0o400)
    try:
        assert not pc.apps().connect("grok_build", COMMAND).ok
        assert path.read_bytes() == before
    finally:
        path.chmod(0o600)
