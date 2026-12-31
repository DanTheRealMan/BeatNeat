"""The Library form produces only explicit actions for the existing tag preview."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from beatneat.ui.tag_editor_dialog import TagEditorDialog


@pytest.mark.parametrize("control", ["recoveryMaxFileCountSpinBox", "backupUsageStatus"])
def test_full_recovery_has_both_routes_and_never_retries(qtbot, control):
    from PySide6.QtWidgets import QPushButton

    opened = []
    service = Service()
    dialog = TagEditorDialog(
        ((1, Path("song.flac")),), lambda: service, open_recovery=opened.append
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._failed(
        "preview",
        "Recovery location limit reached: The recovery file-count limit "
        "would be exceeded (424 projected; 423 allowed).",
    )
    assert dialog.status.text().startswith("The recovery folder is full.")
    assert "424" in dialog.status.text() and "423" in dialog.status.text()
    button = dialog.findChild(QPushButton, "open_" + control)
    assert button and button.isVisible()
    button.click()
    qtbot.waitUntil(lambda: opened == [control])
    assert not service.calls


def test_recovery_warning_on_another_write_links_to_the_space_limit(qtbot):
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.window_banners import WindowBanners

    window = QWidget()
    qtbot.addWidget(window)
    opened = []
    window._open_documented_setting = lambda tab, control: opened.append((tab, control))
    banner = WindowBanners(window).problem(
        "Recovery location limit reached",
        "The recovery disk-space limit would be exceeded (6 GiB projected; 5 GiB allowed).",
    )
    assert banner.spec.title == "The recovery folder is full."
    for action in banner.spec.actions:
        action.callback()
    assert opened == [("safety", "recoveryMaxGiBSpinBox"), ("safety", "backupUsageStatus")]


class Service:
    def __init__(self):
        self.calls = []

    def derived_writes_allowed(self):
        return True

    def invoke(self, op, args):
        self.calls.append((op, args))
        if op == "library.tags.preview":
            return {
                "status": "ready",
                "confirmation_id": "reviewed",
                "write_count": 2,
                "items": [
                    {
                        "path": row["path"],
                        "changes": [{"field": "date", "before": ["2003"], "after": []}],
                    }
                    for row in args["tracks"]
                ],
            }
        return {"status": "written", "written": 2, "operation_id": "this-edit"}


def test_large_clear_counts_all_actual_removals_before_one_confirmation(qtbot):
    from tests.ui.test_tag_editor_large_batches import _RunService, _tracks

    class Batch(_RunService):
        def invoke(self, operation, args):
            result = super().invoke(operation, args)
            if operation == "library.tags.batch.items":
                for item in result["items"]:
                    item["changes"][0]["after"] = []
            return result

    service = Batch()
    questions = []
    results = []
    dialog = TagEditorDialog(
        _tracks(501),
        lambda: service,
        confirm=lambda _, spec: questions.append(spec) or True,
        completed=results.append,
        read_form=lambda progress, cancel: {"title": ("Original",)},
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.form.isEnabled())
    dialog.form.inputs["title"].clear()
    dialog.preview.click()
    qtbot.waitUntil(lambda: bool(results), timeout=12000)
    assert len(questions) == 1 and "Remove Title from 501 songs?" in questions[0].summary
    assert service.calls.count("library.tags.batch.apply") == 1


def test_shared_values_reset_clear_and_number_in_the_shown_order(qtbot):
    service = Service()
    questions = []
    results = []
    dialog = TagEditorDialog(
        ((4, Path("z.mp3")), (2, Path("a.mp3"))),
        lambda: service,
        confirm=lambda parent, spec: questions.append(spec) or True,
        read_form=lambda progress, cancel: {
            "title": None,
            "artist": ("Käfer",),
            "date": ("2003",),
            "genre": ("Folk", "Rock"),
            "comment": ("A note",),
        },
        completed=results.append,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.form.isEnabled())
    assert not dialog.manual.isVisible() and not dialog.preview.isEnabled()
    assert dialog.preview.text() == "Write to 2 songs…"
    form = dialog.form
    assert form.inputs["artist"].text() == "Käfer"
    assert form.inputs["title"].placeholderText().lower() == "different values"
    assert form.inputs["comment"].text() == "A note" and form.inputs["comment"].isReadOnly()
    form.inputs["artist"].setText("Other")
    assert form.resets["artist"].isVisible()
    reset = form.resets["artist"]
    assert reset.minimumWidth() >= reset.fontMetrics().horizontalAdvance(reset.text()) + 20
    form.resets["artist"].click()
    assert not dialog.preview.isEnabled()
    form.inputs["date"].clear()
    form.number.click()
    qtbot.keyClick(form.inputs["date"], Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: bool(results))
    assert len(questions) == 1 and "Remove" in questions[0].summary
    assert "from 2 songs" in questions[0].summary
    assert service.calls[0][1]["tracks"] == [
        {
            "inventory_id": key,
            "path": path,
            "actions": [
                {"action": "set", "field": "date", "value": None},
                {"action": "set", "field": "track_number", "value": str(index)},
            ],
        }
        for index, (key, path) in enumerate(((4, "z.mp3"), (2, "a.mp3")), 1)
    ]
    assert service.calls[1] == ("library.tags.apply", {"confirmation_id": "reviewed"})
    assert results[0]["operation_id"] == "this-edit"


def test_multivalue_edits_are_not_flattened(qtbot):
    dialog = TagEditorDialog(((1, Path("song.flac")),), Service)
    qtbot.addWidget(dialog)
    dialog.form.load({"genre": ("Folk", "Rock")})
    dialog.form.inputs["genre"].setText("Folk; Pop")
    assert dialog.form.tag_actions() == [
        {"action": "set", "field": "genre", "value": ["Folk", "Pop"]}
    ]
    dialog.form.resets["genre"].click()
    assert not dialog.form.tag_actions()


def test_single_present_text_and_escape_keeps_a_draft(qtbot, monkeypatch):
    title = "Über den Hügel " * 100
    dialog = TagEditorDialog(
        ((1, Path("song.flac")),),
        Service,
        read_form=lambda progress, cancel: {"title": (title,), "date": ("2001-10-01",)},
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.form.isEnabled())
    edit = dialog.form.inputs["title"]
    assert edit.text() == title and dialog.form.inputs["date"].text() == "2001-10-01"
    edit.setFocus()
    qtbot.keyClick(edit, Qt.Key.Key_Tab)
    assert dialog.form.inputs["artist"].hasFocus()
    edit.setText("Über")
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
    qtbot.keyClick(edit, Qt.Key.Key_Escape)
    assert dialog.isVisible() and edit.text() == "Über"
    dialog.form.resets["title"].click()
    dialog.more.click()
    assert dialog.manual.isVisible() and dialog.action_list.isVisible()
    qtbot.waitUntil(lambda: not dialog.add_action.visibleRegion().isEmpty())


@pytest.mark.parametrize("issue", ["missing", "changed"])
def test_unavailable_song_blocks_before_typing_and_offers_scan(qtbot, tmp_path, issue):
    from beatneat.ui.tag_form import read_selection

    path = tmp_path / "song.mp3"
    if issue == "changed":
        path.write_bytes(b"different")
    record = SimpleNamespace(path=path, size_bytes=1, modified_time_ns=0)
    scans = []
    dialog = TagEditorDialog(
        ((1, path),),
        Service,
        read_form=lambda progress, cancel: read_selection(
            ((1, path),), lambda ids: {1: record}, progress, cancel
        ),
        rescan=lambda: scans.append(1),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.cure.isVisible())
    assert not dialog.form.isEnabled() and not dialog.preview.isEnabled()
    assert path.name in dialog.status.text()
    dialog.cure.click()
    qtbot.waitUntil(lambda: bool(scans))
