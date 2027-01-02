"""Folder choices never stand in for permission."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog

from beatneat.application.standing_permission import PermissionLine, PermissionPreview
from beatneat.config import UserSettings
from beatneat.domain.inbox import ChoiceChange, InboxChoices, InboxFolder, Wider
from beatneat.ui.inbox_choices import Choices, MenuContext
from beatneat.ui.inbox_permission import PermissionDialog, change_folder
from beatneat.ui.inbox_settings import ABOUT, InboxSettings
from beatneat.ui.inbox_setup import InboxSetup
from beatneat.ui.layout_items import grid_widget


def test_copy_setting_explains_the_shared_name_and_where_the_other_copy_goes():
    hint = ABOUT["copies"]()
    assert "same file name" in hint and "recovery folder" in hint


class Rules:
    def __init__(self, root: Path) -> None:
        self.items = tuple(InboxFolder(root / str(i), InboxChoices()) for i in range(32))
        self.edits: list[Any] = []
        self.clicks: list[Any] = []
        self.wider: tuple[Wider, ...] = ()
        self.preview = PermissionPreview("once", (PermissionLine("tags", "Write tags"),), (), ())

    def folders(self):
        return self.items

    def choices(self, path):
        return next(f.choices for f in self.items if f.path == path)

    def change(self, path, values, *, in_window):
        self.edits.append((path, values, in_window))
        old = next(f for f in self.items if f.path == path)
        if self.wider:
            return ChoiceChange(old, frozenset(), self.wider)
        new = replace(old, choices=replace(old.choices, **values), own=frozenset(values))
        self.items = tuple(new if f == old else f for f in self.items)
        return ChoiceChange(new, new.own)

    def preview_permission(self, path):
        return replace(self.preview, new=self.wider)

    def give_permission(self, path, confirmation_id):
        self.clicks.append((path, confirmation_id))
        return replace(self.items[0], permission="given")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("check_schedule", "hourly"),
        ("copies", "better"),
        ("copy_tags", "new"),
        ("loudness", "playback_tags"),
        ("destination", Path("Music")),
        ("playlist", "Mix"),
    ],
)
def test_six_menus_change_only_one_folder(qtbot, tmp_path, field, value):
    rules = Rules(tmp_path)
    folder = rules.items[1]
    ctx = MenuContext(UserSettings(loudness_tags_enabled=True), (Path("Music"),), ("Mix",))
    menus = Choices(
        folder.choices, ctx, lambda change: change_folder(menus, rules, folder.path, change)
    )
    button = menus.buttons[field]
    qtbot.addWidget(button)
    assert button.accessibleName()
    actions = button.menu().actions()
    assert actions[-1].text().endswith("…")
    next(a for a in actions if a.data() == value).trigger()
    assert rules.edits[-1][0] == folder.path and rules.edits[-1][2]
    assert rules.edits[-1][1][field] == value
    assert rules.items[0].choices == InboxChoices()
    assert not rules.clicks


def test_wider_refusal_restores_old_choice(qtbot, tmp_path, monkeypatch):
    rules = Rules(tmp_path)
    path = rules.items[0].path
    rules.wider = (Wider("Copies", "Ask me", "Keep both"),)
    monkeypatch.setattr(PermissionDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    assert not change_folder(None, rules, path, {"copies": "both"})
    assert rules.choices(path).copies == "ask" and not rules.clicks


def test_permission_only_at_click(qtbot, tmp_path):
    rules = Rules(tmp_path)
    path = rules.items[0].path
    dialog = PermissionDialog(rules, path, rules.preview)
    qtbot.addWidget(dialog)
    dialog.show()
    assert "Write tags" in dialog.body.text()
    assert not rules.clicks
    dialog.confirm.setFocus()
    qtbot.keyClick(dialog.confirm, Qt.Key.Key_Space)
    assert rules.clicks == [(path, "once")]
    blocked = replace(rules.preview, problem="This folder only prepares.")
    dialog = PermissionDialog(rules, path, blocked)
    qtbot.addWidget(dialog)
    assert not dialog.confirm.isEnabled() and blocked.problem in dialog.body.text()


def test_setup_saves_prepare_only_as_the_folders_own_mode(qtbot, tmp_path):
    from tests.naming_fixtures import named_library

    from beatneat.application.inbox_rules import InboxRules

    with named_library(tmp_path) as library:
        rules = InboxRules(library.service.session_factory)
        ctx = MenuContext(UserSettings())
        panel = InboxSettings(rules, ctx)
        qtbot.addWidget(panel)
        setup = InboxSetup(ctx, save=panel._stage, current=panel._general())
        qtbot.addWidget(setup)
        new = tmp_path / "Arrivals"
        new.mkdir()
        setup.path.setText(str(new))
        setup.modes.cards["prepare_only"].button.click()
        setup.prepare.click()
        library.service.update_settings({"intake_folders": [str(new)]})
        assert panel.saved()
        saved = panel.folders[new]
        assert saved.choices.mode == "prepare_only" and "mode" in saved.own
        assert rules.grant(new) is None


def test_folder_tabs_and_setup(qtbot, tmp_path):
    rules = Rules(tmp_path)
    ctx = MenuContext(UserSettings())
    panel = InboxSettings(rules, ctx)
    qtbot.addWidget(panel)
    assert panel.tabs.count() == 33
    panel.tabs.setCurrentIndex(32)
    assert panel.folder == rules.items[-1].path
    setup = InboxSetup(ctx)
    qtbot.addWidget(setup)
    setup.resize(1080, 760)
    setup.show()
    qtbot.waitUntil(lambda: grid_widget(setup.steps, 1, 0) is not None)
    assert setup.steps.count() == 9
    assert not setup.allow.isEnabled() and setup.allow.toolTip()
    assert not setup.menus.buttons["loudness"].menu().actions()[1].isEnabled()
    assert all(b.accessibleName() for b in setup.menus.buttons.values())


def test_another_folder_takes_the_choices_but_not_the_permission(qtbot, tmp_path, monkeypatch):
    rules = Rules(tmp_path)
    old, new = rules.items[0].path, tmp_path / "Other"
    first = replace(
        rules.items[0],
        choices=InboxChoices(copies="better"),
        own=frozenset({"copies"}),
        permission="given",
    )
    rules.items = (first, *rules.items[1:])
    panel = InboxSettings(rules, MenuContext(UserSettings()))
    qtbot.addWidget(panel)
    panel.tabs.setCurrentIndex(1)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: "")
    panel._other_place()
    assert panel.paths[0] == old and not panel.pending
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(new))
    panel._other_place()
    assert panel.paths[0] == new and old not in panel.paths and panel.tabs.count() == 33
    assert panel.pending == {new: {"copies": "better"}}
    assert panel.folder == new and panel.folders[new].permission == "none"
    assert panel.rows["copies"].currentData() == "better"
    assert not rules.edits and not rules.clicks  # only Save changes something


def test_setup_saved_scope_must_match_before_permission(qtbot, tmp_path):
    rules = Rules(tmp_path)
    path = rules.items[0].path
    settings = UserSettings(online_lookup_enabled=True)
    setup = InboxSetup(
        MenuContext(settings, room="10 GiB"),
        save=lambda p, c: True,
        rules=rules,
        can_preview=True,
        current=InboxChoices(mode="clean_and_file", destination=tmp_path / "Music"),
    )
    qtbot.addWidget(setup)
    setup.path.setText(str(path))
    assert setup.allow.isEnabled()
    setup.allow.click()
    assert rules.clicks == []
    assert setup.reason.text()


def test_read_only_folder_menus_and_bad_preview(qtbot, tmp_path):
    rules = Rules(tmp_path)
    path = rules.items[0].path
    ctx = MenuContext(UserSettings(), writable=False)
    menus = Choices(rules.choices(path), ctx, lambda values: rules.edits.append(values))
    for button in menus.buttons.values():
        qtbot.addWidget(button)
        assert not button.menu().actions()[0].isEnabled()
    dialog = PermissionDialog(rules, path, replace(rules.preview, confirmation_id=""))
    qtbot.addWidget(dialog)
    assert not dialog.confirm.isEnabled()
    assert not rules.clicks


def test_write_access_lost_after_permission_preview(qtbot, tmp_path):
    rules = Rules(tmp_path)
    access = [True]
    dialog = PermissionDialog(rules, rules.items[0].path, rules.preview, writable=lambda: access[0])
    qtbot.addWidget(dialog)
    access[0] = False
    dialog.confirm.click()
    assert not rules.clicks and not dialog.confirm.isEnabled()


def test_one_confirmation_names_the_delivery_and_never_renews_permission(qtbot, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    from beatneat.automation import inbox_run
    from beatneat.config import UserSettings
    from beatneat.domain.inbox import InboxChoices, InboxFolder
    from beatneat.ui.inbox_choices import MenuContext
    from beatneat.ui.inbox_page import InboxPage

    folder = Path("Delivery")
    offer = SimpleNamespace(
        folder=folder,
        playlists=(("playlist_file", "Spring"),),
        items=(
            {
                "path": "One.flac",
                "album": "First",
                "target": "Library/One.flac",
                "removed": "Older.flac",
            },
        ),
    )
    made = []
    asked = []
    allow = [False]

    def ask(box):
        asked.append(box.text())
        return QMessageBox.StandardButton.Yes if allow[0] else QMessageBox.StandardButton.No

    def invoke(name, args):
        if name.endswith("status"):
            return {
                "folders": [
                    dict(
                        folder=str(folder), reason="daily_limit", states={"waits": 1}, can_file=True
                    )
                ]
            }
        assert name.endswith("arrivals.list")
        return {"total": 0, "items": []}

    rules = SimpleNamespace(
        folders=lambda: (InboxFolder(folder, InboxChoices(), permission="given"),)
    )
    service = SimpleNamespace(invoke=invoke)
    monkeypatch.setattr(inbox_run, "filing_preview", lambda *_: offer)
    monkeypatch.setattr(
        inbox_run,
        "file_confirmed",
        lambda _, preview: made.append(preview) or {"status": "checked"},
    )
    monkeypatch.setattr(QMessageBox, "exec", ask)
    page = InboxPage(rules, MenuContext(UserSettings()), lambda: service)
    qtbot.addWidget(page)
    page.reload()
    qtbot.waitUntil(lambda: "file" in page.state.buttons)
    page.state.buttons["file"].click()
    qtbot.waitUntil(lambda: bool(asked))
    assert not made
    assert all(
        word in asked[0]
        for word in ("First", "One.flac", "Library/One.flac", "Older.flac", "Spring")
    )
    allow[0] = True
    qtbot.waitUntil(lambda: not page._reader.busy and not page._action.busy)
    page.state.buttons["file"].click()
    qtbot.waitUntil(lambda: len(made) == 1)
    assert made == [offer] and len(asked) == 2


def test_saved_playlist_identity_is_not_a_separate_settings_control():
    from beatneat.ui.inbox_settings import search_rows

    rows = search_rows()
    assert "playlist" in rows
    assert not {"playlist_folder", "playlist_ids"} & rows.keys()
