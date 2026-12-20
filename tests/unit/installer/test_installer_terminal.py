"""The installer's text graphics and their plain-text fallback."""

from __future__ import annotations

import io

from beatneat.installer import terminal
from beatneat.installer.terminal import (
    ASCII_GLYPHS,
    UNICODE_GLYPHS,
    Caps,
    banner,
    box,
    detect_caps,
    key_values,
    plain_caps,
    progress_bar,
    status_line,
    status_mark,
    strip_ansi,
    style,
    visible_len,
    wrap,
)


class _Stream(io.StringIO):
    def __init__(self, tty: bool, encoding: str = "utf-8") -> None:
        super().__init__()
        self._tty = tty
        self._encoding = encoding

    def isatty(self) -> bool:
        return self._tty

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return self._encoding


def _caps(**overrides: object) -> Caps:
    values: dict[str, object] = {
        "color": True,
        "unicode": True,
        "vt": True,
        "interactive": True,
        "width": 80,
        "height": 24,
    }
    values.update(overrides)
    return Caps(**values)  # type: ignore[arg-type]


def test_not_a_terminal_degrades_to_plain_ascii_text() -> None:
    caps = detect_caps(stdout=_Stream(False), stdin=_Stream(False), environ={}, size=(80, 24))

    assert caps.plain and not caps.color and not caps.unicode and not caps.interactive
    assert caps.glyphs is ASCII_GLYPHS


def test_no_color_keeps_box_drawing_but_drops_colour() -> None:
    caps = detect_caps(
        stdout=_Stream(True),
        stdin=_Stream(True),
        environ={"NO_COLOR": "1"},
        platform="linux",
        size=(100, 30),
    )

    assert caps.vt and caps.unicode and not caps.color
    assert style(caps, "text", "red") == "text"


def test_empty_no_color_still_allows_colour_and_dumb_terminals_are_plain() -> None:
    coloured = detect_caps(
        stdout=_Stream(True), stdin=_Stream(True), environ={"NO_COLOR": ""}, platform="linux"
    )
    dumb = detect_caps(
        stdout=_Stream(True), stdin=_Stream(True), environ={"TERM": "dumb"}, platform="linux"
    )

    assert coloured.color
    assert dumb.plain and not dumb.color


def test_an_encoding_without_box_drawing_falls_back_to_ascii() -> None:
    caps = detect_caps(
        stdout=_Stream(True, encoding="ascii"),
        stdin=_Stream(True),
        environ={},
        platform="linux",
    )

    assert not caps.unicode
    assert caps.glyphs is ASCII_GLYPHS


def test_windows_without_vt_processing_draws_no_colour(monkeypatch: object) -> None:
    import pytest

    patcher = pytest.MonkeyPatch()
    patcher.setattr(terminal, "enable_windows_vt", lambda stream: False)
    try:
        caps = detect_caps(stdout=_Stream(True), stdin=_Stream(True), environ={}, platform="win32")
    finally:
        patcher.undo()

    assert not caps.vt and not caps.color
    assert caps.plain


def test_widths_are_clamped_for_tiny_and_huge_terminals() -> None:
    small = detect_caps(stdout=_Stream(False), stdin=_Stream(False), environ={}, size=(20, 5))
    large = detect_caps(stdout=_Stream(False), stdin=_Stream(False), environ={}, size=(400, 90))

    assert small.width == 40 and small.height == 10
    assert large.width == 160


def test_every_glyph_is_in_code_page_437() -> None:
    for value in vars(UNICODE_GLYPHS.__class__)["__slots__"]:
        glyph = getattr(UNICODE_GLYPHS, value)
        glyph.encode("cp437")


def test_boxes_fit_the_width_in_both_modes() -> None:
    for caps in (_caps(), plain_caps(80, 24), _caps(width=120)):
        rows = box(caps, ["one line", "another"], title="Title")
        assert len({visible_len(row) for row in rows}) == 1
        assert all(visible_len(row) <= caps.width - 1 for row in rows)
        heading = banner(caps, "BeatNeat setup", "Welcome")
        assert all(visible_len(row) <= caps.width - 1 for row in heading)


def test_plain_output_has_no_escape_sequences() -> None:
    caps = plain_caps()
    rendered = "\n".join(
        [
            *box(caps, ["x"], title="t"),
            progress_bar(caps, 1, 2),
            *status_line(caps, "pass", "Version", "0.8.36"),
            *key_values(caps, [("a", "b")]),
        ]
    )

    assert "\x1b" not in rendered
    assert rendered == strip_ansi(rendered)
    assert "[PASS]" in rendered


def test_status_marks_are_words_in_plain_text_and_glyphs_in_colour() -> None:
    assert status_mark(plain_caps(), "fail") == "[FAIL]"
    coloured = status_mark(_caps(), "pass")
    assert UNICODE_GLYPHS.ok in coloured and "\x1b[" in coloured


def test_progress_bar_reports_percent_and_clamps() -> None:
    caps = plain_caps()

    assert progress_bar(caps, 0, 0).endswith("  0%")
    assert progress_bar(caps, 5, 10).endswith(" 50%")
    assert progress_bar(caps, 20, 10).endswith("100%")


def test_wrap_keeps_paragraph_breaks_and_long_words() -> None:
    lines = wrap("first paragraph\n\nsecond " + "x" * 30, 12)

    assert "" in lines
    assert all(len(line) <= 12 for line in lines)


def test_status_line_wraps_details_under_the_title() -> None:
    caps = plain_caps(50, 20)
    rows = status_line(caps, "warn", "Free disk space", "word " * 30)

    assert rows[0].startswith("[WARN] Free disk space")
    assert len(rows) > 2
    assert all(len(row) <= caps.width - 1 for row in rows)


SEP = chr(92)  # a Windows path separator


def test_long_paths_keep_their_drive_and_last_folders() -> None:
    from beatneat.installer.terminal import fit_paths, shorten_path

    path = r"C:\Users\someone\AppData\Local\Microsoft\WinGet\Packages\AcoustID\fpcalc.exe"
    short = shorten_path(path, 40)
    assert short.startswith("C:" + SEP + "..." + SEP)
    assert short.endswith("AcoustID" + SEP + "fpcalc.exe")
    assert len(short) <= 40
    assert shorten_path("/usr/local/lib/x/y/z/fpcalc", 18).endswith("/fpcalc")
    assert shorten_path("short", 40) == "short"
    text = f"1.6.0 at {path}"
    assert len(fit_paths(text, 50)) <= 50 and fit_paths(text, 50).startswith("1.6.0 at C:")
    assert fit_paths("no paths here at all", 5) == "no paths here at all"


def test_a_short_detail_sits_beside_its_title() -> None:
    caps = plain_caps(80, 24)
    rows = status_line(caps, "pass", "uv", r"C:\Users\someone\.local\bin\uv.exe")
    assert len(rows) == 1 and rows[0].startswith("[PASS] uv") and "uv.exe" in rows[0]
    folders = SEP.join(f"folder{index}" for index in range(30))
    long_path = "C:" + SEP + folders + SEP + "fpcalc.exe"
    beside = status_line(caps, "pass", "Chromaprint fpcalc", f"1.5.1 at {long_path}")
    assert len(beside) == 1 and len(beside[0]) <= 79 and beside[0].endswith("fpcalc.exe")


def test_checklist_values_line_up_in_one_column_at_80_and_120() -> None:
    from beatneat.installer.terminal import label_column

    titles = ["Version", "Desktop (Qt platform plugin)", "Claude Code MCP registration", "Shortcut"]
    for width in (80, 120):
        caps = plain_caps(width, 24)
        column = label_column(caps, titles)
        assert column == len("Claude Code MCP registration") + 2
        starts = set()
        for title in titles:
            rows = status_line(caps, "pass", title, "a value", column=column)
            assert len(rows) == 1
            starts.add(rows[0].index("a value"))
        assert len(starts) == 1
        long_value = "database: ready; integrity: ok; schema revision: 0092_schema_converge"
        wrapped = status_line(caps, "pass", "Health check (doctor)", long_value, column=column)
        assert all(len(row) <= width - 1 for row in wrapped)
        if width == 80:
            assert len(wrapped) == 2
            continuation = len(wrapped[1]) - len(wrapped[1].lstrip())
            assert continuation == wrapped[0].index("database")


def test_the_label_column_is_capped_so_values_keep_room() -> None:
    from beatneat.installer.terminal import label_column

    caps = plain_caps(80, 24)
    column = label_column(caps, ["x" * 60])
    assert column <= 36 and 80 - 1 - 4 - column >= 30
    rows = status_line(caps, "pass", "x" * 60, "value", column=column)
    assert rows[1].strip() == "value"
