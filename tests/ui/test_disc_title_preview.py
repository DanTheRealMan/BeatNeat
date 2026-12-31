"""Review, server and album Apply show the same disc title or skip without writing."""

import json
from types import SimpleNamespace

import pytest
from tests.ui.test_review_backup_promise import _strategy
from tests.ui.test_v0865_review_saved_covers import _select, _window
from tests.unit.application.test_disc_titles import (
    DISC,
    RELEASE,
    cache_release,
    release,
)
from tests.unit.application.test_disc_titles import approved as approved

from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_apply_controller
from beatneat.ui import review_messages as words
from beatneat.ui.accuracy_evidence_settings import AccuracyEvidenceSettingsGroup
from beatneat.ui.full_auto_controller import FullAutoController
from beatneat.ui.server_review_apply import _review_confirmation
from beatneat.ui.settings_captions import field_caption


def _server_spec(service, seeded):
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    manifests = tuple(
        deserialize_mutation_manifest(
            json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        )
        for item in preview["confirmation_manifests"]
    )
    return _review_confirmation(preview, manifests, {}, keeping_current_cover=False)


@pytest.mark.parametrize("retain", [True, False])
def test_confirmation_matches_the_server(approved, qtbot, monkeypatch, retain):
    service, seeded = approved
    service.update_settings(
        {
            "fill_missing_disc_titles": True,
            "backup_strategy": "full_file" if retain else "database_history",
        }
    )
    window = _window(qtbot, service.session_factory, seeded.root)
    window._user_settings = window._user_settings.model_copy(
        update={"fill_missing_disc_titles": True}
    )
    _strategy(window, retain)
    original = seeded.source_path.read_bytes()
    questions = []

    def confirm(_parent, spec, **options):
        questions.append(spec)
        return False

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    _select(window, (0,))
    if retain:
        cache_release(service, release())
    window.review_apply_controller.apply_review_selection()
    qtbot.waitUntil(lambda: bool(questions), timeout=15000)
    qtbot.waitUntil(lambda: not window.review_apply_controller.busy(), timeout=15000)
    assert len(questions) == 1 and seeded.source_path.read_bytes() == original
    for spec in (questions[0], _server_spec(service, seeded)):
        rows = [row for row in spec.rows if row.field == "Disc 2 title"]
        if retain:
            assert len(rows) == 1 and rows[0].before is None and rows[0].after == DISC
            assert RELEASE in rows[0].tooltip
            assert "MusicBrainz" in spec.summary and "Undo is possible" in spec.summary
        else:
            assert not rows
            assert "The title of disc 2 isn't known, so it stays empty." in spec.summary
            # 0.9.10: Undo works with either backup setting.
            assert spec.reversibility == words.APPLY_HISTORY_UNDO.text
            assert not any("cannot be undone" in line for line in (spec.summary, *spec.problems))


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_disc_title_drafts_keep_the_setting_key_and_values(approved, qtbot, language):
    service, seeded = approved
    service.update_settings({"fill_missing_disc_titles": True})
    cache_release(service, release())
    key = "fill_missing_disc_titles"
    with using_catalog(load_catalog(language)):
        control = AccuracyEvidenceSettingsGroup(service._settings(), fields=(key,)).controls[key]
        qtbot.addWidget(control)
        assert control.isChecked() and control.text() != "Fill missing disc titles"
        assert field_caption(key, "Disc titles") != "Disc titles"
        name = words.SETTINGS_DISC_TITLES_ACCESS
        assert control.accessibleName() == name() != name.text
        spec = _server_spec(service, seeded)
        (row,) = [r for r in spec.rows if r.after == DISC]
        assert row.field != "Disc 2 title" and "2" in row.field
        assert RELEASE in row.tooltip and "MusicBrainz" in spec.summary


@pytest.mark.parametrize("retained", [True, False])
def test_full_auto_confirmation_names_opt_in_and_undo(tmp_path, retained):
    settings = UserSettings(
        fill_missing_disc_titles=True,
        backup_strategy="full_file" if retained else "database_history",
    )
    controller = SimpleNamespace(_window=SimpleNamespace(_user_settings=settings))
    spec = FullAutoController._confirmation(controller, (tmp_path / "synthetic.mp3",))
    assert "disc titles" in spec.summary
    assert "cannot be undone" not in spec.summary
    assert not any("cannot be undone" in line for line in spec.problems)
    assert "Undo" in spec.reversibility
    if retained:
        assert "restore" in spec.summary


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("filled", [False, True])
def test_immediate_apply_only_asks_for_an_unseen_addition(
    approved, qtbot, monkeypatch, bulk, filled
):
    service, seeded = approved
    source = seeded.source_path
    original = source.read_bytes()
    if bulk:
        second = source.with_name("Manual.mp3")
        second.write_bytes(original)
        service.scan(selected_files=[second])
        service.approve_values(
            second,
            title="Second",
            artist="Other artist",
            album="Other album",
            evidence_note="Synthetic.",
        )
    if filled:
        cache_release(service, release())
    window = _window(qtbot, service.session_factory, seeded.root)
    window._user_settings = window._user_settings.model_copy(
        update={"fill_missing_disc_titles": True, "apply_changes_immediately": True}
    )
    controller = window.review_apply_controller
    questions = []
    decisions = []

    def decline(_parent, spec, **options):
        questions.append(spec)
        return False

    method = "_confirm_bulk_apply" if bulk else "_confirm_file_apply"
    confirm = getattr(controller, method)

    def check_only(*args, **kw):
        decisions.append(confirm(*args, **kw))
        return False  # Exercise preflight and the confirmation decision without executing.

    monkeypatch.setattr(review_apply_controller, "confirm_write", decline)
    monkeypatch.setattr(controller, method, check_only)
    _select(window, (0, 1) if bulk else (0,))
    controller.apply_review_selection()
    qtbot.waitUntil(lambda: bool(decisions), timeout=15000)
    qtbot.waitUntil(lambda: not controller.busy(), timeout=15000)
    assert decisions == [not filled]
    assert len(questions) == int(filled)
    assert source.read_bytes() == original
