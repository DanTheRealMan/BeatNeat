"""The explicit, single-song Review action never approves other changes."""

import os

import pytest
from tests.unit.automation.test_review_letters import GARBLE, NAMES
from tests.unit.automation.test_review_letters import researched as researched
from tests.unit.automation.test_review_letters import two_songs as two_songs

from beatneat.audio.tag_editor import read_editable_tags
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.track_context_menu import menu_action


@pytest.fixture
def opened_review(qtbot, researched):
    service, path, args = researched
    service.update_settings({"review_garbled_letters": True, "online_lookup_enabled": False})
    window = MainWindow(service.session_factory, user_settings=service._settings())
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    window.show()
    try:
        qtbot.waitUntil(lambda: window.review_queue_controller.select_review_path(path))
        qtbot.waitUntil(lambda: window.review_selection.candidate_id == args["candidate_id"])
        yield window, path
    finally:
        window.close()


@pytest.mark.parametrize("answer", ["yes", "cancel", "changed"])
def test_only_confirming_the_same_selection_and_keep_choices_writes(
    qtbot, opened_review, monkeypatch, answer
):
    window, path = opened_review
    page = window.review_page
    original = path.read_bytes()
    action = page.review_letters_action
    assert action.isVisible() and action.isEnabled()
    assert action in page.approve_menu_button.menu().actions()
    page.lock_artist_field_checkbox.setChecked(True)
    shown = []

    def confirm(dialog):
        shown.append(dialog.spec)
        if answer == "changed":
            page.lock_album_field_checkbox.setChecked(True)
        return int(answer != "cancel")

    monkeypatch.setattr("beatneat.ui.review_letters.LetterDialog.exec", confirm)
    action.trigger()
    qtbot.waitUntil(lambda: bool(shown) and not window.review_approvals_controller.busy())
    (preview,) = shown
    assert [(row.before, row.after) for row in preview.rows] == [
        (GARBLE[key], name) for key, name in NAMES.items() if key != "artist"
    ]
    assert "The saved research for this song writes the name this way." in preview.summary
    # The "How" panel starts closed. Show the space and drive before the click.
    assert "Undo" in preview.summary and path.drive in preview.summary
    if answer == "yes":
        tags = read_editable_tags(path)
        assert tags["title"] == ("Café",)
        assert tags["artist"] == (GARBLE["artist"],)
        window.history_controller.reload_file_transaction_history()
        model = window.history_controller.file_transaction_model
        assert "Garbled letters repaired" in {
            model.index(i, 4).data() for i in range(model.rowCount())
        }
    else:
        assert path.read_bytes() == original


def test_repair_progress_has_no_approval_hint(qtbot, opened_review, monkeypatch):
    monkeypatch.setattr("beatneat.ui.review_letters.LetterDialog.exec", lambda _: 0)
    window, _ = opened_review
    page = window.review_page
    page.review_letters_action.trigger()
    jobs = window.review_approvals_controller
    label, tip, reason = (
        jobs.approval_job.label,
        page.review_progress.cancel_button.toolTip(),
        jobs._review_job_reason(),
    )
    qtbot.waitUntil(lambda: not jobs.busy())
    assert "approv" not in (label + tip + reason).lower()


def test_off_by_default_has_no_action(qtbot, researched):
    service, path, _args = researched
    window = MainWindow(service.session_factory, user_settings=service._settings())
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    qtbot.waitUntil(lambda: window.review_queue_controller.select_review_path(path))
    menu = window.track_menu_controller.installers["review"].build()
    assert not window.review_page.review_letters_action.isVisible()
    assert menu is not None and menu_action(menu, "repair_letters") is None
    window.close()


@pytest.mark.parametrize("count", [1, 2])
def test_review_menu_opens_the_same_letter_preview(qtbot, two_songs, monkeypatch, count):
    service, paths, _songs = two_songs
    window = MainWindow(service.session_factory, user_settings=service._settings())
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    window.show()
    selected = paths[-count:]
    assert window.review_queue_controller.select_review_paths(selected)
    source = window.review_page.review_letters_action
    qtbot.waitUntil(source.isEnabled)
    installer = window.track_menu_controller.installers["review"]
    action = menu_action(installer.build(), "repair_letters")
    assert action is not None and action.isVisible() and source.isVisible()
    assert action.isEnabled() and action.toolTip() == source.toolTip()
    assert action.property("changes") == "files"
    shown = []

    def cancel(dialog):
        shown.append(dialog.spec)
        return 0

    monkeypatch.setattr("beatneat.ui.review_letters.LetterDialog.exec", cancel)
    jobs = window.review_approvals_controller
    action.trigger()
    qtbot.waitUntil(lambda: bool(shown) and not jobs.busy())
    assert len(shown) == 1
    assert {row.tooltip for row in shown[0].rows} == {str(path) for path in selected}
    source.trigger()
    qtbot.waitUntil(lambda: len(shown) >= 2 and not jobs.busy())
    assert len(shown) == 2 and shown[0].rows == shown[1].rows

    window.review_page.review_table.clearSelection()
    menu = installer.build()
    disabled = menu_action(menu, "repair_letters")
    assert disabled is not None and not disabled.isEnabled() and not source.isEnabled()
    assert (
        disabled.toolTip() == menu_action(menu, "approve").toolTip() == "Select at least one track."
    )
    window.close()


def _toggle(dialog, index):
    from PySide6.QtCore import Qt

    item = dialog.panel.table.item(index, 0)
    assert item.flags() & Qt.ItemFlag.ItemIsUserCheckable
    item.setCheckState(
        Qt.CheckState.Unchecked
        if item.checkState() == Qt.CheckState.Checked
        else Qt.CheckState.Checked
    )


def test_show_the_id3v1_warning_before_confirming_only_where_needed(qtbot, two_songs):
    from beatneat.ui.review_letters import LetterDialog

    service, _paths, songs = two_songs
    preview = service.invoke("review.letters.preview", {"songs": songs})
    assert "id3v1_note" not in preview
    preview["items"][0]["id3v1_unchanged"] = True
    dialog = LetterDialog(preview)
    qtbot.addWidget(dialog)
    dialog.show()
    assert "ID3v1" in dialog.panel.summary_label.text()
    for row in (0, 1, 2):
        _toggle(dialog, row)
    assert "ID3v1" not in dialog.panel.summary_label.text()


def test_untick_album_and_retain_choices_after_refresh(qtbot, two_songs):
    from beatneat.ui.review_letters import LetterDialog

    service, _paths, songs = two_songs
    preview = service.invoke("review.letters.preview", {"songs": songs})
    dialog = LetterDialog(preview)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.selected_rows() == tuple(range(1, 9))
    _toggle(dialog, 2)
    assert dialog.selected_rows() == (1, 2, 5, 6, 7, 8)
    assert "Needs the repaired album title." in dialog.panel.table.item(3, 1).text()
    _toggle(dialog, 2)
    assert dialog.selected_rows() == (1, 2, 3, 5, 6, 7, 8)
    for row in (0, 1, 2):
        _toggle(dialog, row)
    assert dialog.selected_rows() == (5, 6, 7, 8)
    assert "Undo" in dialog.panel.summary_label.text()
    other = LetterDialog(preview, previous=dialog.choices())
    qtbot.addWidget(other)
    assert other.selected_rows() == (5, 6, 7, 8)
    for row in range(4, 7):
        _toggle(other, row)
    assert other.selected_rows() == ()
    assert not other.panel.confirm_button.isEnabled()


def test_review_selection_confirms_only_checked_fields_once(qtbot, two_songs, monkeypatch):
    service, paths, _songs = two_songs
    window = MainWindow(service.session_factory, user_settings=service._settings())
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    window.show()
    shown = []

    def confirm(dialog):
        shown.append(dialog.spec)
        for index in (1, 2, 5, 6):
            _toggle(dialog, index)
        return 1

    monkeypatch.setattr("beatneat.ui.review_letters.LetterDialog.exec", confirm)
    assert window.review_queue_controller.select_review_paths(paths)
    action = window.review_page.review_letters_action
    qtbot.waitUntil(action.isEnabled)
    action.trigger()
    qtbot.waitUntil(lambda: bool(shown) and not window.review_approvals_controller.busy())
    assert len(shown) == 1 and len(shown[0].rows) == 8
    for path in paths:
        tags = read_editable_tags(path)
        assert tags["title"] == ("Café",)
        assert tags["artist"] == (GARBLE["artist"],)
        assert tags["album"] == (GARBLE["album"],)
    window.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows exclusive sharing mode")
@pytest.mark.parametrize("count", [1, 2])
def test_busy_song_refresh_explains_the_lock_once(qtbot, two_songs, monkeypatch, count):
    from contextlib import ExitStack

    from tests.unit.application.test_v0865_apply_safety import _held_open_by_another_program

    service, paths, songs = two_songs
    held = paths[1]
    original = [path.read_bytes() for path in paths]
    window = MainWindow(service.session_factory, user_settings=service._settings())
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    window.show()
    jobs = window.review_approvals_controller
    messages = []
    shown = []
    monkeypatch.setattr(jobs, "_show_review_status", messages.append)

    with ExitStack() as opened:

        def confirm(dialog):
            shown.append(dialog.spec)
            if len(shown) == 1:
                opened.enter_context(_held_open_by_another_program(held, share=0))
                return 1
            messages.extend(dialog.spec.problems)
            return 0

        monkeypatch.setattr("beatneat.ui.review_letters.LetterDialog.exec", confirm)
        assert window.review_queue_controller.select_review_paths(paths[-count:])
        if count == 1:
            qtbot.waitUntil(
                lambda: window.review_selection.candidate_id == songs[1]["candidate_id"]
            )
        action = window.review_page.review_letters_action
        qtbot.waitUntil(action.isEnabled)
        action.trigger()
        qtbot.waitUntil(lambda: bool(shown) and not jobs.busy())
    window.close()
    assert len(shown) == count
    assert [path.read_bytes() for path in paths] == original
    assert [line for line in messages if held.name in line] == [
        f"{held.name} is open in another program."
    ]


@pytest.mark.parametrize("remote", [False, True])
def test_stale_proof_shows_the_song_and_keeps_other_ticks_for_reconfirmation(
    qtbot, two_songs, monkeypatch, remote
):
    from beatneat.db.models import InventoryRecordModel

    service, paths, songs = two_songs
    original = [path.read_bytes() for path in paths]
    window = MainWindow(service.session_factory, user_settings=service._settings())
    if remote:
        from beatneat.automation.desktop_server import DesktopServer
        from beatneat.ui.tool_server_service import ToolServerService

        class Server:
            run_operation = DesktopServer.run_operation

            def call(self, operation, arguments, *, timeout=None):
                try:
                    return service.invoke(operation, arguments)
                except ValueError as exc:
                    raise RuntimeError(str(exc)) from exc

            def submit(self, operation, arguments):
                return service.submit_operation_run(operation, arguments)

            def get(self, run_id, **kwargs):
                return service.get_operation_run(run_id, **kwargs)

        workflow = ToolServerService(service, Server())
        monkeypatch.setattr(window.tools_wiring, "_tool_workflow_service", lambda: workflow)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    window.show()
    seen = []

    def confirm(dialog):
        seen.append(dialog.spec)
        if len(seen) == 1:
            for index, row in enumerate(dialog.spec.rows):
                if row.track == paths[0].name and row.field == "Artist":
                    _toggle(dialog, index)
            with service.session_factory.begin() as session:
                record = session.get(InventoryRecordModel, songs[1]["inventory_id"])
                record.current_identification_run_id = None
            return 1
        assert [p.read_bytes() for p in paths] == original
        assert any(paths[1].name in line for line in dialog.spec.problems)
        assert dialog.selected_rows() == (1, 3, 4)
        return 0

    monkeypatch.setattr("beatneat.ui.review_letters.LetterDialog.exec", confirm)
    assert window.review_queue_controller.select_review_paths(paths)
    action = window.review_page.review_letters_action
    qtbot.waitUntil(action.isEnabled)
    action.trigger()
    qtbot.waitUntil(lambda: len(seen) == 2 and not window.review_approvals_controller.busy())
    assert [p.read_bytes() for p in paths] == original
    window.close()


def test_large_dialog_preserves_choices_when_paging_and_sorting(qtbot, two_songs):
    from beatneat.ui.review_letters import LetterDialog

    service, _paths, songs = two_songs
    preview = service.invoke("review.letters.preview", {"songs": songs})
    sample = preview["items"][0]
    from pathlib import Path

    preview["items"] = [
        sample | {"path": str(Path(sample["path"]).parent / str(n) / "Evening.mp3")}
        for n in range(256)
    ]
    dialog = LetterDialog(preview)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.panel.change_list is not None)
    changes = dialog.panel.change_list
    _toggle(dialog, 0)
    original = dialog.choices()
    assert len(dialog.selected_rows()) == 1023
    changes.set_page(1)
    # A page can begin with Album, which also unticks its dependent album artist.
    position = next(i for i, row in enumerate(changes.page_rows()) if row.field == "Title")
    _toggle(dialog, position)
    assert len(dialog.selected_rows()) == 1022
    changes.set_page(0)
    _toggle(dialog, 0)
    assert len(dialog.selected_rows()) == 1023
    assert dialog.choices() != original
    before_sort = dialog.choices()
    changes.table.horizontalHeader().sectionClicked.emit(1)
    qtbot.waitUntil(lambda: changes.page_rows()[0].field == "Album")
    assert dialog.choices() == before_sort
    first = int(changes.page_rows()[0].choice_id)
    assert first in dialog.selected_rows()
    _toggle(dialog, 0)
    assert first not in dialog.selected_rows()
    dialog.reject()
