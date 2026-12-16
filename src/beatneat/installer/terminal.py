"""Terminal capabilities and text graphics for the installer (standard library only).

Why the standard library and not Rich: the installer runs before BeatNeat's environment
exists (first install, or a repair of a broken one), offline from uv's cache, and in the classic
Windows console host; a pinned Rich would need its own cached wheel and an environment just to
draw the first screen. What the installer draws (boxes, colour, a progress bar, a checklist) is
small and fully testable as plain strings.

Degradation, in order: colour and box drawing in a VT-capable terminal (Windows Terminal,
PowerShell 7, the classic console host once VT processing is switched on, Linux and macOS
terminals); no colour when ``NO_COLOR`` is set or ``TERM`` is ``dumb``; plain ASCII text without
cursor control when the output is not a terminal (a pipe, a log, CI). The glyphs are all in the
classic code page 437 (box drawing, shade blocks, the square-root tick), so the console host's
default fonts show every one of them.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import textwrap
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, TextIO

ANSI_PATTERN: Final = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
Status = Literal["pass", "fail", "warn", "skip", "info", "run"]

_CODES: Final[Mapping[str, str]] = {
    "bold": "1",
    "dim": "2",
    "underline": "4",
    "reverse": "7",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
    "white": "37",
    "bright": "97",
}
# ENABLE_VIRTUAL_TERMINAL_PROCESSING for SetConsoleMode.
_WINDOWS_VT_FLAG: Final = 0x0004
_MIN_WIDTH: Final = 40
_MAX_WIDTH: Final = 160


@dataclass(frozen=True, slots=True)
class Glyphs:
    """The characters a box, a bar and a checklist are drawn with."""

    h: str
    v: str
    tl: str
    tr: str
    bl: str
    br: str
    dh: str
    dv: str
    dtl: str
    dtr: str
    dbl: str
    dbr: str
    full: str
    empty: str
    bullet: str
    pointer: str
    ok: str
    fail: str
    warn: str
    skip: str


# Code page 437 only (see the module docstring); escapes keep the source ASCII.
UNICODE_GLYPHS: Final = Glyphs(
    h="\u2500",
    v="\u2502",
    tl="\u250c",
    tr="\u2510",
    bl="\u2514",
    br="\u2518",
    dh="\u2550",
    dv="\u2551",
    dtl="\u2554",
    dtr="\u2557",
    dbl="\u255a",
    dbr="\u255d",
    full="\u2588",
    empty="\u2591",
    bullet="\u00b7",
    pointer="\u00bb",
    ok="\u221a",
    fail="X",
    warn="!",
    skip="-",
)
ASCII_GLYPHS: Final = Glyphs(
    h="-",
    v="|",
    tl="+",
    tr="+",
    bl="+",
    br="+",
    dh="=",
    dv="|",
    dtl="+",
    dtr="+",
    dbl="+",
    dbr="+",
    full="#",
    empty=".",
    bullet="*",
    pointer=">",
    ok="+",
    fail="X",
    warn="!",
    skip="-",
)
_STATUS_WORDS: Final[Mapping[Status, str]] = {
    "pass": "PASS",  # nosec B105 # a checklist word
    "fail": "FAIL",
    "warn": "WARN",
    "skip": "SKIP",
    "info": "INFO",
    "run": "....",
}
_STATUS_COLORS: Final[Mapping[Status, str]] = {
    "pass": "green",  # nosec B105 # a colour
    "fail": "red",
    "warn": "yellow",
    "skip": "dim",
    "info": "cyan",
    "run": "cyan",
}


@dataclass(frozen=True, slots=True)
class Caps:
    """What the terminal can show: colour, box drawing, cursor control and its size."""

    color: bool
    unicode: bool
    vt: bool
    interactive: bool
    width: int = 80
    height: int = 24

    @property
    def glyphs(self) -> Glyphs:
        return UNICODE_GLYPHS if self.unicode else ASCII_GLYPHS

    @property
    def plain(self) -> bool:
        """Plain text: no colour, no cursor control (a pipe, a log or ``--plain``)."""

        return not self.vt


def plain_caps(width: int = 80, height: int = 24) -> Caps:
    """Plain ASCII text without colour or cursor control (tests, logs, a pipe)."""

    return Caps(color=False, unicode=False, vt=False, interactive=False, width=width, height=height)


def _clamp_width(width: int) -> int:
    return max(_MIN_WIDTH, min(_MAX_WIDTH, width))


def can_encode(encoding: str | None, sample: str) -> bool:
    """Whether ``sample`` survives ``encoding`` (the box-drawing test of a stream)."""

    if not encoding:
        return False
    try:
        sample.encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return False
    return True


def enable_windows_vt(stream: TextIO) -> bool:
    """Switch on VT processing for a Windows console stream; False when it is not a console."""

    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        handle = msvcrt.get_osfhandle(stream.fileno())
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        mode = wintypes.DWORD()
        if not kernel32.GetConsoleMode(wintypes.HANDLE(handle), ctypes.byref(mode)):
            return False
        if mode.value & _WINDOWS_VT_FLAG:
            return True
        return bool(kernel32.SetConsoleMode(wintypes.HANDLE(handle), mode.value | _WINDOWS_VT_FLAG))
    except (AttributeError, ImportError, OSError, ValueError):
        return False


def detect_caps(
    *,
    stdout: TextIO | None = None,
    stdin: TextIO | None = None,
    environ: Mapping[str, str] | None = None,
    platform: str = sys.platform,
    force_plain: bool = False,
    force_ascii: bool = False,
    size: tuple[int, int] | None = None,
) -> Caps:
    """The capabilities of this process's terminal.

    Colour needs a terminal with VT processing and no ``NO_COLOR``; box drawing needs a terminal
    whose encoding has the glyphs; cursor control (in-place progress, cleared screens) needs VT.
    """

    out = stdout if stdout is not None else sys.stdout
    inp = stdin if stdin is not None else sys.stdin
    env = os.environ if environ is None else environ
    try:
        out_tty = out.isatty()
    except (AttributeError, ValueError):
        out_tty = False
    try:
        in_tty = inp.isatty()
    except (AttributeError, ValueError):
        in_tty = False
    columns, lines = size if size is not None else shutil.get_terminal_size((80, 24))
    width = _clamp_width(columns)
    height = max(10, lines)
    if force_plain or not out_tty or env.get("TERM") == "dumb":
        return Caps(
            color=False,
            unicode=False,
            vt=False,
            interactive=out_tty and in_tty,
            width=width,
            height=height,
        )
    vt = enable_windows_vt(out) if platform == "win32" else True
    # NO_COLOR (https://no-color.org): present and not empty.
    color = vt and not env.get("NO_COLOR")
    unicode = not force_ascii and can_encode(getattr(out, "encoding", None), UNICODE_GLYPHS.h)
    return Caps(
        color=color,
        unicode=unicode,
        vt=vt,
        interactive=in_tty,
        width=width,
        height=height,
    )


def strip_ansi(text: str) -> str:
    return ANSI_PATTERN.sub("", text)


def visible_len(text: str) -> int:
    return len(strip_ansi(text))


def style(caps: Caps, text: str, *names: str) -> str:
    """``text`` in the named styles (``bold``, ``green``...) when the terminal shows colour."""

    if not caps.color or not names or not text:
        return text
    codes = ";".join(_CODES[name] for name in names if name in _CODES)
    return f"\x1b[{codes}m{text}\x1b[0m" if codes else text


def pad(text: str, width: int) -> str:
    """``text`` padded with spaces to ``width`` visible characters."""

    return text + " " * max(0, width - visible_len(text))


def truncate(text: str, width: int) -> str:
    """Plain ``text`` cut to ``width`` characters, ending in '...' when cut."""

    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


_PATH_TOKEN: Final = re.compile(r"(?:[A-Za-z]:\\|\\\\|/)[^\s,;()]+")


def shorten_path(path: str, width: int) -> str:
    """``path`` shortened to ``width`` by replacing middle folders with '...': the drive (or
    root) and the last folders stay, so the file is still recognisable."""

    if len(path) <= width:
        return path
    separator = "\\" if "\\" in path else "/"
    parts = path.split(separator)
    head, rest = parts[0], parts[1:]
    kept: list[str] = []
    for part in reversed(rest):
        candidate = separator.join([head, "...", part, *kept])
        if len(candidate) > width:
            break
        kept.insert(0, part)
    if not kept:
        return path
    return separator.join([head, "...", *kept])


def fit_paths(text: str, width: int) -> str:
    """``text`` with its longest paths shortened until it fits ``width`` (when it can)."""

    for _ in range(8):
        excess = len(text) - width
        if excess <= 0:
            return text
        tokens = sorted(_PATH_TOKEN.finditer(text), key=lambda match: len(match.group(0)))
        if not tokens or len(tokens[-1].group(0)) < 24:
            return text
        token = tokens[-1]
        shorter = shorten_path(token.group(0), max(20, len(token.group(0)) - excess))
        if shorter == token.group(0):
            return text
        text = text[: token.start()] + shorter + text[token.end() :]
    return text


def wrap(text: str, width: int, *, indent: str = "") -> list[str]:
    """Plain ``text`` wrapped to ``width``; blank lines between paragraphs are kept."""

    width = max(10, width)
    result: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            result.append("")
            continue
        result.extend(
            textwrap.wrap(
                paragraph,
                width=width,
                initial_indent=indent,
                subsequent_indent=indent,
                break_long_words=True,
                break_on_hyphens=False,
            )
        )
    return result


def box(
    caps: Caps,
    lines: Iterable[str],
    *,
    width: int | None = None,
    title: str | None = None,
    heavy: bool = False,
    color: str = "cyan",
) -> list[str]:
    """``lines`` (already wrapped to fit) inside a box ``width`` characters wide."""

    g = caps.glyphs
    total = min(width or caps.width - 1, caps.width - 1)
    inner = total - 4
    h, v = (g.dh, g.dv) if heavy else (g.h, g.v)
    tl, tr, bl, br = (g.dtl, g.dtr, g.dbl, g.dbr) if heavy else (g.tl, g.tr, g.bl, g.br)
    if title:
        label = f" {truncate(title, inner - 2)} "
        top = (
            style(caps, tl + h, color)
            + style(caps, label, "bold")
            + style(caps, h * max(0, total - 3 - len(label)) + tr, color)
        )
    else:
        top = style(caps, tl + h * (total - 2) + tr, color)
    edge = style(caps, v, color)
    body = [f"{edge} {pad(line, inner)} {edge}" for line in lines]
    bottom = style(caps, bl + h * (total - 2) + br, color)
    return [top, *body, bottom]


def banner(caps: Caps, title: str, subtitle: str = "", *, width: int | None = None) -> list[str]:
    """The heavy box at the top of every screen: the product, then the screen's title."""

    total = min(width or caps.width - 1, caps.width - 1)
    inner = total - 4
    heading = style(caps, truncate(title, inner).center(inner), "bold", "bright")
    lines = [heading]
    if subtitle:
        lines.append(style(caps, truncate(subtitle, inner).center(inner), "cyan"))
    return box(caps, lines, width=total, heavy=True)


def rule(caps: Caps, title: str = "", *, width: int | None = None) -> str:
    """A horizontal rule, optionally with a section title in it."""

    total = min(width or caps.width - 1, caps.width - 1)
    g = caps.glyphs
    if not title:
        return style(caps, g.h * total, "dim")
    label = f" {title} "
    return (
        style(caps, g.h * 2, "dim")
        + style(caps, label, "bold")
        + style(caps, g.h * max(0, total - 2 - len(label)), "dim")
    )


def progress_bar(caps: Caps, done: float, total: float, *, width: int = 30) -> str:
    """``[#####.....]  45%`` (shade blocks in a terminal that shows them)."""

    fraction = 0.0 if total <= 0 else max(0.0, min(1.0, done / total))
    filled = round(fraction * width)
    g = caps.glyphs
    bar = style(caps, g.full * filled, "cyan") + style(caps, g.empty * (width - filled), "dim")
    return f"{bar} {round(fraction * 100):3d}%"


def status_mark(caps: Caps, status: Status) -> str:
    """The checklist mark of ``status``: a coloured glyph, or a word in plain text."""

    if caps.plain:
        return f"[{_STATUS_WORDS[status]}]"
    g = caps.glyphs
    glyph = {
        "pass": g.ok,
        "fail": g.fail,
        "warn": g.warn,
        "skip": g.skip,
        "info": g.bullet,
        "run": g.pointer,
    }[status]
    return style(caps, f" {glyph} ", "bold", _STATUS_COLORS[status])


_MIN_VALUE_WIDTH: Final = 30
_MAX_LABEL_COLUMN: Final = 36


def label_column(caps: Caps, titles: Iterable[str]) -> int:
    """The value column of a checklist: two spaces after its longest label, capped so the
    values keep at least 30 characters (and the column at most 36)."""

    width = caps.width - 1 - 4  # the mark and its space
    longest = max((len(title) for title in titles), default=0)
    cap = max(12, min(_MAX_LABEL_COLUMN, width - _MIN_VALUE_WIDTH))
    return min(longest + 2, cap)


def status_line(
    caps: Caps, status: Status, title: str, detail: str = "", *, column: int = 26
) -> list[str]:
    """One checklist row: the mark, the title and the detail in the value column (``column``
    characters after the mark: a long path is shortened, a long value wraps inside the column).
    A title longer than the column, or a column too narrow, puts the detail beneath the title."""

    mark = status_mark(caps, status)
    indent = visible_len(mark) + 1
    width = caps.width - 1 - indent
    title = truncate(title, width)
    shown = style(caps, title, "bold") if status == "fail" else title
    if detail and "\n" not in detail and len(title) + 2 <= column:
        value_width = width - column
        beside = fit_paths(detail, value_width)
        if len(beside) <= value_width:
            return [f"{mark} {shown}{' ' * (column - len(title))}{style(caps, beside, 'dim')}"]
        if value_width >= _MIN_VALUE_WIDTH:
            parts = [part for part in wrap(beside, value_width) if part]
            head = f"{mark} {shown}{' ' * (column - len(title))}{style(caps, parts[0], 'dim')}"
            tail = [" " * (indent + column) + style(caps, part, "dim") for part in parts[1:]]
            return [head, *tail]
    rows = [f"{mark} {shown}"]
    if detail:
        detail = fit_paths(detail, width)
        rows.extend(" " * indent + style(caps, part, "dim") for part in wrap(detail, width) if part)
    return rows


def key_values(
    caps: Caps, rows: Sequence[tuple[str, str]], *, width: int | None = None
) -> list[str]:
    """Aligned ``label  value`` rows, the value wrapped under itself."""

    if not rows:
        return []
    total = min(width or caps.width - 1, caps.width - 1)
    label_width = min(max(len(label) for label, _ in rows), max(12, total // 3))
    value_width = max(10, total - label_width - 2)
    out: list[str] = []
    for label, value in rows:
        parts = wrap(fit_paths(value, value_width), value_width) or [""]
        out.append(
            f"{style(caps, truncate(label, label_width).ljust(label_width), 'dim')}  {parts[0]}"
        )
        out.extend(" " * (label_width + 2) + part for part in parts[1:])
    return out


def clear_screen(caps: Caps) -> str:
    """The sequence that clears the screen (empty without cursor control)."""

    return "\x1b[2J\x1b[H" if caps.vt and caps.interactive else ""


def erase_line(caps: Caps) -> str:
    """Return to the line's start and erase it (in-place progress)."""

    return "\r\x1b[2K" if caps.vt else ""


__all__ = [
    "ASCII_GLYPHS",
    "UNICODE_GLYPHS",
    "Caps",
    "Glyphs",
    "Status",
    "banner",
    "box",
    "can_encode",
    "clear_screen",
    "detect_caps",
    "enable_windows_vt",
    "erase_line",
    "fit_paths",
    "key_values",
    "label_column",
    "pad",
    "plain_caps",
    "progress_bar",
    "rule",
    "shorten_path",
    "status_line",
    "status_mark",
    "strip_ansi",
    "style",
    "truncate",
    "visible_len",
    "wrap",
]
