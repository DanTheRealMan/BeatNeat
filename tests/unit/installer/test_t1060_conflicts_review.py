"""Independent setup review with only invented applications and local temporary files."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from tests.unit.installer.test_ai_apps import _Computer, _file

from beatneat.ai_app_choice import OFF
from beatneat.installer import ai_app_files, ai_app_texts

_COMMAND = ["beatneat", "automation", "mcp"]
_ENTRY = {"command": _COMMAND[0], "args": _COMMAND[1:]}
_APP_SAVE = b'{"newPref": 3, "mcpServers": {"beatneat": {"command": "different"}}}'


@pytest.mark.parametrize("failure", ["read", "swap-back"])
def test_a_failed_comparison_or_restoration_keeps_the_competing_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    path.write_bytes(b"{}")
    exchange, read = ai_app_files._exchange, Path.read_bytes
    swaps = 0

    def interleave(staged: Path, target: Path) -> bool:
        nonlocal swaps
        swaps += 1
        if swaps == 1:
            target.write_bytes(_APP_SAVE)
            if failure == "read":

                def unavailable(file: Path) -> bytes:
                    if file == staged:
                        monkeypatch.setattr(Path, "read_bytes", read)
                        raise PermissionError("Cannot open the file just exchanged.")
                    return read(file)

                monkeypatch.setattr(Path, "read_bytes", unavailable)
        elif swaps == 2:
            raise PermissionError("The settings cannot be exchanged again.")
        return exchange(staged, target)

    monkeypatch.setattr(ai_app_files, "_exchange", interleave)
    result = pc.apps().connect("grok_build", _COMMAND)
    # If recovery itself failed, there must at least be a recoverable copy of what the app wrote.
    assert not result.ok
    (saved,) = [file for file in path.parent.iterdir() if file.read_bytes() == _APP_SAVE]
    assert "recover" in saved.name and str(saved) in result.message


def test_no_exchange_support_does_not_lose_another_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    path.write_bytes(b"{}")
    replace = os.replace

    def meanwhile(source: Path, target: Path) -> None:
        if target == path:
            monkeypatch.setattr(os, "replace", replace)
            path.write_bytes(_APP_SAVE)
        replace(source, target)

    monkeypatch.setattr(ai_app_files, "_exchange", lambda *_args: False)
    monkeypatch.setattr(os, "replace", meanwhile)
    result = pc.apps().connect("grok_build", _COMMAND)
    if result.ok or path.read_bytes() != b"{}":
        assert json.loads(path.read_bytes()).get("newPref") == 3


def test_an_unrelated_launcher_in_a_comment_is_not_proof(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    launcher = tmp_path / "other" / "launcher.py"
    launcher.parent.mkdir()
    launcher.write_text("# This archive viewer replaced beatneat.\n", encoding="utf-8")
    entry = {"command": "python", "args": [str(launcher), "mcp"]}
    before = json.dumps({"mcpServers": {"archiver": entry}}).encode()
    path.write_bytes(before)
    pc.apps().disconnect("grok_build")
    assert path.read_bytes() == before


def test_a_later_alias_of_the_same_command_is_not_undone(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    apps = pc.apps()
    path = _file(pc, "grok_build")
    before = apps.entries("grok_build")
    assert apps.connect("grok_build", _COMMAND).ok
    document = json.loads(path.read_bytes())
    later = {**_ENTRY, "timeout": 42}
    document["mcpServers"]["my-copy"] = later
    path.write_bytes(json.dumps(document).encode())
    apps.restore("grok_build", before, wrote=_COMMAND)
    assert json.loads(path.read_bytes())["mcpServers"].get("my-copy") == later


def test_a_reassigned_name_does_not_count_as_a_successful_restore(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    apps = pc.apps()
    path = _file(pc, "grok_build")
    path.write_bytes(json.dumps({"mcpServers": {"beatneat": _ENTRY}}).encode())
    before = apps.entries("grok_build")
    assert apps.disconnect("grok_build").ok
    path.write_bytes(_APP_SAVE)
    restored = apps.restore("grok_build", before)
    assert path.read_bytes() == _APP_SAVE
    assert not restored.ok


def test_setup_does_not_deny_a_connection_it_cannot_read() -> None:
    rows = ai_app_texts.result_rows({"codex": "blocked"}, [], OFF, {})
    assert "No AI app is connected" not in " ".join(rows)


def test_a_wrappers_inline_environment_does_not_enter_the_journal(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    entry = {"command": "env", "args": ["PRIVATE_OPTION=private-sample", *_COMMAND]}
    path.write_bytes(json.dumps({"mcpServers": {"music": entry}}).encode())
    record = pc.apps().entries("grok_build")
    assert "private-sample" not in json.dumps(record)
