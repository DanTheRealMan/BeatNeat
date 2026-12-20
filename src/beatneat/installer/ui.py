"""The installer's screens and prompts.

Every screen is drawn with :mod:`beatneat.installer.terminal` (boxes, colour, a progress bar
and a checklist that degrade to plain text). Prompts read whole lines (the console's own line
editing works everywhere); a credential is read with :func:`getpass.getpass`, which never shows
what is typed. ``q`` or an end of input at any prompt quits before anything changed.
"""

from __future__ import annotations

import getpass
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import TextIO

from beatneat.installer.terminal import (
    Caps,
    Status,
    banner,
    box,
    clear_screen,
    erase_line,
    fit_paths,
    key_values,
    label_column,
    progress_bar,
    rule,
    status_line,
    style,
    truncate,
    wrap,
)
from beatneat.ui import review_messages as words

PRODUCT_TITLE = words.INSTALLER_TITLE.text


def pasted_path(value: str) -> str:
    """Remove the outer quotes a shell or file manager adds when copying a path."""
    value = value.strip()
    if len(value) >= 2 and value[0] in {'"', "'"} and value[-1] == value[0]:
        return value[1:-1]
    return value


class Cancelled(Exception):
    """The user quit at a prompt (nothing has changed yet)."""


@dataclass(slots=True)
class Toggle:
    key: str
    label: str
    detail: str
    value: bool
    recommended: bool = True


class Console:
    """Output and prompts for one terminal (or a pipe, or a test's strings)."""

    def __init__(
        self,
        caps: Caps,
        *,
        out: TextIO | None = None,
        inp: TextIO | None = None,
        read_secret: Callable[[str], str] | None = None,
        clear: bool = True,
    ) -> None:
        self.caps = caps
        self.out = out if out is not None else sys.stdout
        self.inp = inp if inp is not None else sys.stdin
        self._read_secret = read_secret or getpass.getpass
        self._clear = clear
        self._in_progress = False
        self._last_progress = ""

    # Output ------------------------------------------------------------------------------------

    def write(self, text: str = "") -> None:
        self._end_progress_line()
        self.out.write(text + "\n")
        self.out.flush()

    def lines(self, rows: Iterable[str]) -> None:
        for row in rows:
            self.write(row)

    def paragraph(self, text: str, *styles: str) -> None:
        for line in wrap(text, self.caps.width - 3, indent=" "):
            self.write(style(self.caps, line, *styles) if styles else line)

    def screen(self, title: str, step: tuple[int, int] | None = None) -> None:
        """A new screen: cleared (in an interactive terminal) under the banner."""

        self._end_progress_line()
        if self._clear:
            self.out.write(clear_screen(self.caps))
        subtitle = title if step is None else f"{title}   (step {step[0]} of {step[1]})"
        self.lines(banner(self.caps, words.INSTALLER_TITLE(), subtitle))
        self.write()

    def section(self, title: str) -> None:
        self.write()
        self.write(rule(self.caps, title))

    def box(self, title: str, rows: Sequence[str], *, color: str = "cyan") -> None:
        inner = self.caps.width - 5
        wrapped: list[str] = []
        for row in rows:
            wrapped.extend(wrap(fit_paths(row, inner), inner) if row else [""])
        self.lines(box(self.caps, wrapped, title=title, color=color))

    def status(self, status: Status, title: str, detail: str = "", *, column: int = 26) -> None:
        self.lines(status_line(self.caps, status, title, detail, column=column))

    def column_for(self, titles: Sequence[str]) -> int:
        """The aligned value column for a checklist of ``titles``."""

        return label_column(self.caps, titles)

    def key_values(self, rows: Sequence[tuple[str, str]]) -> None:
        """Aligned label and value rows, indented like the paragraphs."""

        self.lines(" " + row for row in key_values(self.caps, rows, width=self.caps.width - 2))

    # Progress ----------------------------------------------------------------------------------

    def progress(self, fraction: float, title: str, message: str = "") -> None:
        """The progress bar, redrawn in place in a terminal; a line per change otherwise."""

        bar = progress_bar(self.caps, fraction * 100, 100, width=24)
        if self.caps.vt:
            text = truncate(f"{title}: {message}" if message else title, self.caps.width - 36)
            self.out.write(f"{erase_line(self.caps)}  {bar}  {text}")
            self.out.flush()
            self._in_progress = True
            return
        line = f"  {round(fraction * 100):3d}%  {title}" + (f": {message}" if message else "")
        if line != self._last_progress:
            self._last_progress = line
            self.out.write(line + "\n")
            self.out.flush()

    def _end_progress_line(self) -> None:
        if self._in_progress:
            self.out.write(erase_line(self.caps))
            self._in_progress = False

    # Prompts -----------------------------------------------------------------------------------

    def _read_line(self, label: str) -> str:
        self._end_progress_line()
        self.out.write(label)
        self.out.flush()
        line = self.inp.readline()
        if line == "":
            self.out.write("\n")
            raise Cancelled
        value = line.strip()
        if value.lower() in {"q", "quit"}:
            raise Cancelled
        return value

    def ask(self, question: str, default: str = "") -> str:
        hint = f" [{default}]" if default else ""
        label = f" {style(self.caps, question, 'bold')}{style(self.caps, hint, 'dim')}: "
        return self._read_line(label) or default

    def confirm(self, question: str, default: bool = True, *, writes: bool = False) -> bool:
        choices = "Y/n" if default else "y/N"
        styles = ("bold", "yellow") if writes else ("bold",)
        while True:
            label = f" {style(self.caps, question, *styles)} [{choices}]: "
            answer = self._read_line(label).lower()
            if not answer:
                return default
            if answer in {"y", "yes"}:
                return True
            if answer in {"n", "no"}:
                return False
            self.write(style(self.caps, "  Please answer y or n (q quits).", "yellow"))

    def choose(self, question: str, options: Sequence[tuple[str, str, str]], default: str) -> str:
        """One of ``options`` (key, label, one-line detail), by number; Enter keeps the default."""

        self.write(f" {style(self.caps, question, 'bold')}")
        for index, (key, label, detail) in enumerate(options, start=1):
            marker = style(self.caps, "(recommended)", "green") if key == default else ""
            self.write(f"   {style(self.caps, str(index), 'cyan', 'bold')}  {label} {marker}")
            if detail:
                for line in wrap(fit_paths(detail, self.caps.width - 10), self.caps.width - 10):
                    self.write("      " + style(self.caps, line, "dim"))
        default_index = next((i for i, (k, _, _) in enumerate(options, start=1) if k == default), 1)
        while True:
            answer = self._read_line(f" Choice [{default_index}]: ")
            if not answer:
                return default
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                return options[int(answer) - 1][0]
            self.write(style(self.caps, f"  Type 1 to {len(options)} (q quits).", "yellow"))

    def toggles(
        self, items: list[Toggle], *, redraw: Callable[[], None] | None = None
    ) -> dict[str, bool]:
        """A checklist the user switches by number; Enter accepts it. ``redraw`` draws the
        screen again (cleared, in a terminal) before the list is shown again."""

        values = {item.key: item.value for item in items}
        first = True
        while True:
            if not first and redraw is not None:
                redraw()
            first = False
            for index, item in enumerate(items, start=1):
                mark = "[x]" if values[item.key] else "[ ]"
                tag = style(self.caps, "recommended", "green") if item.recommended else ""
                head = f"   {style(self.caps, str(index).rjust(2), 'cyan', 'bold')}  "
                self.write(f"{head}{style(self.caps, mark, 'bold')} {item.label}  {tag}")
                for line in wrap(item.detail, self.caps.width - 13):
                    self.write("          " + style(self.caps, line, "dim"))
            answer = self._read_line(
                " Type numbers to switch them on or off (for example 3 5), Enter to continue: "
            )
            if not answer:
                return values
            for token in answer.replace(",", " ").split():
                if token.isdigit() and 1 <= int(token) <= len(items):
                    key = items[int(token) - 1].key
                    values[key] = not values[key]
            if redraw is None:
                self.write()

    def secret(self, question: str) -> str:
        """A credential, typed hidden (never shown, never kept on disk). Empty skips it."""

        self._end_progress_line()
        prompt = f" {question} (typing is hidden; Enter skips): "
        try:
            value = self._read_secret(prompt)
        except EOFError as exc:
            raise Cancelled from exc
        return value.strip()

    def pause(self, message: str = "Press Enter to continue (q quits)") -> None:
        self._read_line(f" {style(self.caps, message, 'dim')} ")


__all__ = ["PRODUCT_TITLE", "Cancelled", "Console", "Toggle"]
