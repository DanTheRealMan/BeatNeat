from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from beatneat.domain.plex_music_nfo import PLEX_NFO_SUPPORT_NOTE
from beatneat.ui.plex_nfo_dialog import PlexNfoDialog
from beatneat.ui.write_confirmation import StructuredWriteDialog


def test_dialog_requires_fresh_review_and_exposes_the_plex_check(qtbot: QtBot) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    sidecar = Path("Library") / "Artist" / "Album" / "album.nfo"

    class Service:
        def invoke(self, name: str, values: dict[str, Any]) -> dict[str, Any]:
            calls.append((name, values))
            if name == "plex.nfo.preview":
                return {
                    "status": "ready",
                    "confirmation_id": "a" * 32,
                    "path": str(sidecar),
                    "plex_support": PLEX_NFO_SUPPORT_NOTE,
                    "action": "create",
                    "existing": None,
                    "scope_track_count": 1,
                    "xml": "<album><title>Sea &amp; Sky</title></album>",
                }
            if name == "plex.nfo.execute":
                return {"status": "committed", "operation_id": "b" * 32, "path": str(sidecar)}
            if name == "plex.nfo.check":
                return {
                    "status": "checked",
                    "fields": [
                        {
                            "field": "title",
                            "written": "Sea & Sky",
                            "observed": "Sea & Sky",
                            "status": "matched",
                        }
                    ],
                    "interpretation": "A matching value can also come from another source.",
                }
            return {"status": "undone", "operation_id": "b" * 32}

    dialog = PlexNfoDialog(Service, sidecar.with_suffix(".mp3"))
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.write_button.isEnabled()
    assert dialog.compatibility.text() == PLEX_NFO_SUPPORT_NOTE

    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.write_button.isEnabled)
    assert dialog.details.toPlainText() == "Album title: Sea & Sky"
    assert dialog.write_button.property("kind") == "write"
    dialog.replace_checkbox.setChecked(True)
    assert not dialog.write_button.isEnabled()
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.write_button.isEnabled)
    seen: list[StructuredWriteDialog] = []

    def answer(*, accept: bool, undo: bool = False) -> None:
        prompt = QApplication.activeModalWidget()
        if isinstance(prompt, StructuredWriteDialog):
            seen.append(prompt)
            if undo:
                try:
                    assert prompt.spec.scope == str(sidecar)
                    assert prompt.panel.confirm_button.text() == "Undo sidecar write"
                    assert prompt.panel.confirm_button.property("kind") == "write"
                finally:
                    (prompt.panel.confirm_button if accept else prompt.panel.cancel_button).click()
                return
            assert prompt.spec.scope == str(sidecar)
            assert [(row.field, row.after) for row in prompt.spec.rows] == [
                ("Album title", "Sea & Sky")
            ]
            assert prompt.panel.confirm_button.property("kind") == "write"
            assert prompt.panel.more_button is not None
            assert prompt.panel.extra_details is not None
            assert not prompt.panel.extra_details.isVisible()
            prompt.panel.more_button.click()
            assert (
                prompt.panel.extra_details.toPlainText()
                == "<album><title>Sea &amp; Sky</title></album>"
            )
            assert prompt.panel.extra_details.isVisible()
            (prompt.panel.confirm_button if accept else prompt.panel.cancel_button).click()

    QTimer.singleShot(0, lambda: answer(accept=False))
    qtbot.mouseClick(dialog.write_button, Qt.MouseButton.LeftButton)
    assert len(seen) == 1
    assert [operation for operation, _ in calls] == ["plex.nfo.preview", "plex.nfo.preview"]
    QTimer.singleShot(0, lambda: answer(accept=True))
    qtbot.mouseClick(dialog.write_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.check_button.isEnabled)
    assert len(seen) == 2
    assert calls[-1] == ("plex.nfo.execute", {"confirmation_id": "a" * 32})
    qtbot.mouseClick(dialog.check_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "Matched" in dialog.details.toPlainText())
    assert "Album title" in dialog.details.toPlainText()
    assert calls[-1] == ("plex.nfo.check", {"operation_id": "b" * 32})
    QTimer.singleShot(0, lambda: answer(accept=False, undo=True))
    qtbot.mouseClick(dialog.undo_button, Qt.MouseButton.LeftButton)
    assert len(seen) == 3
    assert calls[-1] == ("plex.nfo.check", {"operation_id": "b" * 32})
    QTimer.singleShot(0, lambda: answer(accept=True, undo=True))
    qtbot.mouseClick(dialog.undo_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    assert len(seen) == 4
    assert calls[-1] == ("plex.nfo.undo", {"operation_id": "b" * 32})


def test_activity_receipt_can_check_plex_after_the_original_dialog_closed(qtbot: QtBot) -> None:
    operations: list[tuple[str, dict[str, Any]]] = []

    class Service:
        def invoke(self, name: str, values: dict[str, Any]) -> dict[str, Any]:
            operations.append((name, values))
            return {
                "status": "unavailable",
                "fields": [
                    {
                        "field": "sortname",
                        "written": "Waves, The",
                        "observed": None,
                        "status": "unavailable",
                    }
                ],
                "message": "Plex did not return the exact artist.",
            }

    dialog = PlexNfoDialog(Service, Path("Artist") / "artist.nfo", operation_id="c" * 32)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.preview_button.isVisible()
    assert not dialog.write_button.isVisible()
    qtbot.mouseClick(dialog.check_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "Artist sort name" in dialog.details.toPlainText())
    assert "Unavailable" in dialog.details.toPlainText()
    assert operations == [("plex.nfo.check", {"operation_id": "c" * 32})]
