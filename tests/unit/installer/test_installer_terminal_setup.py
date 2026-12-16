"""Terminal controls and rendering for guided setup."""

from __future__ import annotations

import io
from dataclasses import replace

from beatneat.installer.logs import OperationLog
from beatneat.installer.progress import InstallControl
from beatneat.installer.setup_terminal import TerminalSetupConsole, render_progress
from beatneat.installer.terminal import Caps, plain_caps
from beatneat.installer.ui import Toggle


def test_terminal_renders_status_with_and_without_colour() -> None:
    control = InstallControl(clock=lambda: 4.0)
    control.prepare([("Copy", 1), ("Check", 1)])
    control.begin(0)
    control.partial(0.5, "1 of 2 MiB · 1 MiB/s")
    progress = control.snapshot()
    caps = Caps(color=True, unicode=True, vt=True, interactive=True, width=100, height=30)
    coloured = "\n".join(render_progress(caps, progress, ["synthetic output"], tick=1))
    assert "\x1b[" in coloured and "25%" in coloured
    assert "1 of 2 MiB" in coloured and "Stop and put back" in coloured
    no_colour = "\n".join(render_progress(replace(caps, color=False), progress, [], tick=0))
    assert "\x1b[" not in no_colour and "25%" in no_colour
    plain = "\n".join(render_progress(plain_caps(), progress, [], tick=0))
    assert "\x1b[" not in plain and "25%" in plain
    assert "MiB" in plain


def test_arrow_keys_and_space_select_terminal_choices() -> None:
    caps = Caps(color=False, unicode=False, vt=True, interactive=True, width=100, height=30)
    keys = iter(("down", "enter", "down", "space", "enter"))
    console = TerminalSetupConsole(caps, out=io.StringIO(), read_key=lambda _timeout: next(keys))
    assert console.choose("Programs", [("a", "One", ""), ("b", "Two", "")], "a") == "b"
    assert console.toggles([Toggle("a", "One", "", True), Toggle("b", "Two", "", False)]) == {
        "a": True,
        "b": True,
    }


def test_live_log_redacts_secrets_interrupted_by_subprocess_colour_codes() -> None:
    log = OperationLog("synthetic")
    log.register_secret("fixture-secret")
    log.output("fixture", "response: fix\x1b[1mture-secret\x1b[0m, Bearer sample-token")
    control = InstallControl()
    control.prepare([("Copy", 1)])
    caps = Caps(color=False, unicode=True, vt=True, interactive=True, width=120, height=30)
    tail = list(log.iter_lines())
    assert "fixture-secret" not in "".join(tail)
    assert "ture-secret" not in "".join(tail)
    rendered = "\n".join(render_progress(caps, control.snapshot(), tail, tick=0))
    assert "response: [secret], Bearer [secret]" in rendered
    assert "sample-token" not in rendered
    assert "\x1b" not in rendered
