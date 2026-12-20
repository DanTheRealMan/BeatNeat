"""Register the bundled open-licensed fonts before the first window is built.

The design system's three faces ship with the application under ``assets/fonts/`` (SIL Open Font
License 1.1; the folder's README lists the files and their licence): Barlow SemiBold for titles
and headings, IBM Plex Sans for text and IBM Plex Mono for data. Each style sheet names the
bundled family first and the Windows face that carried the role before as its fallback
(``ui/theme.py``: Bahnschrift, Segoe UI, Cascadia Mono), so a missing or unreadable file only
falls back to the next family. The fallback is recorded once per process in the diagnostic log.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtGui import QFontDatabase, QGuiApplication

FONT_DIRECTORY: Final = Path(__file__).resolve().parents[1] / "assets" / "fonts"
FONT_SUFFIXES: Final = frozenset({".ttf", ".otf"})
# The files the release bundles (assets/fonts/README.md), each with its family's OFL.txt.
EXPECTED_FONT_FILES: Final = (
    "Barlow-SemiBold.ttf",
    "IBMPlexSans[wdth,wght].ttf",
    "IBMPlexMono-Regular.ttf",
    "IBMPlexMono-SemiBold.ttf",
)

_fallback_logged = False


@dataclass(frozen=True, slots=True)
class FontRegistration:
    """What one registration pass loaded and what falls back to the next family."""

    families: tuple[str, ...]
    loaded: tuple[str, ...]
    failed: tuple[str, ...]
    missing: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return not self.failed and not self.missing


def font_files(directory: Path = FONT_DIRECTORY) -> tuple[Path, ...]:
    """The font files in ``directory`` (TrueType and OpenType), in name order."""

    if not directory.is_dir():
        return ()
    return tuple(
        path
        for path in sorted(directory.iterdir())
        if path.is_file() and path.suffix.casefold() in FONT_SUFFIXES
    )


def register_bundled_fonts(
    directory: Path = FONT_DIRECTORY,
    *,
    expected: tuple[str, ...] = EXPECTED_FONT_FILES,
) -> FontRegistration:
    """Register every font file in ``directory`` with Qt's application font database.

    Needs a ``QGuiApplication``. A file Qt cannot read is skipped and an expected file that is
    absent is noted; neither raises, because the style sheets' next family takes over. The first
    pass that falls back writes one ``bundled_fonts_fallback`` diagnostic event.
    """

    if QGuiApplication.instance() is None:
        # Qt registers application fonts only once a QGuiApplication exists (without one it
        # aborts the process): nothing is registered and every style sheet falls back.
        return _logged(FontRegistration((), (), (), tuple(expected)))
    families: list[str] = []
    loaded: list[str] = []
    failed: list[str] = []
    for path in font_files(directory):
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            failed.append(path.name)
            continue
        loaded.append(path.name)
        for family in QFontDatabase.applicationFontFamilies(font_id):
            if family not in families:
                families.append(family)
    present = {path.name for path in font_files(directory)}
    missing = tuple(name for name in expected if name not in present)
    return _logged(
        FontRegistration(
            families=tuple(families),
            loaded=tuple(loaded),
            failed=tuple(failed),
            missing=missing,
        )
    )


def diagnostic_event(event: str, **fields: object) -> None:
    """Write one diagnostic event (0.8.64: the logging library loads only for a fallback, so the
    start-up window, which registers the fonts first, is drawn before it loads)."""

    from beatneat.logging import diagnostic_event as write_event

    write_event(event, **fields)


def _logged(registration: FontRegistration) -> FontRegistration:
    """Write the one ``bundled_fonts_fallback`` event of a process that falls back."""

    global _fallback_logged
    if not registration.complete and not _fallback_logged:
        _fallback_logged = True
        diagnostic_event(
            "bundled_fonts_fallback",
            missing=list(registration.missing),
            failed=list(registration.failed),
            families=list(registration.families),
        )
    return registration


__all__ = [
    "EXPECTED_FONT_FILES",
    "FONT_DIRECTORY",
    "FONT_SUFFIXES",
    "FontRegistration",
    "font_files",
    "register_bundled_fonts",
]
