"""The Mood models' download shows real progress, and Stop leaves no partial file (0.8.59).

Before 0.8.59 the step showed a fixed 95 % while it downloaded about 640 MB. Now the bytes come
from the download stream: the bridge prints them, the installer turns them into the step's share
of the bar and a line with the bytes, the percentage and the time left. A stop (Ctrl+C) ends the
download's process and removes its staging folder. 0.8.60: the download is resumable (its verified
bytes stay in the download store for Continue) and setup reads its progress from the attempt's
progress file. Sandboxed installs and fake streams only."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from tests.installer_fixtures import FakeMachine, make_environment, make_session
from tests.unit.installer.test_installer_flows import _installed

from beatneat.audio.essentia_signal import ModelAsset
from beatneat.installer import mood_models
from beatneat.installer.app import _progress_lines
from beatneat.installer.bridge import PROGRESS, progress_reporter
from beatneat.installer.download_progress import DownloadLine
from beatneat.installer.environment import run_command
from beatneat.installer.flows import EXIT_OK, _context, run_modify, run_repair
from beatneat.installer.layout import MOOD_STAGING_PREFIX, Manifest
from beatneat.installer.logs import Secrets
from beatneat.installer.transaction import Context, Step, Transaction
from beatneat.providers.http import HttpResponse


def _asset(name: str, content: bytes) -> ModelAsset:
    return ModelAsset(
        name, len(content), hashlib.sha256(content).hexdigest(), f"https://a.example/{name}"
    )


class _Stream:
    """A fake transport: each asset's bytes in chunks of ``size``."""

    def __init__(self, contents: dict[str, bytes], size: int) -> None:
        self.contents, self.size = contents, size

    def download(self, request: Any, sink: Any, *, check_response: Any = None) -> HttpResponse:
        if check_response is not None:
            check_response(200, {})
        content = self.contents[request.url.rsplit("/", 1)[-1]]
        for start in range(0, len(content), self.size):
            sink(content[start : start + self.size])
        return HttpResponse(status=200, headers={}, body=b"")


def test_install_models_reports_every_byte_from_the_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contents = {"model.onnx": b"a" * 10, "head.json": b"b" * 7}
    clap, essentia = _asset("model.onnx", contents["model.onnx"]), _asset("head.json", b"b" * 7)
    monkeypatch.setattr(mood_models, "CLAP_ASSETS", (clap,))
    monkeypatch.setattr(mood_models, "ESSENTIA_ASSETS", (essentia,))
    monkeypatch.setattr(mood_models, "UrllibTransport", lambda **_: _Stream(contents, 4))
    # Left by a setup that was ended: removed, never reused.
    leftover = tmp_path / f"{MOOD_STAGING_PREFIX}old" / "models"
    leftover.mkdir(parents=True)
    (leftover / "partial").write_bytes(b"x")
    seen: list[tuple[int, int, int]] = []
    destination = tmp_path / "models"

    mood_models.install_models(
        destination,
        progress=lambda done, total, sent, _seconds: seen.append((done, total, sent)),
    )

    assert mood_models.total_bytes() == 17
    # Every chunk as it arrived (0.8.60: each file's start is reported too, and the bytes this
    # attempt sent): the first file's 4 + 4 + 2 bytes, then the second's 4 + 3.
    assert seen == sorted(seen)
    assert sorted(set(seen)) == [
        (0, 17, 0),
        (4, 17, 4),
        (8, 17, 8),
        (10, 17, 10),
        (14, 17, 14),
        (17, 17, 17),
    ]
    # The pinned files, verified, and nothing else beside the model folder.
    assert (destination / "clap" / "model.onnx").read_bytes() == contents["model.onnx"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["models"]

    # A copy from an earlier version counts its bytes the same way.
    copied: list[tuple[int, int]] = []
    again = tmp_path / "again"
    mood_models.install_models(
        again,
        reuse=destination,
        progress=lambda done, total, _sent, _seconds: copied.append((done, total)),
    )
    # One report for each copied file: 10 bytes, then all 17.
    assert copied == [(10, 17), (17, 17)]


def test_a_wrong_download_is_still_refused_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asset = _asset("model.onnx", b"official")
    monkeypatch.setattr(mood_models, "CLAP_ASSETS", ())
    monkeypatch.setattr(mood_models, "ESSENTIA_ASSETS", (asset,))
    monkeypatch.setattr(
        mood_models, "UrllibTransport", lambda **_: _Stream({"model.onnx": b"tampered"}, 3)
    )
    seen: list[int] = []
    with pytest.raises(ValueError, match="pinned size and SHA-256"):
        mood_models.install_models(
            tmp_path / "models", progress=lambda done, *_rest: seen.append(done)
        )
    assert sorted(set(seen)) == [0, 3, 6, 8]
    assert list(tmp_path.iterdir()) == []


def test_the_bridge_prints_progress_lines_a_few_times_a_second() -> None:
    clock = [0.0]
    lines: list[str] = []
    report = progress_reporter(clock=lambda: clock[0], write=lines.append)
    for done in range(0, 1_001, 100):
        report(done, 1_000, "model.safetensors")
        clock[0] += 0.1
    documents = [json.loads(line.removeprefix(PROGRESS)) for line in lines]
    # The first, then at most one each 0.25 s, and always the last byte.
    assert [item["done"] for item in documents] == [0, 300, 600, 900, 1_000]
    assert documents[-1] == {"done": 1_000, "total": 1_000, "item": "model.safetensors"}
    # A new file is reported at once.
    report(5, 10, "tokenizer.json")
    assert json.loads(lines[-1].removeprefix(PROGRESS))["item"] == "tokenizer.json"


def test_the_installer_reads_only_well_formed_progress_lines() -> None:
    heard: list[dict[str, Any]] = []
    listen = _progress_lines(heard.append)
    for line in (
        "MP3C-PHASE: 1.00 mood-models started",
        PROGRESS + "not json",
        PROGRESS + json.dumps({"done": "1", "total": 10}),
        PROGRESS + json.dumps({"done": 1, "total": 0}),
        PROGRESS + json.dumps({"done": 4, "total": 10, "item": "a"}),
    ):
        listen(line)
    assert heard == [{"done": 4, "total": 10, "item": "a"}]


def test_a_download_line_has_bytes_a_percentage_and_the_time_left() -> None:
    clock = [0.0]
    line = DownloadLine("Mood models", clock=lambda: clock[0])
    total = 640 * 1024 * 1024
    fraction, text = line.update(0, total)
    assert fraction == 0.0 and text == "Mood models: 0 bytes of 640.0 MiB (0 %)"
    # 64 MiB every 10 s: 90 s left at a tenth.
    for step in range(1, 5):
        clock[0] += 10.0
        fraction, text = line.update(step * total // 10, total)
    assert fraction == pytest.approx(0.4)
    assert text.startswith("Mood models: 256.0 MiB of 640.0 MiB (40 %), about 1 min left")
    fraction, text = line.update(total, total)
    assert fraction == 1.0 and text == "Mood models: 640.0 MiB of 640.0 MiB (100 %)"


def test_a_download_line_is_shown_at_each_new_percent_or_every_few_seconds() -> None:
    clock = [0.0]
    line = DownloadLine("Mood models", clock=lambda: clock[0])
    shown = []
    for done in range(0, 1_001, 2):  # 501 reports of a 1,000-byte download
        clock[0] += 0.001
        if line.due(done, 1_000):
            shown.append(done)
    # Each whole percent once: 101 lines, not 501.
    assert len(shown) == 101 and shown[0] == 0 and shown[-1] == 1_000
    # A slow download is shown again after a few seconds without a new percent.
    assert not line.due(1_000, 1_000)
    clock[0] += 5.0
    assert line.due(1_000, 1_000)


def _bar_lines(output: str) -> list[tuple[int, str]]:
    found = []
    for raw in output.splitlines():
        text = raw.strip()
        if "Mood models:" in text and text[:4].strip().endswith("%"):
            found.append((int(text[:4].strip().rstrip("%")), text))
    return found


def test_the_install_step_moves_the_bar_with_the_download(
    sandbox: Path, machine: FakeMachine
) -> None:
    session = _installed(sandbox, machine)
    modify = make_session(session.env)
    assert run_modify(modify, include_addons=["mood"]) == EXIT_OK
    lines = _bar_lines(modify.console.out.getvalue())
    # One line for each progress report of the stream: the bytes and the percentage of the
    # download (and the time left while it runs), and the operation's bar moving with them
    # (never a fixed 95 %).
    texts = [text.split("Mood models: ", 1)[1] for _percent, text in lines]
    assert [text.split(" · about", 1)[0] for text in texts] == [
        "0 of 4,000 bytes · 0%",
        "1,000 of 4,000 bytes · 25%",
        "4,000 of 4,000 bytes · 100%",
    ]
    assert "s left" in texts[1]
    percents = [percent for percent, _text in lines]
    assert percents == sorted(percents) and len(set(percents)) == 3


@pytest.mark.parametrize("operation", ["modify", "repair"])
def test_stop_during_the_download_leaves_no_partial_file(
    sandbox: Path, machine: FakeMachine, operation: str
) -> None:
    session = _installed(sandbox, machine)
    if operation == "repair":
        # The add-on is installed; a repair reinstalls the packages into the same environment.
        assert run_modify(make_session(session.env), include_addons=["mood"]) == EXIT_OK
    machine.mood_interrupt = True
    stopped = make_session(session.env)
    if operation == "modify":
        code = run_modify(stopped, include_addons=["mood"])
    else:
        code = run_repair(stopped, resync=True)
    assert code != EXIT_OK
    assert "cancelled (Ctrl+C)" in stopped.console.out.getvalue()
    # No staging folder (with its partial file) anywhere in the installation.
    assert list(session.layout.root.rglob(f"{MOOD_STAGING_PREFIX}*")) == []
    if operation == "repair":
        pointer = session.layout.read_pointer()
        assert pointer is not None and session.layout.venv(pointer.active).is_dir()


class _Reporting(Step):
    kind = "test.reporting"
    weight = 2

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        for fraction in (0.0, 0.5, 1.0):
            ctx.report(self.title, "working", fraction)


class _Quiet(Step):
    kind = "test.quiet"

    def apply(self, ctx: Context, record: dict[str, Any]) -> None:
        ctx.report(self.title, "starting", 0.0)


def test_a_steps_own_fraction_moves_its_share_of_the_bar(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = make_environment(sandbox, machine)
    session = make_session(env)
    ctx = _context(session, Manifest(root=str(session.layout.root), python=""), Secrets(), {})
    heard: list[tuple[str, str, float]] = []
    ctx.progress = lambda step, message, fraction: heard.append((step, message, fraction))
    journal = sandbox / "journal"
    journal.mkdir()
    result = Transaction(
        ctx, "test", [_Quiet("first"), _Reporting("second")], journal_dir=journal
    ).run()
    assert result.committed
    working = [fraction for step, message, fraction in heard if message in {"working", "starting"}]
    # The first step's start, then the second's (two thirds of the work) from a third to all.
    assert working == pytest.approx([0.0, 1 / 3, 2 / 3, 1.0])
    assert [fraction for _step, message, fraction in heard if message == "done"] == (
        pytest.approx([1 / 3, 1.0])
    )


def _child(script: str) -> list[str]:
    # The test's own interpreter (the project environment), isolated from the current folder.
    return [sys.executable, "-I", "-c", script]


def test_a_program_streams_its_lines_while_it_runs(tmp_path: Path) -> None:
    arrived: list[str] = []
    expected = ["line 0", "line 1", "line 2"]

    def acknowledge(line: str) -> None:
        arrived.append(line)
        if line in expected:
            (tmp_path / line).touch()

    result = run_command(
        _child(
            "from pathlib import Path\n"
            "import sys, time\n"
            f"root = Path({str(tmp_path)!r})\n"
            "for n in range(3):\n"
            "    line = f'line {n}'\n"
            "    print(line, file=sys.stderr, flush=True)\n"
            "    while not (root / line).is_file():\n"
            "        time.sleep(0.05)\n"
            "print('done')\n"
        ),
        timeout=60,
        on_stderr_line=acknowledge,
    )
    assert result.ok and result.stdout.strip() == "done"
    assert arrived == expected
    assert result.stderr.splitlines() == expected


def test_a_streamed_program_past_its_time_limit_is_ended(tmp_path: Path) -> None:
    result = run_command(
        _child("import sys,time\nprint('started', file=sys.stderr, flush=True)\ntime.sleep(60)\n"),
        timeout=1.0,
        on_stderr_line=lambda _line: None,
    )
    assert result.returncode == 124
    assert "started" in result.stderr and "timed out after 1 s" in result.stderr


def test_stop_ends_the_program_it_was_waiting_for(tmp_path: Path) -> None:
    marker = tmp_path / "still-running"

    def stop(line: str) -> None:
        if line == "downloading":
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_command(
            _child(
                "import sys,time,pathlib\n"
                "print('downloading', file=sys.stderr, flush=True)\n"
                "time.sleep(2)\n"
                f"pathlib.Path({str(marker)!r}).write_text('x')\n"
            ),
            timeout=60,
            on_stderr_line=stop,
        )
    time.sleep(3)
    # Ended with its whole process tree: it never went on to write behind the rollback.
    assert not marker.exists()


def test_stop_ends_a_program_without_streaming_too(tmp_path: Path, monkeypatch: Any) -> None:
    marker = tmp_path / "still-running"
    calls = {"n": 0}
    original = subprocess.Popen.communicate

    def interrupted(self: Any, *arguments: Any, **keywords: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            time.sleep(0.5)
            raise KeyboardInterrupt
        return original(self, *arguments, **keywords)

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_command(
            _child(
                "import time,pathlib\ntime.sleep(2)\n"
                f"pathlib.Path({str(marker)!r}).write_text('x')\n"
            ),
            timeout=60,
        )
    time.sleep(3)
    assert not marker.exists()
