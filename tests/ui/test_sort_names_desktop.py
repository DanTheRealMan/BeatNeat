"""Artist sort labels stay local while the spelling from a recording stays exact."""

from dataclasses import replace
from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFormLayout, QWidget
from tests.unit.application.test_metadata_mutation import _managed_values, _write_source
from tests.unit.audio.test_sort_names import _approved

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import build_mutation_manifest
from beatneat.audio.media import inspect_media
from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.artist_naming_settings import ArtistNamingSettingsGroup
from beatneat.ui.full_auto_controller import FullAutoController
from beatneat.ui.review_items import apply_change_rows, managed_field_pairs
from beatneat.ui.review_messages import APPLY_HISTORY_UNDO


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_sort_names_switch_is_keyboard_operable_and_translated(qtbot, language):
    with using_catalog(load_catalog(language)):
        parent = QWidget()
        qtbot.addWidget(parent)
        form = QFormLayout(parent)
        editors = ArtistNamingSettingsGroup(UserSettings())
        editors.add_rows(form)
        box = editors.controls["fill_missing_sort_names"]
        assert isinstance(box, QCheckBox)
        assert not box.isChecked() and box.accessibleName()
        assert ("sort names" in box.text()) == (language == "en")
        caption = form.labelForField(box).text()
        assert caption and (("sort names" in caption) == (language == "en"))
        qtbot.keyClick(box, Qt.Key.Key_Space)
        assert editors.values()["fill_missing_sort_names"] is True


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_sort_rows_show_both_roles_and_do_not_translate_the_credited_spellings(tmp_path, language):
    root = tmp_path / "library"
    root.mkdir()
    source = root / "song.mp3"
    _write_source(source)
    mark = "Æther & {Name}, The"
    manifest = build_mutation_manifest(
        decision_id="approved",
        source=capture_source_identity(source),
        library_root=root,
        target_relative_path=PureWindowsPath(source.name),
        backup_root=tmp_path / "backup",
        managed_values=replace(_managed_values(), sort_names=_approved(mark, "Alders, The")),
    )
    with using_catalog(load_catalog(language)):
        current = inspect_media(source).metadata
        pairs = managed_field_pairs(current, manifest)
        rows = apply_change_rows("The Song", current, manifest)
        names = [
            name for name, before, after in pairs if not before and after in {mark, "Alders, The"}
        ]
        assert len(set(names)) == 2
        assert (names == ["Artist sort", "Album artist sort"]) == (language == "en")
        assert [row.after for row in rows if row.field in names] == [mark, "Alders, The"]


@pytest.mark.parametrize("retained", [True, False])
def test_full_auto_discloses_sort_names_and_backup_before_confirmation(tmp_path, retained):
    file = tmp_path / "The Alders.mp3"
    _write_source(file)
    settings = UserSettings(
        backup_directory=str(tmp_path / "backup"),
        backup_strategy="full_file" if retained else "database_history",
        fill_missing_sort_names=True,
    )
    controller = SimpleNamespace(_window=SimpleNamespace(_user_settings=settings))
    spec = FullAutoController._confirmation(controller, (file,))
    assert "sort names" in spec.summary
    assert ("Activity can restore" in spec.summary) == retained
    assert not any("cannot be undone" in line for line in (spec.summary, *spec.problems))
    assert "Undo" in spec.reversibility


@pytest.mark.parametrize("retained", [True, False])
def test_apply_promises_undo_for_sort_names_with_either_backup_setting(tmp_path, retained):
    from beatneat.ui.server_review_apply import _review_confirmation

    root = tmp_path / "songs"
    root.mkdir()
    song = root / "The Alders.mp3"
    _write_source(song)
    manifest = build_mutation_manifest(
        decision_id="approved",
        source=capture_source_identity(song),
        library_root=root,
        target_relative_path=PureWindowsPath(song.name),
        backup_root=tmp_path / "backup",
        managed_values=replace(_managed_values(), sort_names=_approved()),
    )
    spec = _review_confirmation(
        {"recovery_capacity": {"allowed": True}, "backup_retained": retained},
        [manifest],
        {},
        keeping_current_cover=False,
    )
    assert not any("cannot be undone" in line for line in (spec.summary, *spec.problems))
    assert (spec.reversibility == APPLY_HISTORY_UNDO.text) == (not retained)
    assert "Undo is possible" in spec.summary or "undo" in spec.reversibility


@pytest.mark.parametrize("language", ["en", "de", "es", "fr"])
def test_partial_skip_appears_in_both_review_and_album_confirmation(tmp_path, language):
    import json

    from beatneat.application.mutation_plan import serialize_mutation_manifest
    from beatneat.ui.review_album_dialog import _confirmation
    from beatneat.ui.review_items import sort_name_details, sort_name_summary

    root = tmp_path / "library"
    root.mkdir()
    song = root / "The Alders.mp3"
    _write_source(song)
    reason = "This artist is credited under another name."
    plan = replace(_approved(album=None), album_artist_reason=reason)
    manifest = build_mutation_manifest(
        decision_id="approved",
        source=capture_source_identity(song),
        library_root=root,
        target_relative_path=PureWindowsPath(song.name),
        backup_root=tmp_path / "backup",
        managed_values=replace(_managed_values(), sort_names=plan),
    )
    payload = {
        "plan": {"members": [{"manifest": json.loads(serialize_mutation_manifest(manifest))}]},
        "path_change_holds": [],
        "skipped_occupied_destinations": [],
        "recovery_capacity": {"planned_bytes": 1234, "low_disk_warning": False},
    }
    with using_catalog(load_catalog(language)):
        summary = sort_name_summary([manifest])
        details = sort_name_details([manifest])
        album = _confirmation(payload)
        assert details and details[0] in album.steps
        assert "The Alders.mp3" in details[0]
        assert (reason in summary) == (language == "en")
        assert (reason in details[0]) == (language == "en")
        assert ("Album artist sort" in details[0]) == (language == "en")
        assert any(row.after == "Feathers, The" for row in album.rows)


@pytest.mark.parametrize("kind", ["single", "bulk", "partial"])
def test_immediate_apply_asks_only_for_actual_sort_additions(qtbot, tmp_path, monkeypatch, kind):
    from contextlib import closing

    from tests.ui.test_uat_workflow import _select_and_approve
    from tests.ui.test_v0863_bulk_apply_hardening_ui import _approved as approved_copy
    from tests.ui.test_v0863_bulk_apply_hardening_ui import (
        _idle,
        _window,
    )
    from tests.ui.test_v0864_kodi_notes_ui import _confirmations
    from tests.unit.application.test_sort_name_plan import seed_sorts

    from beatneat.automation.service import AutomationService
    from beatneat.ui import review_apply_controller

    seeded = seed_sorts(tmp_path, monkeypatch, present=kind == "single", alias=kind == "partial")
    if kind == "bulk":
        with closing(AutomationService.open(seeded.app_paths)) as service:
            first = approved_copy(service, seeded, "One.mp3", "One Title", "Same album")
            second = approved_copy(service, seeded, "Two.mp3", "Two Title", "Same album")
    shown = _confirmations(monkeypatch, review_apply_controller, True)
    window = _window(
        qtbot,
        seeded,
        path_update_mode="standardized",
        naming_template="{artist} - {title}.mp3",
        apply_changes_immediately=True,
        fill_missing_sort_names=True,
    )
    if kind == "bulk":
        window.review_apply_controller.start_bulk_apply((first, second), scope="selected")
    else:
        _select_and_approve(window)
        window.review_apply_controller.apply_review_selection()
    _idle(qtbot, window)
    assert len(shown) == int(kind == "partial")
    if shown:
        assert "This artist is credited under another name." in shown[0].summary
    assert not (first if kind == "bulk" else seeded.source_path).exists()


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_unavailable_sort_credit_is_not_shown_as_a_different_artist(language):
    from beatneat.ui import review_messages as words
    from beatneat.ui.review_items import _sort_skip

    reason = "MusicBrainz couldn't be reached."
    plan = replace(_approved(album=None), album_artist_reason=reason)
    with using_catalog(load_catalog(language)):
        explanation = _sort_skip(plan)
        assert "MusicBrainz" in explanation
        assert words.SORT_NAMES_MISMATCH() not in explanation
        assert (reason in explanation) == (language == "en")


def test_selected_worker_marks_only_the_selected_tracks_for_optional_refresh(qtbot, tmp_path):
    from beatneat.application.identification_service import IdentificationOutcome
    from beatneat.application.manual_research import is_manual_research
    from beatneat.ui.background_workers import IdentificationWorker, ScanCancellationToken

    seen = {}
    paths = (tmp_path / "first.mp3", tmp_path / "second.mp3")

    class Processor:
        def identify(self, path, **kwargs):
            seen[path] = is_manual_research()
            return IdentificationOutcome("unresolved", 0, "test", "No results")

    worker = IdentificationWorker(
        Processor, paths, ScanCancellationToken(), maximum_parallel_tracks=2
    )
    worker.run()
    assert seen == dict.fromkeys(paths, True)
    assert not is_manual_research()
