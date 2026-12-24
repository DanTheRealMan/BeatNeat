"""Until the Help and language drafts are ready, only the developer trial can select one."""

import ast
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MESSAGES = ROOT / "src/beatneat/messages.py"


def test_ordinary_startup_uses_system_formats_but_english_messages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QLocale

    from beatneat.ui import review_messages as words

    monkeypatch.setenv("LANGUAGE", "de")
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    monkeypatch.setenv("BEATNEAT_LANGUAGE", "de")
    monkeypatch.setattr(QLocale, "system", lambda: QLocale("de_DE"))
    # Exercise initialization even if another test already imported the catalog module.
    messages = runpy.run_path(str(MESSAGES))
    assert messages["display_locale"]().name() == "de_DE"
    assert not messages["viewing_draft"]()
    catalog = messages["current_catalog"]()
    assert catalog.language == "en"
    assert catalog.render(words.WELCOME) == "Welcome to BeatNeat"


def test_desktop_command_has_no_language_switch() -> None:
    from beatneat.cli import build_parser

    parser = build_parser()
    assert parser.parse_args([]).command is None
    assert parser.parse_args(["--safe-mode"]).safe_mode
    assert "--language" not in parser.format_help()
    with pytest.raises(SystemExit) as error:
        parser.parse_args(["--language", "de"])
    assert error.value.code == 2


# Settings whose name says "language" but that never choose the interface's language: the
# languages whose MusicBrainz artist names are written in your own alphabet (0.9.8).
NOT_INTERFACE_LANGUAGES = frozenset({"artist_names_alphabet_languages"})


def test_settings_and_portable_profiles_cannot_select_a_draft() -> None:
    from beatneat.application.settings_profile import SettingsProfileError, SettingsProfileService
    from beatneat.config import AppSettings, UserSettings
    from beatneat.ui.settings_layout import PLACEMENTS, WORKSPACE_FIELDS

    settings = UserSettings()
    profiles = SettingsProfileService()
    document = profiles.portable_document(settings)
    portable = document["settings"]
    assert isinstance(portable, dict)
    for keys in (
        AppSettings.model_fields,
        UserSettings.model_fields,
        PLACEMENTS,
        WORKSPACE_FIELDS,
        portable,
    ):
        assert not [
            key
            for key in keys
            if ("language" in key or "locale" in key) and key not in NOT_INTERFACE_LANGUAGES
        ]

    portable["language"] = "de"
    with pytest.raises(SettingsProfileError, match="field set"):
        profiles.preview_document(document, settings)


def _draft_calls(path: Path) -> dict[int, str]:
    """Find draft catalog selection or stock Qt translation in package code."""
    source = path.read_text(encoding="utf-8-sig")
    selectors = {"load_catalog", "Catalog", "installTranslator", "preview_language"}
    if not any(name in source for name in selectors):
        return {}
    tree = ast.parse(source)
    aliases = {
        item.asname: item.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for item in node.names
        if item.asname and item.name in selectors
    }
    lines = {}
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        if isinstance(call.func, ast.Name):
            name = aliases.get(call.func.id, call.func.id)
        elif isinstance(call.func, ast.Attribute):
            name = call.func.attr
        else:
            continue
        if name in {"load_catalog", "Catalog"}:
            language = (
                call.args[0]
                if call.args
                else next((kw.value for kw in call.keywords if kw.arg == "language"), None)
            )
            if isinstance(language, ast.Constant) and language.value == "en":
                continue
        if name in selectors:
            lines[call.lineno] = name
    return lines


def test_packaged_code_never_selects_a_draft_or_installs_a_qt_translator() -> None:
    # The developer script is a positive control. The catalog module implements its loader.
    trial = _draft_calls(ROOT / "scripts/language_trial.py")
    assert {"load_catalog", "installTranslator"} <= set(trial.values())
    for path in (ROOT / "src").rglob("*.py"):
        if path != MESSAGES:
            calls = _draft_calls(path)
            assert not calls, (path, calls)
