"""The bundled-font loader (ui/fonts.py): every file registers before the first window, and a
missing or unreadable file falls back to the next family, logged once. Since 0.8.4 the release
ships the complete set: Barlow SemiBold, IBM Plex Sans (a variable font) and IBM Plex Mono."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtGui import QFont, QFontInfo
from PySide6.QtWidgets import QLabel

from beatneat.ui import fonts
from beatneat.ui.fonts import (
    EXPECTED_FONT_FILES,
    FONT_DIRECTORY,
    font_files,
    register_bundled_fonts,
)
from beatneat.ui.theme import DISPLAY_FAMILIES, MONO_FAMILIES, TEXT_FAMILIES


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(fonts, "_fallback_logged", False)
    monkeypatch.setattr(
        fonts, "diagnostic_event", lambda event, **fields: events.append((event, fields))
    )
    return events


def test_the_package_ships_the_font_folder_with_its_readme_and_licence_note() -> None:
    assert FONT_DIRECTORY.is_dir()
    readme = (FONT_DIRECTORY / "README.md").read_text(encoding="utf-8")
    for name in EXPECTED_FONT_FILES:
        assert f"`{name}`" in readme, name
    assert "SIL Open Font License" in readme
    # Only fonts, licences and the README live there (the wheel ships the whole folder).
    for path in FONT_DIRECTORY.iterdir():
        assert path.suffix.casefold() in {".ttf", ".otf", ".txt", ".md"}, path.name
    notices = (Path(__file__).resolve().parents[2] / "THIRD_PARTY_NOTICES.md").read_text(
        encoding="utf-8"
    )
    assert "Bundled fonts" in notices and "IBM Plex Mono" in notices and "Barlow" in notices


def test_each_bundled_family_leads_a_stack_with_a_windows_fallback() -> None:
    assert DISPLAY_FAMILIES[0] == "Barlow" and "Bahnschrift" in DISPLAY_FAMILIES
    assert TEXT_FAMILIES[0] == "IBM Plex Sans" and "Segoe UI" in TEXT_FAMILIES
    assert MONO_FAMILIES[0] == "IBM Plex Mono" and "Cascadia Mono" in MONO_FAMILIES


def test_no_font_files_fall_back_silently_and_log_once(
    qtbot: Any, tmp_path: Path, logged: list[tuple[str, dict[str, Any]]]
) -> None:
    del qtbot  # a QApplication for the font database
    (tmp_path / "README.md").write_text("not a font", encoding="utf-8")

    first = register_bundled_fonts(tmp_path)
    second = register_bundled_fonts(tmp_path)

    assert font_files(tmp_path) == ()
    assert first.families == first.loaded == first.failed == ()
    assert first.missing == EXPECTED_FONT_FILES
    assert not first.complete
    assert second == first
    assert [event for event, _fields in logged] == ["bundled_fonts_fallback"]
    assert logged[0][1]["missing"] == list(EXPECTED_FONT_FILES)


def test_a_missing_folder_is_no_error(
    qtbot: Any, tmp_path: Path, logged: list[tuple[str, dict[str, Any]]]
) -> None:
    del qtbot
    registration = register_bundled_fonts(tmp_path / "absent")

    assert registration.loaded == ()
    assert registration.missing == EXPECTED_FONT_FILES
    assert len(logged) == 1


def test_a_broken_font_file_is_skipped_and_named(
    qtbot: Any, tmp_path: Path, logged: list[tuple[str, dict[str, Any]]]
) -> None:
    del qtbot
    fake = tmp_path / "IBMPlexMono-Regular.ttf"
    fake.write_bytes(b"\x00\x01\x00\x00 this is not a TrueType font")

    registration = register_bundled_fonts(tmp_path)

    assert font_files(tmp_path) == (fake,)
    assert registration.failed == ("IBMPlexMono-Regular.ttf",)
    assert registration.loaded == () and registration.families == ()
    assert "IBMPlexMono-Regular.ttf" not in registration.missing
    assert logged[0][1]["failed"] == ["IBMPlexMono-Regular.ttf"]


def test_a_complete_set_logs_nothing(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    logged: list[tuple[str, dict[str, Any]]],
) -> None:
    del qtbot
    for name in EXPECTED_FONT_FILES:
        (tmp_path / name).write_bytes(b"font")
    registered: list[str] = []

    class FakeFontDatabase:
        @staticmethod
        def addApplicationFont(path: str) -> int:
            registered.append(Path(path).name)
            return len(registered)

        @staticmethod
        def applicationFontFamilies(font_id: int) -> list[str]:
            return ["IBM Plex Sans"] if font_id % 2 else ["Barlow"]

    monkeypatch.setattr(fonts, "QFontDatabase", FakeFontDatabase)

    registration = register_bundled_fonts(tmp_path)

    assert sorted(registered) == sorted(EXPECTED_FONT_FILES)
    assert registration.complete
    assert set(registration.families) == {"Barlow", "IBM Plex Sans"}
    assert logged == []


# The shipped files (assets/fonts/README.md): the fonts byte for byte as their projects publish
# them; the licence texts word for word, with LF line endings and no trailing spaces.
_SHIPPED: dict[str, str] = {
    "Barlow-SemiBold.ttf": "86577cb32f8abe3673db53ca0f4221e6856751a4f6730c867e00f720f8bb1fc5",
    "IBMPlexSans[wdth,wght].ttf": (
        "3b031aa4216174205bd8471f88a49b91f093169e9e87bd5262242bc5967fe2e3"
    ),
    "IBMPlexMono-Regular.ttf": "6a3412f058c7d8dfd9170c41e85ade48e5156ecb89356110ca57a0a27734af46",
    "IBMPlexMono-SemiBold.ttf": (
        "d3c38e55c78f5b0f28009fddba4834ec503278936a5986032424c9bd2d23aa46"
    ),
    "Barlow-OFL.txt": "10b0e6bb43166a50fbe7cde2895bd7f703738a5da843acb5c97c95dc9ea26817",
    "IBMPlexSans-OFL.txt": "d741e57d5f865e294df801f96b7b5161a88b211df65887e4358d271c9fc5fb4f",
    "IBMPlexMono-OFL.txt": "d741e57d5f865e294df801f96b7b5161a88b211df65887e4358d271c9fc5fb4f",
}


def test_the_release_ships_the_complete_unmodified_set() -> None:
    names = {path.name for path in FONT_DIRECTORY.iterdir()} - {"README.md"}
    assert names == set(_SHIPPED)
    assert set(EXPECTED_FONT_FILES) <= names
    for name, digest in _SHIPPED.items():
        data = (FONT_DIRECTORY / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest, name
        if name.endswith(".ttf"):
            assert data[:4] == b"\x00\x01\x00\x00", name  # TrueType
        else:
            assert b"SIL OPEN FONT LICENSE Version 1.1" in data, name
    plex = (FONT_DIRECTORY / "IBMPlexSans-OFL.txt").read_text(encoding="utf-8")
    assert 'Reserved Font Name "Plex"' in plex
    barlow = (FONT_DIRECTORY / "Barlow-OFL.txt").read_text(encoding="utf-8")
    assert "Copyright 2017 The Barlow Project Authors" in barlow


def test_the_shipped_folder_registers_every_family_without_a_fallback(
    qtbot: Any, logged: list[tuple[str, dict[str, Any]]]
) -> None:
    del qtbot
    registration = register_bundled_fonts()

    assert registration.complete
    assert set(registration.loaded) == set(EXPECTED_FONT_FILES)
    assert registration.failed == registration.missing == ()
    families = {"Barlow", "IBM Plex Sans", "IBM Plex Mono"}
    assert families <= set(registration.families)
    # The Windows font database also names each weight's legacy family ("IBM Plex Sans
    # SemiBold", "Barlow SemiBold"); every name belongs to one of the three.
    assert all(
        any(name == family or name.startswith(f"{family} ") for family in families)
        for name in registration.families
    ), registration.families
    assert logged == []


@pytest.mark.parametrize(
    ("family", "weight", "style"),
    [
        ("IBM Plex Sans", 400, "Regular"),
        # The variable font's weight axis: its named SemiBold instance, not a synthesized bold.
        ("IBM Plex Sans", 600, "SemiBold"),
        ("IBM Plex Mono", 400, "Regular"),
        ("IBM Plex Mono", 600, "SemiBold"),
        ("Barlow", 600, "SemiBold"),
    ],
)
def test_a_styled_label_resolves_to_the_bundled_face_and_weight(
    qtbot: Any, family: str, weight: int, style: str
) -> None:
    del qtbot
    register_bundled_fonts()
    label = QLabel("Sample")
    label.setStyleSheet(f'font-family: "{family}"; font-weight: {weight}; font-size: 10pt;')
    label.ensurePolished()

    info = QFontInfo(label.font())

    assert info.family() == family
    assert int(info.weight()) == weight == int(QFont.Weight(weight))
    if family == "IBM Plex Sans" and weight == 600 and sys.platform != "win32":
        # Windows (DirectWrite) picks the variable font's named SemiBold instance. Qt's FreeType
        # font database on Linux resolves the 600 request to the font's Regular face instead, and
        # Qt synthesizes bold only from 700, so semi-bold text there renders regular (listed in
        # project-status's known limitations).
        assert info.styleName() in {"SemiBold", "Regular"}
        return
    assert info.styleName() == style


def test_without_a_gui_application_nothing_is_registered_and_it_falls_back(
    monkeypatch: pytest.MonkeyPatch, logged: list[tuple[str, dict[str, Any]]]
) -> None:
    """Qt aborts the process when a font is registered before a QGuiApplication exists, so the
    loader registers nothing then (the style sheets' Windows fallbacks take over)."""

    class NoApplication:
        @staticmethod
        def instance() -> None:
            return None

    class RefusingFontDatabase:
        @staticmethod
        def addApplicationFont(path: str) -> int:
            raise AssertionError(f"registered without an application: {path}")

    monkeypatch.setattr(fonts, "QGuiApplication", NoApplication)
    monkeypatch.setattr(fonts, "QFontDatabase", RefusingFontDatabase)

    registration = register_bundled_fonts()

    assert registration.loaded == registration.families == ()
    assert registration.missing == EXPECTED_FONT_FILES and not registration.complete
    assert [event for event, _fields in logged] == ["bundled_fonts_fallback"]
