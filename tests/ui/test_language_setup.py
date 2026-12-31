"""Draft setup labels must keep the original choices, data and privacy boundaries."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QScrollArea

from beatneat.application.assistant_trial import AssistantChoice, Trial
from beatneat.config import UserSettings
from beatneat.domain.assistant import provider_label
from beatneat.installation_guard import INSTALLATION_CHANGED_MESSAGE
from beatneat.messages import load_catalog, using_catalog
from beatneat.providers.local_ai import LocalModel, LocalProgram
from beatneat.ui import review_messages as words
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.first_run import (
    FirstRunCallbacks,
    FirstRunDialog,
    FirstRunEnvironment,
    FirstRunResult,
)
from beatneat.ui.first_run_assistant import AssistantFound, AssistantStepCallbacks
from beatneat.ui.fonts import register_bundled_fonts

FOLDER = Path("Music") / "Mélodies {tag}"
MODEL = LocalModel("model-id", "Música {name}", 5_200_000_000)


def _guide(
    qtbot: Any,
    *,
    theme: str = "light",
    already: str = "",
    connection_problem: str = "Connecting an AcoustID account is off in Safe Mode.",
) -> FirstRunDialog:
    register_bundled_fonts()
    settings = UserSettings()
    environment = FirstRunEnvironment(
        roots=(Path("Jazz"),),
        default_recursive=True,
        default_location="",
        fingerprint_executable="fpcalc",
        fpcalc_available=False,
        fpcalc_detail="",
        online_lookup_enabled=False,
        acoustid_enabled=False,
        musicbrainz_enabled=False,
        acoustid_key_stored=False,
        plex_enabled=False,
        plex_server_url="",
        plex_token_stored=False,
        assistant_now=already,
        fresh=True,
    )
    found = AssistantFound(
        (LocalProgram("ollama", "ready", (MODEL,)),), stored_keys=frozenset({"gemini"})
    )
    guide = FirstRunDialog(
        environment,
        FirstRunCallbacks(
            apply=lambda _plan: FirstRunResult(settings),
            check_fpcalc=lambda path: (True, path),
            choose_folder=lambda *_: FOLDER,
            choose_fpcalc=lambda *_: "fpcalc {item}.exe",
            open_url=lambda _: pytest.fail("unexpected link"),
            assistant=AssistantStepCallbacks(lambda: found, lambda *_: Trial("works")),
            connect_account=lambda _: connection_problem,
        ),
    )
    qtbot.addWidget(guide)
    guide.setStyleSheet(appearance_stylesheet(theme, settings.font_size))
    guide.show()
    return guide


@pytest.mark.parametrize("tag", ["en", "de", "fr", "es"])
def test_first_start_explains_which_backup_keeps_the_original(qtbot: Any, tag: str) -> None:
    with using_catalog(load_catalog(tag)):
        guide = _guide(qtbot)
        body = guide.findChildren(QLabel, "firstRunBody")
        assert any("Full file backup" in label.text() and label.isVisible() for label in body)


@pytest.mark.parametrize(
    ("tag", "add", "finish"),
    [
        ("de", "Ordner hinzufügen", "Fertig"),
        ("fr", "Ajouter un dossier", "Terminer"),
        ("es", "Añadir carpeta", "Finalizar"),
    ],
)
def test_setup_translates_actions_and_summary_without_changing_the_plan(
    qtbot: Any, tag: str, add: str, finish: str
) -> None:
    with using_catalog(load_catalog(tag)):
        guide = _guide(qtbot)
        guide.go_next()
        assert guide.add_folder_button.text() == add
        assert "already added" not in guide.folder_list.item(0).text()
        guide.add_folder_button.click()
        guide.go_next()
        guide.choose_fpcalc_button.click()
        # The status is a word. Where the program is stands in the tooltip.
        assert guide.fpcalc_status.text() not in ("", "Ready")
        assert "fpcalc {item}.exe" in guide.fpcalc_status.toolTip()
        guide.application_key_saved()
        guide.online_checkbox.setChecked(True)
        guide.connect_button.click()
        assert "AcoustID" in guide.connection_status.text()
        assert "Connecting" not in guide.connection_status.text()
        guide.summary_button.click()
        assert guide.finish_button.text() == finish
        assert guide.back_button.text() != "Back"
        assert str(FOLDER) in guide.summary_text.text()
        assert "Music folders:" not in guide.summary_text.text()
        assert guide.plan().folders == (FOLDER,)
        assert guide.plan().assistant is None and guide.plan().scan_now
        guide.scan_checkbox.setChecked(False)
        assert not guide.plan().scan_now
        guide.go_back()
        assert guide.page_index == 2
        guide.go_next()
        guide.plex_checkbox.setChecked(True)
        guide.plex_url_edit.setText("invalid")
        guide.go_next()
        assert guide.page_index == 3 and "https://" in guide.plex_status.text()
        assert "Enter the Plex" not in guide.plex_status.text()


@pytest.mark.parametrize("tag", ["de", "fr", "es"])
def test_assistant_translates_privacy_and_results_by_service_id(qtbot: Any, tag: str) -> None:
    with using_catalog(load_catalog(tag)):
        guide = _guide(qtbot)
        for _ in range(4):
            guide.go_next()
        step = guide.assistant_step
        qtbot.waitUntil(lambda: not step._look_runner.busy)
        step.local_option.radio.click()
        assert "Música {name} · 5,2" in step.model_box.currentText()
        step.test_button.click()
        qtbot.waitUntil(lambda: not step.busy)
        assert step.choice() == AssistantChoice("ollama", MODEL.name)
        assert "Ollama" in step.result_label.text() and "answered" not in step.result_label.text()
        step.cloud_option.radio.click()
        assert step.choice() is None and not step.can_test
        assert "Paste" not in step.test_note.text()
        step.service_box.setCurrentIndex(step.service_box.findData("gemini"))
        assert "Google" in step.key_note.text() and "free keys" not in step.key_note.text()
        assert "file names" not in step.sent_rows["Never"].text()
        concealed = step.sent_rows["Never"].text()
        step.set_privacy("tags_and_full_paths")
        assert step.sent_rows["Never"].text() != concealed
        assert "The music" not in step.sent_rows["Never"].text()
        step.test_button.click()
        qtbot.waitUntil(lambda: not step.busy)
        guide.go_next()
        assert guide.plan().assistant == AssistantChoice("gemini")
        assert "Gemini (Google)" in guide.summary_text.text()
        assert "tested" not in guide.summary_text.text()


@pytest.mark.parametrize("theme", ["light", "midnight"])
@pytest.mark.parametrize("tag", ["de", "fr", "es"])
def test_setup_controls_fit_at_the_smallest_width_and_wide(
    qtbot: Any, tag: str, theme: str
) -> None:
    with using_catalog(load_catalog(tag)):
        guide = _guide(qtbot, theme=theme)
        for page in range(6):
            if page:
                guide.go_next()
            if page == 4:
                qtbot.waitUntil(lambda: not guide.assistant_step._look_runner.busy)
                guide.assistant_step.cloud_option.radio.click()
            for width in (1500, 1):
                guide.resize(width, 600)
                for _ in range(3):
                    QApplication.processEvents()
                assert guide.width() <= (1500 if width == 1500 else 820)
                for label in guide.findChildren(QLabel):
                    if not label.isVisible() or not label.text():
                        continue
                    if label.wordWrap():
                        assert label.heightForWidth(label.width()) <= label.height() + 2, (
                            label.text()
                        )
                    else:
                        assert label.width() >= label.sizeHint().width(), label.text()
                for button in guide.findChildren(QAbstractButton):
                    if button.isVisible() and button.text():
                        assert button.width() >= button.sizeHint().width(), button.text()
                for scroll in guide.findChildren(QScrollArea):
                    if scroll.isVisible():
                        assert scroll.horizontalScrollBar().maximum() == 0
        assert guide.scan_checkbox.text() != "Scan the music folders now"


@pytest.mark.parametrize("tag", ["de", "fr", "es"])
def test_existing_local_assistant_keeps_its_identity_and_choice(qtbot: Any, tag: str) -> None:
    with using_catalog(load_catalog(tag)):
        guide = _guide(qtbot, already=provider_label("ollama"))
        step = guide.assistant_step
        for text in (step.already_label.text(), step.summary_line()):
            assert "Ollama" in text and "a model on this computer" not in text
        assert guide.plan().assistant is None


@pytest.mark.parametrize(
    "problem",
    [
        INSTALLATION_CHANGED_MESSAGE,
        words.SETUP_SERVER_WRITING.text,
        words.SETUP_SERVER_WAIT.text,
        words.SETUP_HELPER_WRITING.text,
        words.SETUP_WINDOW_WRITING.text,
        words.SETUP_PROCESS_WRITING.text,
    ],
)
def test_account_refusals_survive_translation(qtbot: Any, problem: str) -> None:
    with using_catalog(load_catalog("fr")):
        guide = _guide(qtbot, connection_problem=problem)
        guide.go_next()
        guide.go_next()
        guide.application_key_saved()
        guide.online_checkbox.setChecked(True)
        guide.connect_button.click()
        assert guide.connection_status.text() not in ("", problem)
        assert guide.connection_status.property("statusTone") == "danger"
        assert guide.connect_button.isVisible()
