"""The Library Fill window reviews both scopes before asking once."""

from pathlib import Path

import pytest
from tests.unit.automation.test_release_fill_batches import finished as _fixture

from beatneat.ui.release_fill_dialog import ReleaseFillDialog

finished = _fixture


def _dialog(qtbot, service, tracks, confirm, *, enabled=True):
    selected = tuple((row["inventory_id"], Path(row["path"])) for row in tracks)
    dialog = ReleaseFillDialog(
        lambda: service,
        track_source=lambda: iter(selected),
        selected_count=len(selected),
        disc=enabled,
        sorts=enabled,
        confirm=confirm,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


@pytest.mark.parametrize("language", ["de", "es", "fr"])
def test_translated_sort_headings_fit_on_each_page(qtbot, finished, language):
    from beatneat.messages import load_catalog, using_catalog

    service, tracks, _, _ = finished
    with using_catalog(load_catalog(language)):
        dialog = _dialog(qtbot, service, tracks, pytest.fail)
        dialog.resize(760, 550)
        dialog.preview.click()
        qtbot.waitUntil(dialog.write.isEnabled, timeout=15000)
        header = dialog.table.horizontalHeader()
        for kind in ("changes", "left_out", "changes"):
            dialog.kind.setCurrentIndex(dialog.kind.findData(kind))
            qtbot.waitUntil(dialog.write.isEnabled, timeout=15000)
            count = 5 if kind == "changes" else 2
            assert header.count() == count
            for column in range(count):
                assert header.sectionSize(column) >= header.sectionSizeHint(column)


@pytest.mark.parametrize("retained", [True, False])
def test_finished_songs_scope_and_confirmation(qtbot, finished, retained):
    service, tracks, flags, _ = finished
    if not retained:
        flags["backup_strategy"] = "database_history"
    seen = []
    before = [Path(row["path"]).read_bytes() for row in tracks]

    def confirm(parent, spec):
        seen.append(spec)
        return len(seen) > 1

    dialog = _dialog(qtbot, service, tracks[:1], confirm)
    assert dialog.scope.currentData() == "tracks"
    assert not dialog.write.isEnabled()
    dialog.preview.click()
    qtbot.waitUntil(dialog.write.isEnabled, timeout=15000)
    assert dialog.table.model().rowCount() == 1
    assert dialog.table.model().index(0, 1).data() == "Late takes"
    dialog.scope.setCurrentIndex(dialog.scope.findData("whole_library"))
    assert not dialog.write.isEnabled()
    dialog.preview.click()
    qtbot.waitUntil(dialog.write.isEnabled, timeout=15000)
    assert dialog.table.model().rowCount() == 4
    assert dialog.write.property("writeAction") is True
    assert (
        dialog.kind.width()
        >= dialog.kind.fontMetrics().horizontalAdvance(dialog.kind.currentText()) + 20
    )
    assert "5" in dialog.summary.text() and "1" in dialog.summary.text()
    dialog.kind.setCurrentIndex(dialog.kind.findData("left_out"))
    qtbot.waitUntil(dialog.write.isEnabled, timeout=15000)
    assert dialog.table.model().index(0, 0).data() == Path(tracks[-1]["path"]).name
    assert "research" in dialog.table.model().index(0, 1).data()
    dialog.write.click()
    assert len(seen) == 1 and len(seen[0].rows) == 12
    if retained:
        assert not seen[0].problems and "Undo" in seen[0].reversibility
    else:
        assert "old tags" in dialog.backup.text()
        assert not seen[0].problems and "undo" in seen[0].reversibility.lower()
    assert before == [Path(row["path"]).read_bytes() for row in tracks]
    with qtbot.waitSignal(dialog.changed, timeout=20000):
        dialog.write.click()
    assert not dialog.write.isEnabled()
    assert "4" in dialog.summary.text()
    assert Path(tracks[0]["path"]).read_bytes() != before[0]
    assert Path(tracks[-1]["path"]).read_bytes() == before[-1]


def test_settings_and_no_selection_leave_no_implicit_action(qtbot, finished):
    service, _, _, _ = finished
    dialog = _dialog(qtbot, service, [], pytest.fail, enabled=False)
    assert dialog.scope.currentData() == "whole_library"
    assert "Settings" in dialog.intro.text() and "Fill missing conductor" in dialog.intro.text()
    assert not dialog.only_manual.isEnabled()
    assert not dialog.preview.isEnabled()
    assert not dialog.write.isEnabled()


def test_library_offers_fill_even_when_the_tag_editor_is_off(qtbot, finished, monkeypatch):
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    service, _, flags, _ = finished
    flags.update(
        fill_missing_disc_titles=False, fill_missing_sort_names=False, fill_missing_conductor=True
    )
    window = MainWindow(service.session_factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    calls = []
    monkeypatch.setattr(window.library_actions_controller, "inventory_selection_count", lambda: 0)

    def inspect(dialog):
        calls.append(dialog.scope.currentData())
        assert dialog.preview.isEnabled() and dialog.only_manual.isEnabled()
        assert not dialog.only_manual.isChecked()
        assert dialog.only_manual.text() == "Only songs I approved myself"
        assert "Conductor" in dialog.intro.text()
        assert dialog.windowTitle() == button.text()

    monkeypatch.setattr(ReleaseFillDialog, "exec", inspect)
    button = window.library_workspace.release_fill_button
    assert button.text() == "Fill missing disc titles, sort names, artist lists and conductors"
    assert button in dict(window.library_workspace.selection_actions.groups)["Tags and names"]
    assert (
        button.isEnabled()
        and button.accessibleName() == window.library_workspace.release_fill_button.text()
    )
    button.click()
    assert calls == ["whole_library"]
    window.close()


def test_activity_names_songs_skipped_by_undo():
    from unittest.mock import Mock

    from beatneat.ui.activity_wiring import ActivityController

    controller = Mock(_closed=False)
    controller._undo_entry.undo_operation = "library.tags.undo"
    controller._undo_entry.source = "tag-editor"
    controller._undo_entry.title = "Fill empty fields"
    controller._undo_entry.detail = ""
    controller._plex_after.return_value = ("", None)
    result = {
        "left_out": [{"path": "a.mp3"}, {"path": "b.mp3"}],
        "restored_count": 1,
        "status": "partial",
    }
    ActivityController._on_tool_undone(controller, "library.tags.undo", result)
    warning = controller._window._show_operation_warning
    warning.assert_called_once()
    assert "a.mp3" in warning.call_args.args[1] and "b.mp3" in warning.call_args.args[1]


def test_whole_library_keeps_the_run_on_stop_and_continue(qtbot, finished, monkeypatch):
    from threading import Event

    from beatneat.automation import release_fill

    service, _, _, _ = finished
    reached, release = Event(), Event()
    original = release_fill.plan_chunk
    calls = []

    def hold(*args, **kwargs):
        data = original(*args, **kwargs)
        calls.append(data)
        if len(calls) == 1:
            reached.set()
            assert release.wait(20)
        return data

    monkeypatch.setattr(release_fill, "plan_chunk", hold)
    dialog = _dialog(qtbot, service, [], pytest.fail)
    dialog.preview.click()
    try:
        qtbot.waitUntil(lambda: dialog.stop.isEnabled() and reached.is_set(), timeout=15000)
        assert "Elapsed" in dialog.status.text()
        run_id = dialog._run["run_id"]
        dialog.stop.click()
        qtbot.waitUntil(lambda: dialog._run.get("control") == "pause", timeout=15000)
    finally:
        release.set()
    qtbot.waitUntil(dialog.resume.isEnabled, timeout=15000)
    assert not dialog.scope.isEnabled() and not dialog.write.isEnabled()
    dialog.resume.click()
    qtbot.waitUntil(dialog.write.isEnabled, timeout=15000)
    assert dialog._run["run_id"] == run_id and len(calls) == 3
