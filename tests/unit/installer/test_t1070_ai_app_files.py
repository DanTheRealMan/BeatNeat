"""Setup changes exactly one app's settings, retaining a displaced save even on failure."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from tests.retry_clock import clock_with_sleep
from tests.unit.installer.test_ai_apps import _Computer, _file
from tests.unit.installer.test_t1060_journal_review import _context

from beatneat.installer import ai_app_files, ai_app_texts, steps
from beatneat.installer.ai_apps import starts_beatneat
from beatneat.installer.layout import InstallLayout
from beatneat.installer.transaction import Journal, JournalEntry, resume_rollback

_COMMAND = ["beatneat", "automation", "mcp"]


@pytest.mark.skipif(
    sys.platform not in {"linux", "darwin"}, reason="Requires POSIX atomic exchange"
)
def test_native_exchange_preserves_both_files(tmp_path: Path) -> None:
    ours, theirs = tmp_path / "ours", tmp_path / "préférences"
    ours.write_bytes(b"after")
    theirs.write_bytes(b"before")
    assert ai_app_files._exchange(ours, theirs)
    assert (ours.read_bytes(), theirs.read_bytes()) == (b"before", b"after")


def test_an_unavailable_exchange_gives_a_manual_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "codex")
    path.write_bytes(b"# untouched\n")
    monkeypatch.setattr(ai_app_files, "_exchange", lambda *_args: False)
    result = pc.apps().connect("codex", _COMMAND)
    assert not result.ok and "codex mcp add" in result.message
    assert path.read_bytes() == b"# untouched\n"
    assert list(path.parent.iterdir()) == [path]


def test_undo_after_an_app_claimed_the_first_name_skips_its_later_alias(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    other = {"command": "other"}
    path.write_bytes(json.dumps({"mcpServers": {"beatneat": other}}).encode())
    ctx = _context(pc)
    step = steps.AiAppConnect("Connect", {"app": "grok_build", "command": _COMMAND})
    entry = JournalEntry(step, status="applying")
    journal = Journal(tmp_path / "running.json", "install", [entry])
    ctx.checkpoint.side_effect = journal.save
    step.apply(ctx, entry.record)
    servers = json.loads(path.read_bytes())["mcpServers"]
    alias = {**servers["beatneat-library"], "timeout": 60}
    servers["later"] = alias
    path.write_bytes(json.dumps({"mcpServers": servers}).encode())
    result = resume_rollback(ctx, Journal.load(journal.path))
    assert not result.undo_failures
    assert json.loads(path.read_bytes())["mcpServers"] == {"beatneat": other, "later": alias}


def test_setup_records_a_separate_name_per_file_and_reports_a_conflict(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    one = _file(pc, "claude_app")
    two = pc.local / "Packages/Claude_sample/LocalCache/Roaming/Claude" / one.name
    two.parent.mkdir(parents=True)
    other = {"command": "other"}
    two.write_bytes(json.dumps({"mcpServers": {"beatneat": other}}).encode())
    ctx = _context(pc)
    step = steps.AiAppConnect("Connect", {"app": "claude_app", "command": _COMMAND})
    entry = JournalEntry(step, status="applying")
    journal = Journal(tmp_path / "running.json", "install", [entry])
    ctx.checkpoint.side_effect = journal.save
    step.apply(ctx, entry.record)
    assert Journal.load(journal.path).entries[0].record["written"] == {
        str(one): "beatneat",
        str(two): "beatneat-library",
    }
    servers = json.loads(one.read_bytes())["mcpServers"]
    servers["later"] = servers["beatneat"]
    servers["beatneat"] = other
    replaced = json.dumps({"mcpServers": servers}).encode()
    one.write_bytes(replaced)
    result = resume_rollback(ctx, Journal.load(journal.path))
    assert result.undo_failures and "beatneat" in result.undo_failures[0]
    assert "Delete the entry" not in result.undo_failures[0]
    assert one.read_bytes() == replaced
    assert json.loads(two.read_bytes())["mcpServers"] == {"beatneat": other}


@pytest.mark.parametrize("program", ["echo", "archive", "other-python"])
def test_similar_commands_and_unproven_launchers_are_left_alone(
    tmp_path: Path, program: str
) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    args = [*_COMMAND]
    launcher = tmp_path / "beatneat-app" / "bin" / "launcher.py"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("# import beatneat", encoding="utf-8")
    entry = {"command": "python", "args": [str(launcher), "mcp"]}
    before = json.dumps(
        {"mcpServers": {"music": entry, "unrelated": {"command": program, "args": args}}}
    ).encode()
    path.write_bytes(before)
    result = pc.apps().disconnect("grok_build")
    assert not result.ok and "left" in result.message
    assert path.read_bytes() == before
    assert not starts_beatneat(entry)
    InstallLayout(launcher.parent.parent).marker.touch()
    assert starts_beatneat(entry)
    assert not starts_beatneat({**entry, "command": program})


def test_inline_arguments_and_unknown_options_are_not_in_a_setup_journal(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "codex")
    path.write_bytes(
        b'[mcp_servers.song]\ncommand="beatneat"\n'
        b'args=["automation","mcp","--other","private-sample"]\n'
        b'enabled=true\ncustom="private-sample"\n'
    )
    ctx = _context(pc)
    step = steps.AiAppDisconnect("Disconnect", {"app": "codex"})
    entry = JournalEntry(step, status="applying")
    journal = Journal(tmp_path / "running.json", "install", [entry])
    ctx.checkpoint.side_effect = journal.save
    step.apply(ctx, entry.record)
    assert "private-sample" not in json.dumps(entry.record)
    assert "private-sample" not in journal.path.read_text(encoding="utf-8")
    if not pc.apps().names("codex"):
        assert resume_rollback(ctx, Journal.load(journal.path)).undo_failures


def test_failed_connections_do_not_claim_that_no_app_is_connected() -> None:
    from beatneat.ai_app_choice import OFF

    rows = ai_app_texts.result_rows({"codex": "found"}, ["codex"], OFF, {"codex": "Unknown."})
    assert not any("No AI app is connected" in row for row in rows)


def test_setup_names_the_recovery_file_when_disconnecting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    assert pc.apps().connect("grok_build", _COMMAND).ok
    ctx = _context(pc)
    ctx.notes = {}
    recovery = path.with_suffix(".recover-123")

    def failed(*_args: object) -> None:
        raise ai_app_files.RecoveryRequired(recovery)

    monkeypatch.setattr(ai_app_files, "_exchange", failed)
    steps.AiAppDisconnect("Disconnect", {"app": "grok_build"}).apply(ctx, {})
    assert str(recovery) in ctx.notes["ai_app_warnings"]["grok_build"]


def test_an_exchange_error_after_publication_preserves_both_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    path.write_bytes(b"{}")
    save = b'{"theme": "changed in the app"}'
    exchange = ai_app_files._exchange

    def interrupted(stage: Path, target: Path) -> None:
        target.write_bytes(save)
        assert exchange(stage, target)
        raise OSError("The exchange ended without reporting success.")

    monkeypatch.setattr(ai_app_files, "_exchange", interrupted)
    change = pc.apps().connect("grok_build", _COMMAND)
    assert not change.ok and path.is_file()
    (copy,) = [item for item in path.parent.iterdir() if item != path]
    assert copy.read_bytes() == save
    assert str(copy) in change.message


def test_undo_does_not_need_the_file_for_an_unchanged_connection(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    assert pc.apps().connect("grok_build", _COMMAND).ok
    ctx = _context(pc)
    record = {}
    step = steps.AiAppConnect("Connect", {"app": "grok_build", "command": _COMMAND})
    step.apply(ctx, record)
    path.write_bytes(b"{")
    step.undo(ctx, record)
    assert path.read_bytes() == b"{"


def test_a_save_in_the_open_displaced_file_survives_the_last_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "app.json"
    original = b'{"value": 1}'
    path.write_bytes(original)
    read = Path.read_bytes
    saved = []
    waits = []

    def read_then_save(file: Path) -> bytes:
        contents = read(file)
        if file != path and contents == original and not saved:
            # The app still has the original open. Change a byte without truncating.
            with file.open("r+b") as stream:
                stream.seek(original.index(b"1"))
                stream.write(b"2")
            saved.append(file)
        return contents

    monkeypatch.setattr(Path, "read_bytes", read_then_save)
    monkeypatch.setattr(ai_app_files, "time", clock_with_sleep(waits.append))
    assert not ai_app_files._put(path, original, b'{"value": 3}')
    assert path.read_bytes() == b'{"value": 2}'
    assert saved and 0.1 in waits
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("failure", ["owner", "mode", "mismatch", "none"])
def test_setup_keeps_owner_group_and_permissions_or_offers_the_manual_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    import os
    import stat
    from types import SimpleNamespace

    pc = _Computer(tmp_path)
    path = _file(pc, "codex")
    path.write_bytes(b"# original\n")
    mode = stat.S_IMODE(path.stat().st_mode)
    original = path.stat()
    calls = []
    owner = [original.st_uid + 1, original.st_gid + 1]
    permissions = [0o600]
    native = ai_app_files._exchange

    def chown(_fd: int, uid: int, gid: int) -> None:
        calls.append("owner")
        if failure == "owner":
            raise PermissionError
        if failure != "mismatch":
            owner[:] = [uid, gid]

    def chmod(_fd: int, bits: int) -> None:
        calls.append("mode")
        if failure == "mode":
            raise PermissionError
        permissions[0] = bits

    class Posix:
        fchown = staticmethod(chown)
        fchmod = staticmethod(chmod)

        def fstat(self, _fd):
            return SimpleNamespace(st_uid=owner[0], st_gid=owner[1], st_mode=permissions[0])

        def __getattr__(self, name):
            return getattr(os, name)

    def exchange(stage, target):
        # Windows exercises the real native exchange after the simulated POSIX checks.
        with monkeypatch.context() as restore:
            restore.setattr(ai_app_files, "sys", sys)
            return native(stage, target)

    monkeypatch.setattr(ai_app_files, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(ai_app_files, "os", Posix())
    monkeypatch.setattr(ai_app_files, "_exchange", exchange)
    result = pc.apps().connect("codex", _COMMAND)
    if failure == "none":
        assert result.ok
        assert calls == ["owner", "mode"]
        assert owner == [original.st_uid, original.st_gid] and permissions == [mode]
    else:
        assert not result.ok and "codex mcp add" in result.message
        assert path.read_bytes() == b"# original\n"
    assert list(path.parent.iterdir()) == [path]
