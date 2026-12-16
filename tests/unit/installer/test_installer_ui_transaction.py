"""The console's prompts, and the transaction: journal, reverse undo and resumed rollback."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any, ClassVar

import pytest

from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import InstallLayout, Manifest
from beatneat.installer.logs import OperationLog, Secrets
from beatneat.installer.system import SandboxSystemActions
from beatneat.installer.terminal import Caps, plain_caps
from beatneat.installer.transaction import (
    JOURNAL_NAME,
    Context,
    Step,
    StepFailed,
    Transaction,
    pending_journal,
    resume_rollback,
)
from beatneat.installer.ui import Cancelled, Console, Toggle

# The console --------------------------------------------------------------------------------------


def _console(
    answers: str, caps: Caps | None = None, secret: str = ""
) -> tuple[Console, io.StringIO]:
    out = io.StringIO()
    console = Console(
        caps or plain_caps(80, 24),
        out=out,
        inp=io.StringIO(answers),
        read_secret=lambda prompt: secret,
    )
    return console, out


def test_confirm_takes_the_default_on_enter_and_reasks_on_nonsense() -> None:
    console, out = _console("\nmaybe\nn\n")

    assert console.confirm("Install?", True) is True
    assert console.confirm("Install?", True) is False
    assert "Please answer y or n" in out.getvalue()


def test_q_and_end_of_input_cancel_before_anything_changes() -> None:
    console, _ = _console("q\n")
    with pytest.raises(Cancelled):
        console.confirm("Install?")
    console, _ = _console("")
    with pytest.raises(Cancelled):
        console.ask("Folder")


def test_choose_by_number_with_the_recommended_default() -> None:
    options = [("a", "First", "detail"), ("b", "Second", "")]
    console, out = _console("\n9\n2\n")

    assert console.choose("Pick", options, "b") == "b"
    assert console.choose("Pick", options, "a") == "b"
    assert "(recommended)" in out.getvalue()
    assert "Type 1 to 2" in out.getvalue()


def test_toggles_switch_by_number_until_enter() -> None:
    items = [Toggle("desktop", "Desktop", "d", True), Toggle("speech", "Speech", "s", False, False)]
    console, out = _console("1 2\n\n")

    assert console.toggles(items) == {"desktop": False, "speech": True}
    assert "[x] Desktop" in out.getvalue()


def test_secrets_are_read_hidden_and_never_written_to_the_screen() -> None:
    console, out = _console("", secret="  hunter2-secret  ")

    assert console.secret("AcoustID key") == "hunter2-secret"
    assert "hunter2" not in out.getvalue()


def test_progress_draws_in_place_in_a_terminal_and_lines_in_plain_text() -> None:
    caps = Caps(color=False, unicode=True, vt=True, interactive=True, width=80)
    console, out = _console("", caps)
    console.progress(0.5, "Installing", "packages")
    console.write("done")
    assert "\r\x1b[2K" in out.getvalue() and " 50%" in out.getvalue()

    console, out = _console("")
    console.progress(0.5, "Installing")
    console.progress(0.5, "Installing")
    assert out.getvalue().count("Installing") == 1


def test_screens_clear_only_an_interactive_terminal() -> None:
    caps = Caps(color=True, unicode=True, vt=True, interactive=True, width=80)
    console, out = _console("", caps)
    console.screen("Welcome", (1, 7))
    assert out.getvalue().startswith("\x1b[2J\x1b[H")
    assert "step 1 of 7" in out.getvalue()
    console, out = _console("")
    console.screen("Welcome")
    assert "\x1b" not in out.getvalue()


def test_key_values_are_indented_like_the_paragraphs() -> None:
    console, out = _console("")
    console.paragraph("A paragraph.")
    console.key_values([("Program folder", "C:/x"), ("From", "C:/y")])
    lines = out.getvalue().splitlines()
    assert lines[0].startswith(" A paragraph.")
    assert lines[1].startswith(" Program folder") and lines[2].startswith(" From ")
    assert lines[1].index("C:/x") == lines[2].index("C:/y")


# The transaction ----------------------------------------------------------------------------------


class _Recorder(Step):
    kind = "test.recorder"
    events: ClassVar[list[str]] = []

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        record["applied"] = self.title
        self.events.append(f"apply {self.title}")
        if self.params.get("fail"):
            raise StepFailed(f"{self.title} broke", hint="try again")
        if self.params.get("interrupt"):
            raise KeyboardInterrupt

    def undo(self, ctx: Context, record: dict[str, Any]) -> None:
        self.events.append(f"undo {self.title} {record.get('applied')}")
        if self.params.get("undo_fails"):
            raise RuntimeError("cannot undo")


def _context(sandbox: Path, env: InstallerEnvironment) -> Context:
    layout = InstallLayout(sandbox / "root")
    layout.journal_dir.mkdir(parents=True)
    return Context(
        env=env,
        layout=layout,
        system=SandboxSystemActions(env),
        log=OperationLog("test"),
        manifest=Manifest(root=str(layout.root), python=""),
        secrets=Secrets(),
    )


@pytest.fixture(autouse=True)
def _reset_events() -> None:
    _Recorder.events.clear()


def test_a_failure_undoes_the_steps_that_ran_newest_first(sandbox: Path, make_env: Any) -> None:
    ctx = _context(sandbox, make_env())
    steps = [
        _Recorder("one"),
        _Recorder("two"),
        _Recorder("three", {"fail": True}),
        _Recorder("four"),
    ]

    result = Transaction(ctx, "install", steps, journal_dir=ctx.layout.journal_dir).run()

    assert not result.committed and result.rolled_back
    assert result.failed_step == "three" and result.hint == "try again"
    assert _Recorder.events == [
        "apply one",
        "apply two",
        "apply three",
        "undo three three",
        "undo two two",
        "undo one one",
    ]
    archived = list(ctx.layout.journal_dir.glob("install-*-rolled_back.json"))
    assert len(archived) == 1 and not (ctx.layout.journal_dir / JOURNAL_NAME).exists()
    statuses = [step["status"] for step in json.loads(archived[0].read_text())["steps"]]
    assert statuses == ["undone", "undone", "undone", "pending"]


def test_ctrl_c_during_a_step_rolls_back_too(sandbox: Path, make_env: Any) -> None:
    ctx = _context(sandbox, make_env())
    steps = [_Recorder("one"), _Recorder("two", {"interrupt": True})]

    result = Transaction(ctx, "update", steps, journal_dir=ctx.layout.journal_dir).run()

    assert result.error == "cancelled (Ctrl+C)" and result.rolled_back
    assert _Recorder.events[-1] == "undo one one"


def test_an_undo_that_fails_is_reported_and_the_rest_still_undone(
    sandbox: Path, make_env: Any
) -> None:
    ctx = _context(sandbox, make_env())
    steps = [
        _Recorder("one"),
        _Recorder("two", {"undo_fails": True}),
        _Recorder("three", {"fail": True}),
    ]

    result = Transaction(ctx, "update", steps, journal_dir=ctx.layout.journal_dir).run()

    assert not result.rolled_back
    assert result.undo_failures == ["two: RuntimeError: cannot undo"]
    assert "undo one one" in _Recorder.events
    assert list(ctx.layout.journal_dir.glob("*-rollback_incomplete.json"))


def test_injected_faults_before_and_after_a_step(sandbox: Path, make_env: Any) -> None:
    ctx = _context(sandbox, make_env(("step-after:test.recorder",)))

    result = Transaction(
        ctx, "install", [_Recorder("one")], journal_dir=ctx.layout.journal_dir
    ).run()

    assert result.rolled_back and _Recorder.events == ["apply one", "undo one one"]


def test_commit_actions_run_after_the_commit_and_only_warn(sandbox: Path, make_env: Any) -> None:
    ctx = _context(sandbox, make_env())
    ran: list[str] = []

    def broken(_: Context) -> None:
        raise OSError("disk full")

    result = Transaction(
        ctx,
        "uninstall",
        [_Recorder("one")],
        journal_dir=ctx.layout.journal_dir,
        commit_actions=[("first", lambda c: ran.append("first")), ("second", broken)],
    ).run()

    assert result.committed and ran == ["first"]
    assert result.commit_warnings == ["second: OSError: disk full"]
    assert list(ctx.layout.journal_dir.glob("uninstall-*-committed.json"))


def test_a_died_operation_is_rolled_back_from_its_journal_alone(
    sandbox: Path, make_env: Any
) -> None:
    ctx = _context(sandbox, make_env())
    journal_path = ctx.layout.journal_dir / JOURNAL_NAME
    journal_path.write_text(
        json.dumps(
            {
                "operation": "update",
                "id": "1",
                "state": "running",
                "started": "earlier",
                "steps": [
                    {
                        "kind": "test.recorder",
                        "title": "one",
                        "params": {},
                        "status": "applied",
                        "record": {"applied": "one"},
                    },
                    {
                        "kind": "test.recorder",
                        "title": "two",
                        "params": {},
                        "status": "applying",
                        "record": {"applied": "two"},
                    },
                    {
                        "kind": "test.recorder",
                        "title": "three",
                        "params": {},
                        "status": "pending",
                        "record": {},
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    journal = pending_journal(ctx.layout.journal_dir)
    assert journal is not None and journal.operation == "update"
    result = resume_rollback(ctx, journal)

    assert result.rolled_back and _Recorder.events == ["undo two two", "undo one one"]
    assert pending_journal(ctx.layout.journal_dir) is None


def test_an_unreadable_journal_is_reported(sandbox: Path, make_env: Any) -> None:
    ctx = _context(sandbox, make_env())
    (ctx.layout.journal_dir / JOURNAL_NAME).write_text("{", encoding="utf-8")

    with pytest.raises(RuntimeError, match="cannot be read"):
        pending_journal(ctx.layout.journal_dir)
