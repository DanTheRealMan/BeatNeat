"""Rollback after an interrupted install or removal, without an actual AI app."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from tests.unit.installer.test_ai_apps import COMMAND, _Computer, _file

from beatneat.installer import steps
from beatneat.installer.options import options_from_answers
from beatneat.installer.planner import Detected, ai_app_changes
from beatneat.installer.transaction import (
    Journal,
    JournalEntry,
    resume_rollback,
    step_from_json,
)


def _context(pc: _Computer) -> Mock:
    ctx = Mock(control=None)
    ctx.system.ai_apps.return_value = pc.apps()
    ctx.log.redact.side_effect = str
    ctx.layout.root = pc.home / "app"
    return ctx


def test_legacy_claude_opt_in_leaves_existing_connections_alone() -> None:
    options = options_from_answers({"register_mcp": True})
    found = Detected(platform="win32", machine="AMD64")
    found.ai_apps = {"claude_code": "found", "codex": "connected"}
    assert ai_app_changes(options, found) == (["claude_code"], [])


def test_old_interrupted_registration_removes_only_the_recorded_name(tmp_path: Path) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "claude_code")
    mine = {"command": COMMAND[0], "args": COMMAND[1:]}
    path.write_text(json.dumps({"mcpServers": {"kept": mine, "new": mine}}), encoding="utf-8")
    old = step_from_json(
        {
            "kind": "mcp.register",
            "title": "Register",
            "params": {"name": "new", "command": COMMAND},
        }
    )
    entry = JournalEntry(old, status="applying", record={"adding": True})
    journal = Journal(tmp_path / "running.json", "install", [entry])
    journal.save()
    result = resume_rollback(_context(pc), Journal.load(journal.path))
    assert not result.undo_failures
    assert json.loads(path.read_bytes())["mcpServers"] == {"kept": mine}


@pytest.mark.parametrize("connect", [True, False])
def test_unreadable_file_leaves_undo_pending_for_retry(tmp_path: Path, connect: bool) -> None:
    pc = _Computer(tmp_path)
    path = _file(pc, "grok_build")
    ctx = _context(pc)
    if not connect:
        assert pc.apps().connect("grok_build", COMMAND).ok
    kind = steps.AiAppConnect if connect else steps.AiAppDisconnect
    step = kind("Change app", {"app": "grok_build", "command": COMMAND})
    entry = JournalEntry(step, status="applying")
    journal = Journal(tmp_path / "running.json", "install", [entry])
    ctx.checkpoint.side_effect = journal.save
    step.apply(ctx, entry.record)
    # Stop between the app's change and setup's next journal update.
    after = path.read_bytes()
    path.write_bytes(b'{"partial":')
    result = resume_rollback(ctx, Journal.load(journal.path))
    assert result.undo_failures, "setup reported a successful undo without restoring anything"
    assert path.read_bytes() == b'{"partial":'
    # It says what to do; the kept record is enough to do it once the file can be read.
    assert ("Delete the entry" if connect else "Connect it again") in result.undo_failures[0]
    path.write_bytes(after)
    (kept,) = tmp_path.glob("*-rollback_incomplete.json")
    assert not resume_rollback(ctx, Journal.load(kept)).undo_failures
    assert bool(pc.apps().names("grok_build")) == (not connect)


def test_choice_can_be_undone_from_the_last_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pc = _Computer(tmp_path)
    ctx = _context(pc)
    app = Mock()
    previous = '{"may_apply":false,"why":"chosen"}'
    app.bridge.return_value = {"previous": previous}
    monkeypatch.setattr(steps, "AppVersion", Mock(return_value=app))
    step = steps.AiAppsMayApply("Choose", {"version_id": "v", "why": "chosen", "may_apply": True})
    entry = JournalEntry(step, status="applying")
    journal = Journal(tmp_path / "running.json", "install", [entry])
    ctx.checkpoint.side_effect = journal.save
    step.apply(ctx, entry.record)
    # The child committed. The parent never made the post-step save.
    app.bridge.reset_mock()
    resume_rollback(ctx, Journal.load(journal.path))
    app.bridge.assert_called_once_with("ai-apps", {"restore": previous}, timeout=300)
