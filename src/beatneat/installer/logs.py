"""The operation log: every step the installer takes, with no secret in it.

Secrets never reach the log by construction: a credential is typed with hidden input, kept in
memory (:class:`Secrets`), and handed to the installed app's keyring code on a pipe, never on a
command line or in a file. As a second line of defence every line is redacted before it is
written. The filter covers registered secrets, the installed application identifier and
Bearer tokens.
"""

from __future__ import annotations

import contextlib
import re
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from beatneat.installer.terminal import strip_ansi
from beatneat.providers.acoustid_keys import application_key_log_filter

REDACTED: Final = "[secret]"
_BEARER: Final = re.compile(r"(?i)(bearer\s+)[^\s\"']+")
_MAX_OUTPUT_LINES: Final = 40


def utc_stamp(moment: datetime | None = None) -> str:
    """A compact UTC time for file and folder names: ``20261121T183000Z``."""

    return (moment or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")


def utc_iso(moment: datetime | None = None) -> str:
    return (moment or datetime.now(UTC)).replace(microsecond=0).isoformat()


@dataclass(slots=True)
class Secrets:
    """Credentials typed by the user, in memory only. ``repr`` never shows a value."""

    _values: dict[str, str] = field(default_factory=dict, repr=False)

    def set(self, name: str, value: str) -> None:
        cleaned = value.strip()
        if cleaned:
            self._values[name] = cleaned
        else:
            self._values.pop(name, None)

    def get(self, name: str) -> str | None:
        return self._values.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._values))

    def values(self) -> tuple[str, ...]:
        return tuple(self._values.values())

    def __bool__(self) -> bool:
        return bool(self._values)

    def __repr__(self) -> str:
        return f"Secrets(names={list(self.names())!r})"

    @classmethod
    def from_environment(cls, references: Mapping[str, str], environ: Mapping[str, str]) -> Secrets:
        """Secrets named in an answers file by environment variable (never by value)."""

        secrets = cls()
        for name, variable in references.items():
            value = environ.get(variable, "")
            if value.strip():
                secrets.set(name, value)
        return secrets


class OperationLog:
    """A timestamped, redacted log of one operation's steps.

    Lines written before the log has a file (the checks before the install root exists) are
    kept and written when :meth:`attach` gives it one.
    """

    def __init__(self, operation: str, *, clock: Callable[[], datetime] | None = None) -> None:
        self.operation = operation
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._secrets: set[str] = set()
        self._filter_application = application_key_log_filter(REDACTED)
        self._pending: list[str] = []
        self._path: Path | None = None
        self.lines: list[str] = []

    @property
    def path(self) -> Path | None:
        return self._path

    def register_secret(self, value: str | None) -> None:
        """Redact ``value`` wherever it might appear (it is never written on purpose)."""

        if value and len(value.strip()) >= 4:
            with self._lock:
                self._secrets.add(value.strip())

    def register_secrets(self, secrets: Secrets) -> None:
        for value in secrets.values():
            self.register_secret(value)

    def redact(self, text: str) -> str:
        text = strip_ansi(text)
        with self._lock:
            secrets = sorted(self._secrets, key=len, reverse=True)
        for secret in secrets:
            text = text.replace(secret, REDACTED)
        text = _BEARER.sub(lambda match: match.group(1) + REDACTED, text)
        return self._filter_application(text)

    def attach(self, path: Path) -> None:
        """Write to ``path`` from now on (appending), after the lines kept so far."""

        path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            pending = list(self._pending)
            self._pending.clear()
            self._path = path
        if pending:
            with path.open("a", encoding="utf-8") as handle:
                handle.write("".join(line + "\n" for line in pending))

    def move_to(self, path: Path) -> Path:
        """Move the log file (a rolled-back install removes the root); returns the new path."""

        with self._lock:
            current = self._path
        if current is None or not current.is_file():
            self.attach(path)
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        content = current.read_text(encoding="utf-8")
        path.write_text(content, encoding="utf-8")
        with self._lock:
            self._path = path
        with contextlib.suppress(OSError):
            current.unlink()
        return path

    def write(self, level: str, message: str) -> None:
        line = f"{self._clock().strftime('%Y-%m-%dT%H:%M:%SZ')}  {level:<5}  {self.redact(message)}"
        with self._lock:
            self.lines.append(line)
            path = self._path
            if path is None:
                self._pending.append(line)
                return
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def info(self, message: str) -> None:
        self.write("INFO", message)

    def step(self, message: str) -> None:
        self.write("STEP", message)

    def warn(self, message: str) -> None:
        self.write("WARN", message)

    def error(self, message: str) -> None:
        self.write("ERROR", message)

    def output(self, label: str, text: str) -> None:
        """A command's output, its last lines only, each redacted."""

        lines = [line for line in text.splitlines() if line.strip()]
        if not lines:
            return
        shown = lines[-_MAX_OUTPUT_LINES:]
        if len(lines) > len(shown):
            self.write("OUT", f"{label}: ({len(lines) - len(shown)} earlier lines not kept)")
        for line in shown:
            self.write("OUT", f"{label}: {line}")

    def iter_lines(self) -> Iterator[str]:
        with self._lock:
            return iter(list(self.lines))


__all__ = ["REDACTED", "OperationLog", "Secrets", "utc_iso", "utc_stamp"]
