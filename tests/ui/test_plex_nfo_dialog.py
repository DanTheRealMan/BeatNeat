from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from beatneat.domain.plex_music_nfo import PLEX_NFO_SUPPORT_NOTE
from beatneat.ui.plex_nfo_dialog import PlexNfoDialog
from beatneat.ui.plex_sidecars_tool import PlexSidecarsTool
from beatneat.ui.tool_run import STEP_PREVIEW, STEP_REVIEW, ToolRunPage
from beatneat.ui.write_confirmation import StructuredWriteDialog


def test_shared_sidecar_page_keeps_review_and_write_authority_separate(qtbot: QtBot) -> None:
    sidecar = Path("Library") / "Artist" / "Album" / "album.nfo"
    path = sidecar.with_name("Track.mp3")
    calls: list[tuple[str, dict[str, Any]]] = []
    confirmed: list[str] = []
    can_write = False

    class Service:
        def derived_writes_allowed(self) -> bool:
            return can_write

        def invoke(self, name: str, values: dict[str, Any]) -> dict[str, Any]:
            calls.append((name, values))
            if name in {"plex.nfo.audit", "plex.nfo.preview"}:
                return {
                    "path": str(sidecar),
                    "action": "create",
                    "existing": None,
                    "scope_track_count": 1,
                    "xml": "<album><title>Sea &amp; Sky</title></album>",
                    **({"confirmation_id": "a" * 32} if name == "plex.nfo.preview" else {}),
                }
            if name == "plex.nfo.execute":
                return {"status": "committed", "operation_id": "b" * 32, "path": str(sidecar)}
            return {"status": "undone"}

    def confirm(_page: Any, spec: Any) -> bool:
        assert spec.scope == str(sidecar)
        confirmed.append(spec.title)
        return True

    page = ToolRunPage(Service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_tool(PlexSidecarsTool(path, lambda: None), last_audit=None)
    page.audit()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.current_step() == STEP_REVIEW
    assert calls == [("plex.nfo.audit", {"path": str(path), "kind": "album"})]

    page.preview()
    qtbot.waitUntil(lambda: not page.busy)
    assert "when this window can write" in page.message_label.text()
    assert len(calls) == 1

    can_write = True
    page.preview()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.current_step() == STEP_PREVIEW
    assert [name for name, _ in calls] == ["plex.nfo.audit", "plex.nfo.preview"]
    page.apply()
    qtbot.waitUntil(lambda: not page.busy)
    assert ("plex.nfo.execute", {"confirmation_id": "a" * 32}) in calls
    page.undo()
    qtbot.waitUntil(lambda: not page.busy)
    assert ("plex.nfo.undo", {"operation_id": "b" * 32}) in calls
    assert confirmed == ["Write sidecar", "Undo sidecar write"]


def test_matching_sidecar_audit_has_nothing_to_preview(qtbot: QtBot) -> None:
    class Service:
        def invoke(self, name: str, _values: dict[str, Any]) -> dict[str, Any]:
            assert name == "plex.nfo.audit"
            return {
                "path": "album.nfo",
                "action": "unchanged",
                "scope_track_count": 3,
                "xml": "<album><title>Sea &amp; Sky</title></album>",
            }

    page = ToolRunPage(Service)
    qtbot.addWidget(page)
    page.open_tool(PlexSidecarsTool(Path("01 Example.mp3"), lambda: None), last_audit=None)
    page.audit()
    qtbot.waitUntil(lambda: not page.busy)
    assert page.current_step() == STEP_REVIEW
    assert "up to date" in page.headline_label.text()
    assert "3 scanned tracks" in page.note_label.text()
    assert not page.preview_button.isEnabled()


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
