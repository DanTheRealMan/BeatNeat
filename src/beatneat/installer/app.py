"""Calls into one installed version: its command line and the installer's bridge."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from beatneat.installer.bridge import MARKER, PHASE, PROGRESS
from beatneat.installer.environment import CommandResult, InstallerEnvironment
from beatneat.installer.launcher import source_package
from beatneat.installer.layout import InstallLayout
from beatneat.installer.logs import OperationLog

# The first start of a version just installed: its interpreter and libraries are read from disk
# for the first time, which can take minutes on a busy computer or while antivirus software
# scans them. Checks that start a new version (its version, the Qt platform plugin, the speech
# add-on) wait this long; they verify exactly the same thing.
FIRST_START_SECONDS = 600.0
FIRST_START_NOTE = "the first start of a new version can take a few minutes"


class BridgeError(RuntimeError):
    """The bridge refused or could not run; the message is safe to show and log."""


class AppVersion:
    """One version folder's interpreter, its ``beatneat`` commands and the bridge."""

    def __init__(
        self,
        env: InstallerEnvironment,
        layout: InstallLayout,
        version_id: str,
        log: OperationLog | None = None,
    ) -> None:
        self.env = env
        self.layout = layout
        self.version_id = version_id
        self.log = log

    @property
    def folder(self) -> Path:
        return self.layout.version_dir(self.version_id)

    @property
    def venv(self) -> Path:
        return self.layout.venv(self.version_id)

    @property
    def python(self) -> Path:
        return self.layout.venv_python(self.version_id, self.env.platform)

    @property
    def pythonw(self) -> Path:
        return self.layout.venv_python(self.version_id, self.env.platform, windowed=True)

    def exists(self) -> bool:
        return self.python.is_file()

    @property
    def module(self) -> str:
        return source_package(self.folder / "src").name

    def cli(
        self, *arguments: str, timeout: float = 600.0, log_output: bool = True
    ) -> CommandResult:
        """``beatneat ARGUMENTS`` with this version (run as ``python -m beatneat``)."""

        result = self.env.run(
            [self.python, "-m", self.module, *arguments],
            cwd=self.env.locations.home if self.env.locations.home.is_dir() else None,
            timeout=timeout,
            app_venv=self.venv,
        )
        if self.log is not None:
            self.log.info(f"beatneat {' '.join(arguments)}: exit {result.returncode}")
            if log_output:
                self.log.output("beatneat", f"{result.stdout}\n{result.stderr}")
        return result

    def bridge(
        self,
        command: str,
        payload: Mapping[str, Any] | None = None,
        *,
        timeout: float = 900.0,
        log_output: bool = True,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        keep_running: Callable[[], bool] | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Run a bridge command; its result, or :class:`BridgeError` with its reason.

        ``on_progress`` (0.8.59) hears each progress line the command reports while it runs
        (``{"done", "total", "item"}``, a download's bytes)."""

        document = json.dumps({**dict(payload or {}), "sent_at": time.time()})
        started = time.perf_counter()
        listen = None if on_progress is None else _progress_lines(on_progress)
        result = self.env.run(
            [self.python, "-m", f"{self.module}.installer.bridge", command],
            cwd=self.env.locations.home if self.env.locations.home.is_dir() else None,
            stdin=document,
            timeout=timeout,
            app_venv=self.venv,
            on_stderr_line=listen,
            keep_running=keep_running,
            extra_env=extra_env,
        )
        if result.returncode == 130 and keep_running is not None:
            raise BridgeError("Setup was stopped by request.")
        answer: dict[str, Any] | None = None
        for line in reversed(result.stdout.splitlines()):
            if line.startswith(MARKER):
                try:
                    parsed = json.loads(line[len(MARKER) :])
                except ValueError:
                    break
                answer = parsed if isinstance(parsed, dict) else None
                break
        elapsed = time.perf_counter() - started
        phases = [line for line in result.stderr.splitlines() if line.startswith(PHASE)]
        modules = [line for line in result.stderr.splitlines() if line.startswith("DLLs loaded")]
        qt_lines = [
            line.strip()
            for line in result.stderr.splitlines()
            if line.startswith(("qt.", "QFactoryLoader")) or "qt.qpa" in line
        ]
        if self.log is not None:
            self.log.info(f"bridge {command}: exit {result.returncode} in {elapsed:.1f} s")
            if log_output and result.returncode != 0:
                self.log.output(f"bridge {command}", result.stderr)
        if answer is None:
            reached = f"; last step: {phases[-1][len(PHASE) :]} s" if phases else ""
            if qt_lines:
                reached += f"; Qt's last message: {qt_lines[-1][:300]}"
            if modules:
                reached += f"; {modules[-1][:600]}"
            raise BridgeError(
                f"{command} did not answer ({result.summary()}{reached})"
                if result.returncode
                else f"{command} gave no result"
            )
        if not answer.get("ok"):
            raise BridgeError(str(answer.get("error", f"{command} failed")))
        answer["elapsed"] = round(elapsed, 2)
        return answer


def _progress_lines(on_progress: Callable[[dict[str, Any]], None]) -> Callable[[str], None]:
    """A stderr listener that hands each well-formed :data:`PROGRESS` line to ``on_progress``."""

    def listen(line: str) -> None:
        if not line.startswith(PROGRESS):
            return
        try:
            document = json.loads(line[len(PROGRESS) :])
        except ValueError:
            return
        if (
            isinstance(document, dict)
            and type(document.get("done")) is int
            and type(document.get("total")) is int
            and int(document["total"]) > 0
        ):
            on_progress(document)

    return listen


def version_of(result: CommandResult) -> str | None:
    """Read the current command or a previous installation being upgraded or restored."""

    for line in result.stdout.splitlines():
        for prefix in ("BeatNeat ", "MP3 Cleaner "):
            if line.startswith(prefix):
                return line.removeprefix(prefix).strip()
    return None


__all__ = ["FIRST_START_NOTE", "FIRST_START_SECONDS", "AppVersion", "BridgeError", "version_of"]
