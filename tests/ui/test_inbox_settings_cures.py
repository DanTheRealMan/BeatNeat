"""Inbox choices follow saved permission across open pages."""

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QPushButton
from tests.ui.inbox_pages import Service, context
from tests.unit.application.test_v0913_inbox_permission import library as library

from beatneat.ui import messages_inbox as m
from beatneat.ui.inbox_page import FolderCard, InboxPage
from beatneat.ui.inbox_settings import InboxSettings
from beatneat.ui.inbox_setup import InboxSetup


def button(page, title):
    return next(
        (b for b in page.findChildren(QPushButton) if b.isVisible() and b.text() == title), None
    )


def test_setup_grant_and_withdraw_reach_open_settings(qtbot, library):
    ctx = context(roots=(library.music,))
    panel = InboxSettings(library.rules, ctx)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.mouseClick(panel.tabs.buttons[1], Qt.MouseButton.LeftButton)
    setup = InboxSetup(
        ctx,
        rules=library.rules,
        save=lambda path, choices: True,
        current=library.folder().choices,
        can_preview=True,
    )
    qtbot.addWidget(setup)
    setup.show()
    setup.path.setText(str(library.inbox))
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().confirm.click())
    qtbot.mouseClick(setup.allow, Qt.MouseButton.LeftButton)
    assert library.folder().permission == "given"
    qtbot.waitUntil(lambda: button(panel, m.INBOX_REVOKE()) is not None, timeout=4000)
    assert panel.rows["destination"].currentText() == str(library.music)
    qtbot.mouseClick(button(panel, m.INBOX_REVOKE()), Qt.MouseButton.LeftButton)
    assert library.rules.grant(library.inbox) is None
    assert button(panel, m.INBOX_REVOKE()) is None


def test_review_rechecks_other_folders_when_song_counts_stay_the_same(qtbot, library):
    service = Service()
    service.songs = ()
    page = InboxPage(library.rules, context(roots=(library.music,)), lambda: service)
    qtbot.addWidget(page)
    page.resize(1100, 800)
    page.show()
    page.reload()

    def badge():
        return next(
            (
                c.badge.text()
                for c in page.findChildren(FolderCard)
                if c.folder == library.second and c.isVisible()
            ),
            "",
        )

    qtbot.waitUntil(lambda: badge() == m.INBOX_APPROVE())
    library.give(library.second)
    qtbot.waitUntil(lambda: badge() == m.INBOX_GIVEN(), timeout=4000)
    library.rules.change(library.second, {"mode": "prepare_only"})
    qtbot.waitUntil(lambda: badge() == m.INBOX_APPROVE(), timeout=4000)
    library.rules.change(library.second, {"mode": "clean_and_file"})
    qtbot.waitUntil(lambda: badge() == m.INBOX_GIVEN(), timeout=4000)
    library.rules.withdraw_permission(library.second)
    qtbot.waitUntil(lambda: badge() == m.INBOX_APPROVE(), timeout=4000)


def test_playlist_file_menu_asks_and_shows_the_place(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog

    answers = iter(["", str(tmp_path), str(tmp_path.parent)])
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: next(answers))
    setup = InboxSetup(context(connected=("playlist_file",)))
    qtbot.addWidget(setup)
    setup.resize(1100, 800)
    setup.show()
    field = setup.menus.buttons["playlist_programs"]

    def choose(text):
        menu = field.menu()
        menu.popup(field.mapToGlobal(field.rect().bottomLeft()))
        action = next(a for a in menu.actions() if a.text() == text)
        qtbot.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())

    choose(m.INBOX_FILE())
    assert not setup.current.playlist_programs
    choose(m.INBOX_FILE())
    assert setup.current.playlist_folder == tmp_path
    assert str(tmp_path) in field.toolTip()
    choose(m.INBOX_CHANGE())
    assert setup.current.playlist_folder == tmp_path.parent


def test_playlist_file_in_each_settings_tab(qtbot, monkeypatch, library):
    from PySide6.QtWidgets import QCheckBox, QFileDialog

    panel = InboxSettings(library.rules, context(connected=("playlist_file",)))
    qtbot.addWidget(panel)
    panel.show()
    for index in (0, 1):
        qtbot.mouseClick(panel.tabs.buttons[index], Qt.MouseButton.LeftButton)
        answers = iter(["", str(library.music)])
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args, it=answers: next(it))
        field = panel.rows["playlist_programs"]
        file = next(box for box in field.findChildren(QCheckBox) if box.text() == m.INBOX_FILE())
        assert file.isEnabled()
        qtbot.waitUntil(file.isVisible)
        qtbot.mouseClick(file, Qt.MouseButton.LeftButton, pos=QPoint(8, file.height() // 2))
        assert not file.isChecked()
        qtbot.mouseClick(file, Qt.MouseButton.LeftButton, pos=QPoint(8, file.height() // 2))
        assert file.isChecked()
        assert button(field, m.INBOX_CHANGE()) is not None


def open_settings(qtbot, library, request):
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    window = MainWindow(library.sessions)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    workspace.open_group("inbox")
    qtbot.waitUntil(lambda: workspace.inbox_panel is not None)
    panel = workspace.inbox_panel
    qtbot.mouseClick(panel.tabs.buttons[1], Qt.MouseButton.LeftButton)
    request.addfinalizer(window.settings_form.discard_settings_changes)
    return window, workspace, panel


def pick(qtbot, combo, value):
    combo.showPopup()
    view = combo.view()
    index = combo.model().index(combo.findData(value), 0)
    view.scrollTo(index)
    qtbot.mouseClick(
        view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center()
    )
    assert combo.currentData() == value


def test_folder_bar_and_leaving_count_actual_changes(qtbot, library, request):
    from PySide6.QtWidgets import QMessageBox

    from beatneat.ui.navigation_map import Workspace

    window, workspace, panel = open_settings(qtbot, library, request)
    pick(qtbot, panel.rows["mode"], "my_choice")
    qtbot.waitUntil(lambda: workspace.save_bar.isVisible())
    assert workspace.save_button.text() == "Save 1 change"
    assert not workspace.save_status.isVisible()
    pick(qtbot, panel.rows["copies"], "new")
    qtbot.mouseClick(panel.tabs.buttons[2], Qt.MouseButton.LeftButton)
    pick(qtbot, panel.rows["check_schedule"], "off")
    qtbot.waitUntil(lambda: workspace.save_button.text() == "Save 3 changes")
    window.navigation.setCurrentRow(Workspace.REVIEW)
    prompt = window.findChild(QMessageBox, "settingsUnsavedPrompt")
    assert prompt and "3 settings" in prompt.text()
    prompt.findChild(QPushButton, "settingsUnsavedKeepButton").click()
    workspace.discard_button.click()
    assert panel.rows["check_schedule"].currentData() == "every_15_minutes"
    assert not workspace.save_bar.isVisible()
    pick(qtbot, panel.rows["check_schedule"], "off")
    qtbot.waitUntil(workspace.save_bar.isVisible)
    workspace.save_button.click()
    assert library.folder(library.second).choices.check_schedule == "off"
    qtbot.waitUntil(lambda: not workspace.save_bar.isVisible())


def test_invalid_folder_time_keeps_the_edit_beside_its_reason(qtbot, library, request):
    window, workspace, panel = open_settings(qtbot, library, request)
    field = panel.rows["check_time"]
    field.selectAll()
    qtbot.keyClicks(field, "2799")
    qtbot.waitUntil(lambda: bool(window.settings_change_tracker.problem))
    assert "27:99" in field.accessibleDescription()
    assert workspace.save_button.text() == "Save 1 change"
    workspace.save_button.click()
    assert library.folder().choices.check_time == "03:00"
    assert field.text() == "27:99"
    workspace.discard_button.click()
    assert panel.rows["check_time"].text() == "03:00"


def test_wider_save_warns_then_prepares_until_allowed(qtbot, library, request):
    library.give()
    window, workspace, panel = open_settings(qtbot, library, request)
    pick(qtbot, panel.rows["copies"], "new")
    qtbot.waitUntil(lambda: "permission" in workspace.unsaved_preview.text().lower())
    assert library.rules.grant(library.inbox)
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
    workspace.save_button.click()
    assert library.folder().choices.copies == "new"
    assert library.folder().permission == "asks"
    assert not library.rules.grant(library.inbox)
    assert not window.settings_form.has_unsaved_settings()


def test_wizard_and_settings_share_the_saved_playlist_folder(qtbot, library, request, monkeypatch):
    from dataclasses import replace

    from PySide6.QtWidgets import QCheckBox, QFileDialog

    from beatneat.ui import inbox_settings
    from beatneat.ui.navigation_map import Workspace

    library.settings(online_lookup_enabled=True)
    real_context = inbox_settings.context
    monkeypatch.setattr(inbox_settings, "context", lambda w: replace(real_context(w), room="10 GB"))
    window, workspace, panel = open_settings(qtbot, library, request)
    qtbot.mouseClick(panel.tabs.buttons[0], Qt.MouseButton.LeftButton)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(library.music))
    program = panel.rows["playlist_programs"]
    file = next(b for b in program.findChildren(QCheckBox) if b.text() == m.INBOX_FILE())
    qtbot.waitUntil(file.isVisible)
    qtbot.mouseClick(file, Qt.MouseButton.LeftButton, pos=QPoint(8, file.height() // 2))
    edit = panel.rows["playlist"].lineEdit()
    edit.selectAll()
    qtbot.keyClicks(edit, "Sunrise")
    qtbot.waitUntil(workspace.save_bar.isVisible)
    workspace.save_button.click()
    assert library.folder().choices.playlist_folder == library.music
    assert library.folder().choices.playlist == "Sunrise"
    new = library.base / "Delivery"
    new.mkdir()
    panel.add.click()
    setup = window.findChild(InboxSetup)
    setup.path.setText(str(new))
    setup.modes.cards["clean_and_file"].button.click()
    assert setup.allow.isEnabled(), setup.allow.toolTip()
    confirmed = []

    def accept():
        dialog = QApplication.activeModalWidget()
        if dialog:
            confirmed.append(dialog)
            dialog.confirm.click()

    QTimer.singleShot(0, accept)
    setup.allow.click()
    assert confirmed and library.rules.grant(new)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace.open_group("inbox")
    qtbot.mouseClick(panel.tabs.buttons[panel.paths.index(new) + 1], Qt.MouseButton.LeftButton)
    assert button(panel, m.INBOX_REVOKE())
    assert panel.rows["destination"].currentText() == str(library.music)
