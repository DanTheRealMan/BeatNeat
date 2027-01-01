"""The language is only a way of displaying the existing decisions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QTableWidget
from tests.ui.test_uat_workflow import (
    _select_and_approve,
    _undo_and_wait_for_it,
)

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.help_panel import HelpPanel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_workspace import ReviewApplyBar
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationPanel, WriteConfirmationSpec


def test_header_translation_cannot_choose_a_sort_column(qtbot: Any) -> None:
    spec = WriteConfirmationSpec(
        "Apply", "Review", (ChangeRow("", "Title", "B", "A"), ChangeRow("", "Album", "A", "B")), ()
    )
    panel = WriteConfirmationPanel(spec)
    qtbot.addWidget(panel)
    table = panel.findChild(QTableWidget, "writeConfirmationTable")
    for column in range(table.columnCount()):
        table.horizontalHeaderItem(column).setText("After")
    panel.change_list._sort_by(1)
    assert [row.before for row in panel.change_list.shown] == ["A", "B"]


@pytest.mark.parametrize("tag", ["de", "fr", "es", "pseudo"])
def test_card_bar_and_approval_survive_translation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tag: str
) -> None:
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import review_messages as words

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-draft")
    factory = create_session_factory(create_database(seed.app_paths.database_path))
    original = seed.source_path.read_bytes()
    confirmations: list[str] = []

    def confirm(_parent: object, title: str, body: str, _options: object, default: object):
        assert default == QMessageBox.StandardButton.No
        confirmations.append(f"{title}\n{body}")
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    with using_catalog(load_catalog(tag)):
        window = MainWindow(factory, cache_dir=seed.app_paths.cache_dir)
        qtbot.addWidget(window)
        first = window.guidance.show_first_run()
        assert first.findChild(QLabel, "firstRunWelcomeTitle").text() == words.WELCOME()
        assert first.next_button.text() != "Get started"
        first.reject()
        panel = HelpPanel()
        qtbot.addWidget(panel)
        panel.show_topic("review")
        panel.ensure_built()
        assert panel.findChild(QLabel, "helpTopicAnswer").text() == words.HELP_ANSWER()
        assert panel.topic_id == "review"
        assert panel.findChild(QLabel, "helpKeyGroup").text() != "Move through the proposals"
        assert panel.findChild(QLabel, "keyHintAction").text() != "Next proposal"
        panel.shutdown()
        with monkeypatch.context() as safe:
            safe.setattr(window, "_safe_mode", True)
            window.review_apply_controller.apply_selected_file_changes()
            assert window.review_page.review_action_status.text() == words.SAFE_MODE()
            assert not confirmations
        _select_and_approve(window)
        page = window.review_page
        assert page.approve_button.text() == words.APPROVE()
        assert page.reject_button.text() == words.KEEP_IS()
        assert page.review_skip_button.text() == words.SKIP()
        assert window.findChild(QLabel, "proposalColumnHeadingKeep").text() == words.KEEP_VALUE()
        assert window.review_workspace.why_panel.heading.text() == words.WHY()
        assert seed.source_path.read_bytes() == original
        bar = ReviewApplyBar()
        qtbot.addWidget(bar)
        bar.set_pending(2, held_reason=words.SAFE_MODE())
        assert not bar.apply_button.isEnabled()
        assert bar.apply_button.text() == words.WRITE_FILES_BUTTON(n=2)
        bar.set_pending(1)
        bar.resize(1_000, bar.sizeHint().height())
        bar.show()
        assert bar.detail_label.wordWrap() or (
            bar.detail_label.width() >= bar.detail_label.sizeHint().width()
        )
        assert bar.apply_button.isEnabled()
        assert bar.show_button.text() == words.SHOW(n=1)
        window.review_page.apply_file_changes_button.click()
        qtbot.waitUntil(lambda: window._last_file_receipt is not None, timeout=60_000)
        assert ID3(seed.source_path).getall("TIT2")[0].text == ["Synthetic Verified Title"]
        assert words.APPLY_TITLE(n=1) in confirmations[0]
        assert str(seed.source_path) in confirmations[0]
        undo = window.findChild(QPushButton, "undoFileChangesButton")
        _undo_and_wait_for_it(qtbot, window, undo, factory)
        assert words.REVIEW_UNDO_TITLE() in confirmations[-1]
        assert seed.source_path.read_bytes() == original
        window.close()


@pytest.mark.parametrize(
    ("language", "cancel"),
    [("de", "Abbrechen"), ("fr", "Annuler"), ("es", "Cancelar")],
)
def test_trial_restores_stock_qt_translation(qapp: Any, language: str, cancel: str) -> None:
    from PySide6.QtWidgets import QDialogButtonBox
    from scripts.language_trial import preview_language

    def stock_cancel() -> str:
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        return box.button(QDialogButtonBox.StandardButton.Cancel).text()

    previous = stock_cancel()
    with preview_language(qapp, language):
        assert stock_cancel() == cancel
    assert stock_cancel() == previous


def test_stress_title_row_fits_beside_f1(qtbot: Any) -> None:
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.appearance import appearance_stylesheet
    from beatneat.ui.fonts import register_bundled_fonts
    from beatneat.ui.help_cards import default_settings
    from beatneat.ui.review_workspace import ReviewWorkspace

    with using_catalog(load_catalog("pseudo")):
        register_bundled_fonts()
        view = ReviewWorkspace()
        view.setStyleSheet(appearance_stylesheet("light", default_settings().font_size))
        qtbot.addWidget(view)
        view.setFixedWidth(560)
        view.resize(560, 900)
        view.filter_chips.set_counts({"decide": 1})
        view.show()
        # In a narrow window the button's words change as it opens; the row is laid out again.
        QApplication.processEvents()
        for control in (
            view.findChild(QLabel, "reviewTitle"),
            view.queue_toggle_button,
            view.identify_button,
            *view.filter_chips.buttons.values(),
        ):
            assert control.width() >= control.sizeHint().width()


def test_stress_expansion_keeps_shortcut_letters() -> None:
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import review_messages as words

    with using_catalog(load_catalog("pseudo")):
        assert "(E)" in words.EVIDENCE()
        assert "(E)" in words.NO_ONLINE()
        assert words.KEY_KEEP().split().count("K") == 2


def test_an_unchanged_filename_wraps(qtbot: Any) -> None:
    from PySide6.QtWidgets import QGridLayout, QWidget

    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.review_fields_controller import (
        NOW_COLUMN,
        PROPOSED_COLUMN,
        ReviewFieldsController,
    )

    pair = QWidget()
    qtbot.addWidget(pair)
    layout = QGridLayout(pair)
    current = QLabel("Synthetic Source.mp3")
    proposed = QLabel()
    layout.addWidget(current, 0, NOW_COLUMN)
    layout.addWidget(proposed, 0, PROPOSED_COLUMN)
    with using_catalog(load_catalog("fr")):
        ReviewFieldsController.set_comparison_pair_changed(proposed, changed=False)
        assert current.wordWrap()
    current.setWordWrap(False)
    ReviewFieldsController.set_comparison_pair_changed(proposed, changed=False)
    assert current.wordWrap()  # 0.9.10: in English too, or its end is cut at Text size Large


@pytest.mark.parametrize("tag", ["de", "fr", "es", "pseudo"])
def test_visible_proposal_words_leave_state_ids_alone(qtbot: Any, tag: str) -> None:
    from types import SimpleNamespace

    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import review_messages as words
    from beatneat.ui.appearance import appearance_stylesheet
    from beatneat.ui.fonts import register_bundled_fonts
    from beatneat.ui.help_cards import default_settings
    from beatneat.ui.review_confidence import review_confidence
    from beatneat.ui.review_fields_controller import proposal_summary_text
    from beatneat.ui.review_rail import STATE_SEGMENTS, ReviewDecidedProgress, ReviewStateSegment

    with using_catalog(load_catalog(tag)):
        register_bundled_fonts()
        states = ReviewStateSegment()
        qtbot.addWidget(states)
        states.setStyleSheet(appearance_stylesheet("light", default_settings().font_size))
        states.setFixedWidth(530)
        states.set_counts({"approved": 2})
        states.show()
        for key, source, _ in STATE_SEGMENTS:
            button = states.buttons[key]
            assert not button.text().startswith(source)
            assert button.width() >= button.sizeHint().width()
            button.click()
            assert states.current() == key
        progress = ReviewDecidedProgress()
        qtbot.addWidget(progress)
        progress.set_progress(1, 2, None)
        assert progress.decided_label.text() != "1 of 2 decided"
        assert progress.bar.value() == 1 and progress.bar.maximum() == 2
        assert proposal_summary_text(["title", "album", "date"]) != "Changes title, album and date."
        candidate = SimpleNamespace(
            title="Paper Moons",
            provider="acoustid+musicbrainz",
            confidence_score=0.92,
            evidence_confidence=None,
            evidence_confidence_json=None,
        )
        meter, _ = review_confidence(candidate, default_settings(), current_title="Paper Moons")
        assert meter.word not in ("Confident", "Needs review")
        assert meter.word == words.CONFIDENT()
        assert meter.percent == 92
    assert proposal_summary_text(["title", "album", "date"]) == "Changes title, album and date."
