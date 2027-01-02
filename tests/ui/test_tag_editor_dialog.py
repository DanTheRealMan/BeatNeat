"""Keyboard-ready tag actions use one exact shared confirmation."""

from pathlib import Path
from typing import Any

import pytest

from beatneat.ui.tag_editor_dialog import TagEditorDialog
from beatneat.ui.tool_server_service import ToolServerService


class _Service:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def derived_writes_allowed(self) -> bool:
        return True

    def call(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        return self.invoke(operation, args)

    def invoke(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, args))
        if operation == "library.tags.inspect":
            return {
                "items": [
                    {
                        "path": "clip.mp3",
                        "musicbrainz": {},
                        "loudness": {"REPLAYGAIN_TRACK_GAIN": ["-3 dB"]},
                        "artwork_count": 1,
                        "ratings_and_plays": [],
                    }
                ],
                "refusals": [],
            }
        if operation == "library.tags.preview":
            return {
                "status": "ready",
                "write_count": 1,
                "confirmation_id": "a" * 64,
                "items": [
                    {
                        "path": "clip.mp3",
                        "changes": [{"field": "date", "before": ["2001"], "after": []}],
                    }
                ],
                "refusals": [],
            }
        if operation == "library.tags.names.preview":
            path = args["tracks"][0]["path"]
            row = {
                "path": path,
                "values": {"title": "Early Light", "album": "Example Album"},
                "sources": {
                    "title": {"kind": "file", "name": Path(path).name, "levels_up": 0},
                    "album": {"kind": "folder", "name": "Example Album", "levels_up": 1},
                },
            }
            exclusions = [{"path": "Unmatched.mp3", "reason": "Does not match the pattern."}]
            if args.get("match_only"):
                return {"status": "matched", "items": [row], "unmatched": exclusions}
            return {
                "status": "ready",
                "selection_count": 2,
                "write_count": 1,
                "confirmation_id": "b" * 64,
                "items": [
                    {**row, "changes": [{"field": "title", "before": [], "after": ["Early Light"]}]}
                ],
                "unmatched": exclusions,
                "refusals": [],
                "unchanged": [],
            }
        return {"status": "written", "written": 1, "operation_id": "undo-from-history"}


def test_explicit_clear_uses_exact_preview_and_confirmation(qtbot) -> None:
    service = _Service()
    specs = []

    def confirm(_dialog, spec):
        specs.append(spec)
        return False

    dialog = TagEditorDialog(
        ((3, Path("clip.mp3")),),
        lambda: service,
        confirm=confirm,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.field.setCurrentIndex(dialog.field.findData("date"))
    dialog.action.setCurrentIndex(dialog.action.findData("clear"))
    dialog.add_action.click()
    dialog.preview.click()
    qtbot.waitUntil(lambda: len(specs) == 1)
    assert service.calls == [
        (
            "library.tags.preview",
            {
                "tracks": [
                    {
                        "inventory_id": 3,
                        "path": "clip.mp3",
                        "actions": [{"action": "set", "field": "date", "value": None}],
                    }
                ]
            },
        )
    ]
    assert specs[0].title == "Apply tag changes to 1 track"
    assert specs[0].rows[0].before == "2001"
    assert specs[0].rows[0].after is None
    assert not dialog.preview.isDefault()


@pytest.mark.parametrize("via_server", (False, True))
def test_confirmed_preview_separately_applies_and_publishes_paths(qtbot, via_server) -> None:
    service = _Service()
    calls = 0

    def factory():
        nonlocal calls
        calls += 1
        return ToolServerService(object(), service) if via_server else service

    dialog = TagEditorDialog(
        ((3, Path("clip.mp3")),),
        factory,
        confirm=lambda *_args: True,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.field.setCurrentIndex(dialog.field.findData("date"))
    dialog.action.setCurrentIndex(dialog.action.findData("clear"))
    dialog.add_action.click()
    with qtbot.waitSignal(dialog.changed) as signal:
        dialog.preview.click()
    assert service.calls[-1] == ("library.tags.apply", {"confirmation_id": "a" * 64})
    assert signal.args == [(Path("clip.mp3"),)]
    assert calls == 1


def test_dedicated_fields_are_read_only_and_keep_their_own_workflow(qtbot) -> None:
    from PySide6.QtWidgets import QPushButton

    service = _Service()
    opened = []
    dialog = TagEditorDialog(
        ((3, Path("clip.mp3")),),
        lambda: service,
        workflows={"loudness": lambda: opened.append("audio leveling")},
    )
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.reference_data.isVisible()
    assert dialog.field.findData("replaygain_track_gain") == -1
    qtbot.waitUntil(dialog.references_button.isEnabled)
    dialog.references_button.click()
    qtbot.waitUntil(lambda: "-3 dB" in dialog.reference_data.toPlainText())
    assert dialog.reference_data.isReadOnly()
    link = dialog.findChild(QPushButton, "tagEditorLoudnessLink")
    assert link is not None
    qtbot.waitUntil(link.isEnabled)  # the page opens it again one turn after the answer
    link.click()
    qtbot.waitUntil(lambda: len(opened) == 1)
    assert opened == ["audio leveling"]
    assert service.calls == [
        ("library.tags.inspect", {"tracks": [{"inventory_id": 3, "path": "clip.mp3"}]})
    ]


def test_custom_field_offers_only_explicit_set_and_clear(qtbot) -> None:
    service = _Service()
    dialog = TagEditorDialog(
        ((3, Path("clip.mp3")),),
        lambda: service,
        custom_fields=("ShelfCode",),
        confirm=lambda *_args: False,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.field.findData("custom:NotAllowed") == -1
    dialog.field.setCurrentIndex(dialog.field.findData("custom:ShelfCode"))
    assert dialog.field.currentText() == "ShelfCode"
    assert {dialog.action.itemData(index) for index in range(dialog.action.count())} == {
        "set",
        "clear",
    }
    dialog.argument.setPlainText("Shelf A")
    dialog.add_action.click()
    dialog.preview.click()
    qtbot.waitUntil(lambda: bool(service.calls))
    assert service.calls[0][1]["tracks"][0]["actions"] == [
        {"action": "set", "field": "custom:ShelfCode", "value": "Shelf A"}
    ]
    dialog.field.setCurrentIndex(dialog.field.findData("title"))
    assert dialog.action.findData("replace") >= 0


@pytest.mark.parametrize("via_server", (False, True))
def test_tags_from_names_show_sources_and_left_out_rows_before_confirming(
    qtbot, via_server
) -> None:
    from PySide6.QtWidgets import QComboBox, QLineEdit, QPlainTextEdit, QPushButton

    service = _Service()
    decisions = []
    dialog = TagEditorDialog(
        (
            (3, Path("Example Album") / "River Band - Early Light.mp3"),
            (4, Path("Unmatched.mp3")),
        ),
        lambda: ToolServerService(object(), service) if via_server else service,
        confirm=lambda _dialog, spec: decisions.append(spec) or False,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.findChild(QPushButton, "tagEditorNamesButton").click()
    preset = dialog.findChild(QComboBox, "tagEditorNamePreset")
    file_pattern = dialog.findChild(QLineEdit, "tagEditorFilePattern")
    assert preset.currentText() == "Artist - Title"
    assert file_pattern.text() == "{artist} - {title}"
    draft = dialog.findChild(QPlainTextEdit, "tagEditorNameMatches")
    qtbot.waitUntil(lambda: "Example Album" in draft.toPlainText())
    assert "Unmatched.mp3" in draft.toPlainText()
    assert all(
        op == "library.tags.names.preview" and args["match_only"] for op, args in service.calls
    )
    assert decisions == []

    dialog.preview.click()
    qtbot.waitUntil(lambda: dialog.apply_button.isEnabled())
    assert decisions == []
    assert dialog.page_rows.text_for_paint(0, 4) == "File · River Band - Early Light.mp3"
    dialog.page_kind.setCurrentIndex(dialog.page_kind.findData("left_out"))
    assert dialog.page_rows.text_for_paint(0, 0) == "Unmatched.mp3"
    assert "pattern" in dialog.page_rows.text_for_paint(0, 1)
    dialog.apply_button.click()
    assert len(decisions) == 1
    assert all(operation != "library.tags.apply" for operation, _ in service.calls)

    preset.setCurrentIndex(preset.findData("custom"))
    fields = dialog.name_patterns.fields
    assert fields.findText("BPM") >= 0
    assert fields.itemData(fields.findText("Track number")) == "tracknumber"
    assert fields.itemData(fields.findText("Album artist")) == "albumartist"
    file_pattern.setText("{title}")
    assert not dialog.apply_button.isEnabled()


def test_tag_editor_preview_pager_remembers_its_size(qtbot: Any, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QComboBox, QToolButton

    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    tracks = tuple((i, tmp_path / f"Song {i:03}.flac") for i in range(60))

    def build() -> TagEditorDialog:
        dialog = TagEditorDialog(
            tracks,
            lambda: pytest.fail("A small preview uses the prepared draft"),
            session_factory=factory,
        )
        qtbot.addWidget(dialog)
        dialog.show()
        dialog._batch = {
            "items": [
                {
                    "path": str(path),
                    "changes": [{"field": "title", "before": ["Old"], "after": ["New"]}],
                }
                for _, path in tracks
            ],
        }
        dialog.preview_box.show()
        dialog._load_page(0)
        return dialog

    dialog = build()
    picker = dialog.pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(25))
    assert dialog.page_rows.rowCount() == 25
    dialog.pager.findChild(QToolButton, "pageControlsLast").click()
    assert dialog.page_rows.rowCount() == 10
    assert dialog.page_label.text() == "Tracks 51 to 60 of 60"
    dialog.close()

    reopened = build()
    assert reopened.page_rows.rowCount() == 25
    assert reopened.pager.findChild(QComboBox).currentData() == 25
