"""Safety links open the real editors, including folded ones, and show their saved values."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from tests.ui.test_v08xs_settings_workspace import _open_settings

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.service_task import TaskRunner


@pytest.mark.parametrize("language", ["de", "es", "fr"])
def test_reviewed_tag_explanation_uses_the_display_language(language: str) -> None:
    from html import unescape

    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_full_auto as auto
    from beatneat.ui.setting_details.render import details_html, details_markdown, details_plain

    reference = SETTINGS_BY_FIELD["full_auto_reviewed_metadata"]
    details = reference.details
    assert details is not None
    with using_catalog(load_catalog(language)):
        for message in (
            auto.REVIEW_DECIDES,
            auto.REVIEW_SUGGEST,
            auto.REVIEW_LOCKS,
            auto.REVIEW_UPDATES,
            auto.REVIEW_WHEN,
        ):
            assert message() in unescape(details_html(reference, details))
            assert message() in details_plain(reference, details)
            assert message.text in details_markdown(reference, details)


def test_content_preferences_link_to_the_saved_choices(
    tmp_path: Path, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "test.sqlite3")),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    _open_settings(window)
    workspace = window.settings_workspace
    workspace.open_setting("safety", "requiredSafetyPolicies")
    key = "artwork_scope"
    value = workspace.findChild(QLabel, f"safetyValue_{key}")
    assert value is not None and value.text() == "Ask each time"
    assert workspace.find_control(SETTINGS_BY_FIELD[key].control, build=False) is None
    more = workspace.findChild(QPushButton, "safetyContentAdvanced")
    assert more is not None and not more.isChecked()
    more.click()
    for field in (
        "field_policy_cover",
        "artwork_scope",
        "artwork_selection",
        "artwork_replacement",
        "reviewer_decisions_in_full_auto",
        "full_auto_reviewed_metadata",
        "full_auto_moderate_evidence",
        "plex_sync_mode",
        "reviewed_cover_replace_on",
        "cover_write_skip_identical",
        "cover_write_keep_larger_existing",
        "reviewer_decision_covers_in_full_auto",
        "reviewer_decision_stale_route",
        "research_confidence_threshold_percent",
    ):
        workspace.open_setting("safety", "requiredSafetyPolicies")
        button = workspace.findChild(QPushButton, f"safetyOpen_{field}")
        label = workspace.findChild(QLabel, f"safetyValue_{field}")
        assert button is not None and button.isVisible() and button.accessibleName(), field
        assert label is not None and label.text(), field
        button.click()
        target = workspace.find_control(SETTINGS_BY_FIELD[field].control, build=False)
        assert target is not None and target.isVisible(), field
    assert not window.settings_form.has_unsaved_settings()
    assert window.settings_form.save_choice(key, "selected") is None
    workspace.open_setting("safety", "requiredSafetyPolicies")
    qtbot.waitUntil(lambda: value.text() == "Selected tracks")
    field = "full_auto_reviewed_metadata"
    assert window.settings_form.save_choice(field, "suggest") is None
    summary = workspace.findChild(QLabel, f"safetyValue_{field}")
    qtbot.waitUntil(lambda: "Suggest only" in summary.text())


def test_full_auto_explains_the_suggestion_even_after_completion(
    qtbot: Any, tmp_path: Path
) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    song = tmp_path / "shore.mp3"
    panel.begin((song,))
    event = {
        "path": str(song),
        "outcome": "manual_release_review",
        "recovery_classification": {
            "reason": "reviewed_metadata_suggestion",
            "suggestion": {"date": {"current": "1969", "proposed": "1969-02-05"}},
        },
    }
    for kind in ("track_deferred", "track_completed"):
        panel.apply_event(dict(event, event=kind))
        assert "suggested changes" in panel.queue_model.item(0, 3).text()
        assert panel._current_labels["date"].text() == "1969"
        assert panel._chosen_labels["date"].text() == "1969-02-05"


def test_manual_cover_choice_waits_for_an_explicit_pick(qtbot: Any, tmp_path: Path) -> None:
    from tests.ui.test_v08xs_settings_workspace import _saved, _window
    from tests.unit.automation.test_v0721_artwork_scope import _discovery

    from beatneat.ui.cover_only_dialog import CoverSourcePicker

    window = _window(qtbot, tmp_path / "test.sqlite3")
    _open_settings(window)
    window.settings_workspace.open_field("artwork_selection")
    assert window.settings_form.save_choice("artwork_selection", "manual") is None
    assert _saved(window).artwork_selection == "manual"
    controller = window.artwork_lookup_controller
    assert not window.review_page.follow_best_artwork_button.isChecked()
    discovery = _discovery("proposal")
    window._artwork_discovery = discovery
    controller._render_artwork_candidate_gallery(discovery.candidates)
    assert window.review_selection.artwork_candidate is None
    assert window.review_page.artwork_thumbnail_list.currentRow() == -1
    controller.on_follow_best_artwork_toggled(True)
    assert window.review_selection.artwork_candidate is None
    picker = CoverSourcePicker(("discovered",), select_recommended=False)
    qtbot.addWidget(picker)
    picker.set_discovery(discovery, None, "")
    assert picker.selected_candidate() is None
    picker.discovered_list.setCurrentRow(0)
    assert picker.selected_candidate() == discovery.candidates[0]
