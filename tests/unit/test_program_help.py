"""The release inventory follows the app's own English, without starting the app."""

from __future__ import annotations

import ast
import re

import pytest
from scripts.guide_site import program_help

from beatneat.ui import review_messages as words
from beatneat.ui import tour_steps
from beatneat.ui.documentation_your_data import YOUR_DATA_SECTION


@pytest.fixture(scope="module")
def pages() -> dict[str, dict[str, str]]:
    return program_help.program_pages()


def test_only_important_app_help_is_included(pages: dict[str, dict[str, str]]) -> None:
    assert set(pages) == {"app/first-run", "app/tour", "app/your-data"}
    keys = set()
    for page in pages.values():
        for key, text in page.items():
            assert re.fullmatch(r"app\.[a-z0-9.-]+", key)
            assert key not in keys
            keys.add(key)
            assert text.startswith("# ") and "\n#" not in text
            assert "<!--" not in text


def test_setup_covers_every_referenced_message_and_plural(
    pages: dict[str, dict[str, str]],
) -> None:
    setup = pages["app/first-run"]
    assert len(setup) == 6
    assert words.SCAN_PROMISE.text in setup["app.first-run.welcome"]
    assert words.SETUP_TAGS_EXCLUDED.text in setup["app.first-run.assistant"]
    assert words.SETUP_PLEX_NOTE.text in setup["app.first-run.plex"]
    assert words.SETUP_FOLDERS_NEW.text in setup["app.first-run.summary"]
    for problem in (
        words.SETUP_SERVER_WAIT,
        words.SETUP_WINDOW_WRITING,
        words.SETUP_HELPER_WRITING,
        words.SETUP_PROCESS_WRITING,
    ):
        assert problem.text in setup["app.first-run.summary"]
        assert "Take over writing" not in problem.text
    text = "\n".join(setup.values())
    assert "Setup guide not available in Safe Mode" in text
    assert "Setup guide needs write access" in text
    for module in ("first_run", "first_run_assistant"):
        source = (program_help.UI / f"{module}.py").read_text("utf8")
        for name in set(re.findall(r"\bwords\.([A-Z0-9_]+)", source)):
            message = getattr(words, name)
            assert message.text in text, name
            if message.plural:
                assert message.plural in text, name


def test_tour_has_every_key_and_the_example(pages: dict[str, dict[str, str]]) -> None:
    tour = pages["app/tour"]
    assert len(tour) == len(tour_steps.TOUR_STEPS)
    for step in tour_steps.TOUR_STEPS:
        text = tour["app.tour." + step.key]
        assert text.startswith(f"# {step.title}\n")
        assert step.body in text
        if step.sample_message:
            assert tour_steps.SAMPLE_MESSAGE_DETAIL in text
            assert tour_steps.SAMPLE_MESSAGE_TITLE in text
    assert "Resume the tour?" in "\n".join(tour.values())
    assert "Skip tour" in "\n".join(tour.values())


def test_tour_includes_the_analytics_page_message(pages: dict[str, dict[str, str]]) -> None:
    from beatneat.ui.messages_pages import ANALYTICS_TOUR

    assert ANALYTICS_TOUR.text in pages["app/tour"]["app.tour.analytics"]


def test_your_data_keeps_warning_order_and_targets(pages: dict[str, dict[str, str]]) -> None:
    text = pages["app/your-data"]["app.your-data"]
    assert text.startswith(f"# {YOUR_DATA_SECTION.title}\n")
    assert text.index("your-data/where") < text.index("your-data/flow")
    assert text.index("your-data/flow") < text.index("your-data/never")
    assert "The database holds your file paths" in text
    assert "Full file backup (the default) keeps originals for Undo." in text
    assert "Undo restores a kept backup." in text
    assert "backupDirectoryEdit" in text and "databaseBackupButton" in text


@pytest.mark.parametrize(
    ("module", "old", "new", "error"),
    [
        ("tour_steps", '"home",', '"navigation",', "navigation"),
        ("tour_steps", "TOUR_STEPS:", "RETIRED_STEPS:", "TOUR_STEPS"),
        ("first_run", "def _plex_page(", "def _different_name(", "plex"),
        ("tour", 'QLabel("Resume the tour?")', "QLabel(unhandled())", "unhandled"),
    ],
)
def test_missing_or_ambiguous_sources_never_shrink_the_release_gate(
    monkeypatch: pytest.MonkeyPatch,
    module: str,
    old: str,
    new: str,
    error: str,
) -> None:
    original = program_help._module

    def changed(name: str) -> ast.Module:
        if name == module:
            source = (program_help.UI / f"{name}.py").read_text("utf8")
            assert old in source
            return ast.parse(source.replace(old, new, 1))
        return original(name)

    monkeypatch.setattr(program_help, "_module", changed)
    with pytest.raises(ValueError, match=error):
        program_help.program_pages()


def test_tour_checks_plex_carry_in_the_preview(pages: dict[str, dict[str, str]]) -> None:
    text = pages["app/tour"]["app.tour.duplicates-remove"]
    assert "Check which Plex ratings, plays and playlists" in text
    assert "preview" in text


def test_tour_save_bar_describes_only_pending_settings(pages: dict[str, dict[str, str]]) -> None:
    text = pages["app/tour"]["app.tour.settings-save-bar"]
    assert "pending changes" in text
    assert "Nothing saves" not in text


def test_tour_names_the_separate_library_removal_button(pages: dict[str, dict[str, str]]) -> None:
    text = pages["app/tour"]["app.tour.library-selection"]
    assert words.LIBRARY_REMOVE_LIBRARY.text in text
    assert "separate" in text and "asks" in text


def test_tour_restart_names_the_more_menu(pages: dict[str, dict[str, str]]) -> None:
    assert "Help > More > Take the tour again" in "\n".join(pages["app/tour"].values())
