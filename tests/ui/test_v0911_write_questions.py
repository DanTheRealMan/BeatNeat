"""The click on Apply can confirm only a fresh, exact, in-place approval."""

from dataclasses import replace

import pytest
from tests.ui.test_main_window import _bind_execution_snapshot
from tests.ui.test_v0865_review_saved_covers import _library

from beatneat.application.settings_profile import (
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.config import UserSettings
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import messages_write_safety as words
from beatneat.ui import review_apply_controller
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.help_cards import setting_answer, value_words
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_safety_settings import FileWritePolicySettingsGroup


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_questions_help_and_choice_explanations_follow_the_editor(qapp, language):
    reference = SETTINGS_BY_FIELD["write_confirmation_policy"]
    with using_catalog(load_catalog(language)):
        editor = FileWritePolicySettingsGroup(UserSettings()).controls[reference.field]
        assert reference.topic == words.QUESTIONS() != words.QUESTIONS.text
        assert setting_answer(reference) == words.QUESTIONS_SCOPE()
        assert reference.details.options[2].effect == words.SIGNIFICANT_INFO()
        for key, label in words.QUESTION_CHOICES.items():
            assert value_words(reference, key) == editor.itemText(editor.findData(key)) == label()
    assert reference.topic == words.QUESTIONS.text


def test_questions_keep_the_old_switches_and_travel_in_v118(qapp):
    local = UserSettings(apply_changes_immediately=True, confirm_full_auto_processing=False)
    assert local.write_confirmation_policy == "current"
    editors = FileWritePolicySettingsGroup(local)
    choice = editors.controls["write_confirmation_policy"]
    assert choice.accessibleName()
    assert [choice.itemData(i) for i in range(choice.count())] == [
        "current",
        "always",
        "significant",
        "approved",
    ]
    choice.setCurrentIndex(choice.findData("always"))
    new = UserSettings.model_validate({**local.model_dump(), **editors.values()})
    assert new.apply_changes_immediately
    assert new.write_confirmation_policy == "always"
    profiles = SettingsProfileService()
    doc = profiles.portable_document(new)
    assert profiles.preview_document(doc, local).settings == new
    doc["schema"] = "mp3-cleaner-settings-profile-v117"
    for key in V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS:
        del doc["settings"][key]
    assert profiles.preview_document(doc, local).settings == local


@pytest.mark.parametrize("bulk", [False, True])
def test_only_unchanged_approved_tags_can_skip_the_question(qtbot, tmp_path, monkeypatch, bulk):
    factory, paths = _library(tmp_path, ("one", "two") if bulk else ("one",), same_tags=False)
    with factory() as session:
        candidate = IdentificationReviewRepository(session).list_current_candidates(
            paths[0], limit=1
        )[0]
    settings = UserSettings(
        review_start_state="all",
        backup_directory=str(tmp_path / "copies"),
        path_update_mode="keep_current",
        apply_changes_immediately=True,
        write_confirmation_policy="approved",
    )
    window = MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    window.review_page.review_table.selectAll()
    window.approve_selected_candidate()
    window.review_page.review_table.selectAll()
    window.review_selection_controller.update_review_operator_guidance()
    assert "without asking again" in window.review_page.review_operator_guidance.text()
    controller = window.review_apply_controller
    previews = []
    monkeypatch.setattr(
        controller, "_start_file_preflight", lambda make, **_: previews.append(make())
    )
    monkeypatch.setattr(review_apply_controller, "confirm_write", lambda *_a, **_k: False)
    controller.apply_review_selection()
    preview = previews.pop()
    confirm = controller._confirm_bulk_apply if bulk else controller._confirm_file_apply

    def accepted(plan, policy="approved", keep=True):
        window._user_settings = settings.model_copy(update={"write_confirmation_policy": policy})
        return confirm(plan, retain_backup=keep)

    assert not accepted(preview, "always")
    assert accepted(preview)
    assert accepted(preview, "significant") is (not bulk)
    assert not accepted(preview, keep=False)
    assert not accepted(replace(preview, reduced_group=True))
    assert not accepted(replace(preview, not_approved=((tmp_path / "left.mp3", "changed"),)))
    assert not accepted(
        replace(
            preview, recovery_capacity=replace(preview.recovery_capacity, low_disk_warning=True)
        )
    )
    if not bulk:
        assert not accepted(replace(preview, moves_after=tmp_path / "elsewhere.mp3"))
    manifest = preview.plan.members[0].manifest if bulk else preview.manifest
    preview.recovery_reservation.release_held()
    _bind_execution_snapshot(factory, paths[0], candidate.id, manifest.decision_id, tmp_path)
    controller.apply_review_selection()
    renewed = previews.pop()
    renewed.recovery_reservation.release_held()
    assert not accepted(renewed)


@pytest.mark.parametrize("bulk", [False, True])
def test_space_and_taken_name_share_one_final_question(qtbot, tmp_path, monkeypatch, bulk):
    factory, paths = _library(tmp_path, ("one", "two") if bulk else ("one",), same_tags=False)
    window = MainWindow(
        factory,
        user_settings=UserSettings(
            review_start_state="all",
            backup_directory=str(tmp_path / "copies"),
            path_update_mode="keep_current",
            apply_changes_immediately=True,
        ),
    )
    qtbot.addWidget(window)
    window.review_page.review_table.selectAll()
    window.approve_selected_candidate()
    window.review_page.review_table.selectAll()
    controller = window.review_apply_controller
    before = [path.read_bytes() for path in paths]
    previews = []
    monkeypatch.setattr(
        controller, "_start_file_preflight", lambda make, **_: previews.append(make())
    )
    controller.apply_review_selection()
    preview = previews.pop()
    warning = replace(preview.recovery_capacity, low_disk_warning=True, message="Space is low")
    questions = []
    monkeypatch.setattr(
        window.backup_controls,
        "confirm_low_disk_warning",
        lambda _: questions.append("separate warning") or True,
    )
    monkeypatch.setattr(
        review_apply_controller,
        "confirm_write",
        lambda _, spec, **kw: questions.append(spec) or False,
    )
    monkeypatch.setattr(
        controller, "_finish_file_preflight_thread", lambda: "bulk_apply" if bulk else "apply"
    )
    try:
        controller._present_preflight_result(
            replace(preview, recovery_capacity=warning, numbered_choice="ask")
        )
        assert len(questions) == 1
        assert questions[0].problems.count("Space is low") == 1
        assert questions[0].problems.count(words.NAMES_QUESTION()) == 1
        assert [path.read_bytes() for path in paths] == before
    finally:
        preview.recovery_reservation.release_held()


def test_cover_space_warning_is_part_of_the_cover_question(qtbot, tmp_path, monkeypatch):
    from tests.ui.test_v0864_preview_reservations_ui import _choose_cover, _window

    from beatneat.ui import artwork_apply_controller

    window, song, _ = _window(qtbot, tmp_path, embed_artwork=True, confirm_artwork_replacement=True)
    before = song.read_bytes()
    _choose_cover(window)
    controller = window.artwork_apply_controller
    previews = []
    monkeypatch.setattr(
        controller, "_start_artwork_preflight", lambda make: previews.append(make())
    )
    controller.begin_artwork_embed()
    preview = previews.pop()
    warning = replace(preview.recovery_capacity, low_disk_warning=True, message="Space is low")
    questions = []
    monkeypatch.setattr(
        window.backup_controls,
        "confirm_low_disk_warning",
        lambda _: questions.append("extra") or True,
    )
    monkeypatch.setattr(
        artwork_apply_controller, "confirm_write", lambda _, spec: questions.append(spec) or False
    )
    controller._on_artwork_preflight_finished(
        replace(preview, recovery_capacity=warning, primary_recovery_capacity=warning)
    )
    assert len(questions) == 1
    assert questions[0].problems == ("Space is low",)
    assert song.read_bytes() == before


def test_all_other_optional_questions_follow_the_same_choice():
    from beatneat.ui.write_questions import ask_about_cover, ask_about_resume, immediate_apply

    local = UserSettings(apply_changes_immediately=True, confirm_full_auto_processing=False)
    assert immediate_apply(local)
    assert not ask_about_resume(local)
    assert not ask_about_cover(local)
    for mode in ("always", "significant", "approved"):
        changed = local.model_copy(update={"write_confirmation_policy": mode})
        assert not immediate_apply(changed)
        assert ask_about_resume(changed)
        assert ask_about_cover(changed)
