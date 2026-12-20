"""Review local playlist lines inside the existing Plex playlists tool."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QFileDialog

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog


def _tool(qtbot, *, same_name=False):
    calls = []
    confirmations = []
    changes = []
    allowed = False

    def invoke(operation, args):
        calls.append((operation, args))
        if operation.endswith(".list"):
            return {"recipes": [], "targets": [], "changes": list(changes)}
        assert operation.startswith("plex.playlists.m3u.")
        if operation.endswith(".preview"):
            nonlocal allowed
            if not args.get("preview_id"):
                allowed = args.get("allow_missing", False)
            ready = allowed
            offset = args.get("offset", 0)
            skipped = args.get("skipped_only", False)
            entries = [
                {
                    "line": i + 2,
                    "path": f"Song {i}.mp3",
                    "position": i + 1 if i not in (2, 100) else None,
                    "method": "relative",
                    "outcome": {2: "missing", 100: "repeat"}.get(i, "matched"),
                    "reason": "",
                    "first_line": 2 if i == 100 else None,
                }
                for i in range(101)
                if not skipped or i in (2, 100)
            ]
            return {
                "status": "ready" if ready else "blocked",
                "name": "Moonlight",
                "encoding": "utf-8",
                "total": len(entries),
                "first_skipped": 2,
                "skipped_only": skipped,
                "missing": 1,
                "tracks": 99,
                "repeats": 1,
                "offset": offset,
                "limit": 100,
                "preview_id": "preview",
                "confirmation_id": "approved" if ready else None,
                "allow_missing": bool(ready),
                "reason": "" if ready else "Some songs did not match.",
                "path": "Moonlight.m3u8",
                "entries": entries[offset : offset + 100],
            }
        if operation.endswith(".execute"):
            changes.append(
                {"state": "EDITED", "id": "new", "started": {"source": "m3u", "title": "Moonlight"}}
            )
            return {"status": "applied", "change_id": "new", "tracks": 99, "same_name": same_name}
        assert operation.endswith(".undo")
        if args.get("mode") == "preview_keep":
            return {
                "status": "confirm_keep",
                "change_id": args["change_id"],
                "confirmation_id": "keep-this-only",
            }
        changes.clear()
        if args.get("mode") == "keep":
            return {"status": "kept", "change_id": args["change_id"]}
        return {"status": "undone", "change_id": "new"}

    service = SimpleNamespace(
        invoke=invoke, operation_runs=SimpleNamespace(background=False, stop=lambda: None)
    )
    dialog = PlexPlaylistsDialog(
        lambda: service, confirm=lambda _, spec: confirmations.append(spec) is None
    )
    qtbot.addWidget(dialog)
    dialog.resize(820, 550)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.available)
    assert dialog.source.findData("m3u") >= 0
    return dialog, calls, confirmations


def test_keep_only_offered_for_unfinished_changes_and_requires_confirmation(qtbot):
    dialog, calls, confirmations = _tool(qtbot)
    assert dialog.keep_button.isHidden()
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    dialog.changes.addItem(
        "Evening drive at sunset " * 5,
        {
            "id": "part",
            "state": "EDIT_STEP",
            "recovery": ["undo", "keep"],
            "started": {"title": "Evening", "source": "m3u"},
        },
    )
    dialog.changes.setCurrentIndex(0)
    assert dialog.keep_button.text() == "Keep the list and close this change"
    assert dialog.keep_button.isVisible()
    dialog.resize(790, 520)
    qtbot.wait(50)
    assert dialog.width() <= 790
    dialog.keep_button.click()
    qtbot.waitUntil(lambda: any(a.get("mode") == "keep" for _, a in calls))
    assert confirmations[-1].summary == (
        "BeatNeat stops tracking this unfinished change. The playlist stays in Plex as it is now. "
        "You can't undo it here afterwards."
    )
    assert confirmations[-1].show_details and confirmations[-1].steps
    undo = [a for op, a in calls if op.endswith(".undo")]
    assert undo == [
        {"change_id": "part", "mode": "preview_keep"},
        {"change_id": "part", "mode": "keep", "confirmation_id": "keep-this-only"},
    ]
    qtbot.waitUntil(lambda: dialog.available and dialog.keep_button.isHidden())
    assert "stays in Plex" in dialog.status.text()


def test_m3u_passes_unicode_name_and_explains_ambiguous_matches(qtbot, tmp_path):
    dialog, *_ = _tool(qtbot)
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    panel = dialog.m3u
    panel.choose(tmp_path / "Moonlight.m3u8")
    name = "\u3000A\u200dB\u00a0"
    panel.name.setText(name)
    assert panel.arguments(-1)["name"] == name
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: panel.table.rowCount() == 100)
    report = dict(panel._report)
    report["entries"][2]["outcome"] = "ambiguous"
    panel.show_preview(report)
    assert panel.table.item(2, 3).text() == "More than one song fits"


def test_opening_the_existing_recipe_editor_builds_no_m3u_widgets(qtbot):
    from beatneat.ui.m3u_playlist_panel import M3uPanel

    dialog, *_ = _tool(qtbot)
    assert not dialog.findChildren(M3uPanel)
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    assert dialog.findChildren(M3uPanel) == [dialog.m3u]
    dialog.source.setCurrentIndex(0)
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    assert dialog.findChildren(M3uPanel) == [dialog.m3u]


def test_preview_choices_pages_and_undo_reuse_existing_plex_page(qtbot, tmp_path, monkeypatch):
    from threading import get_ident

    from beatneat.ui import plex_playlists_dialog

    formatted = []
    original = plex_playlists_dialog.m3u_confirmation

    def observe(*args):
        formatted.append(get_ident())
        return original(*args)

    monkeypatch.setattr(plex_playlists_dialog, "m3u_confirmation", observe)
    dialog, calls, confirmations = _tool(qtbot)
    source = tmp_path / "Moonlight.m3u8"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    panel = dialog.m3u
    assert not dialog.save_button.isVisible() and not dialog.target.isVisible()
    panel.browse.click()
    assert panel.name.text() == "Moonlight"
    assert dialog.preview_button.isEnabled()
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: panel.table.rowCount() == 100)
    assert not dialog.apply_button.isEnabled()
    assert panel.table.item(0, 0).text() == "2"
    assert "UTF-8" in panel.summary.text() or "UTF-8" in panel.details.text()
    panel.only_matches.click()
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    assert calls[-1][1]["allow_missing"] is True
    panel.next_button.click()
    qtbot.waitUntil(lambda: panel.table.rowCount() == 1)
    assert calls[-1][1]["offset"] == 100 and calls[-1][1]["preview_id"] == "preview"
    assert not confirmations
    dialog.apply_button.click()
    qtbot.waitUntil(dialog.undo_button.isEnabled)
    assert len(confirmations) == 1 and "Moonlight" in confirmations[0].summary
    assert len(formatted) == 1 and formatted[0] != get_ident()
    assert ("plex.playlists.m3u.execute", {"confirmation_id": "approved"}) in calls
    dialog.undo_button.click()
    qtbot.waitUntil(lambda: ("plex.playlists.m3u.undo", {"change_id": "new"}) in calls)
    assert len(confirmations) == 2
    qtbot.waitUntil(lambda: dialog.available)


def test_m3u_done_explains_a_duplicate_name_found_after_creation(qtbot, tmp_path):
    dialog, *_ = _tool(qtbot, same_name=True)
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    dialog.m3u.choose(tmp_path / "Moonlight.m3u8")
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.m3u.table.rowCount() == 100)
    dialog.m3u.only_matches.click()
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    dialog.apply_button.click()
    qtbot.waitUntil(dialog.undo_button.isEnabled)
    assert "another playlist with the same name" in dialog.status.text()
    assert "Moonlight" in dialog.status.text()


def test_drop_only_one_local_playlist_file_and_invalidate_on_edit(qtbot, tmp_path):
    dialog, calls, _ = _tool(qtbot)
    mime = QMimeData()
    local = QUrl.fromLocalFile(str(tmp_path / "Moonlight.m3u8"))
    for urls in [[local, local], [QUrl.fromLocalFile(str(Path("ignored.mp3")))]]:
        mime.setUrls(urls)
        event = QDragEnterEvent(
            QPoint(),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        dialog.dragEnterEvent(event)
        assert not event.isAccepted()
    mime.setUrls([local])
    drop = QDropEvent(
        QPointF(),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    dialog.dropEvent(drop)
    assert drop.isAccepted() and dialog.source.currentData() == "m3u"
    assert dialog.m3u.name.text() == "Moonlight"
    assert not any(op.endswith("execute") for op, _ in calls)
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.m3u.only_matches.isVisible())
    dialog.m3u.only_matches.click()
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    dialog.m3u.name.setText("New title")
    assert not dialog.apply_button.isEnabled() and dialog.m3u.table.rowCount() == 0
    dialog.source.setCurrentIndex(0)
    assert dialog.target.isVisible() and dialog.save_button.isVisible()


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_m3u_tool_uses_the_open_dialog_language(language, qtbot, tmp_path):
    with using_catalog(load_catalog(language)):
        dialog, _calls, _ = _tool(qtbot)
        dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
        assert dialog.source.currentText() != "From M3U file"
        assert dialog.m3u.name.accessibleName()
        dialog.m3u.choose(tmp_path / "Moonlight.m3u8")
        dialog.preview_button.click()
        qtbot.waitUntil(lambda: dialog.m3u.only_matches.isVisible())
        assert dialog.m3u.only_matches.text()
        assert dialog.m3u.table.horizontalHeaderItem(0).text() != "Line"


def test_m3u_preview_uses_the_height_and_confirmation_names_the_change(qtbot, tmp_path):
    dialog, _calls, confirmations = _tool(qtbot)
    dialog.resize(1140, 750)
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    dialog.m3u.choose(tmp_path / "Moonlight.m3u8")
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.m3u.table.rowCount() == 100)
    qtbot.waitUntil(lambda: dialog.m3u.only_matches.isVisible())
    assert dialog.m3u.table.height() >= dialog.height() // 2
    bar = dialog._editor_scroll.verticalScrollBar()
    assert not bar.isVisible()
    assert dialog._editor_scroll.viewport().width() == dialog.editor.width()
    table = dialog.m3u.table
    assert (
        table.columnWidth(3) >= table.fontMetrics().horizontalAdvance("Found at its new place") + 60
    )
    dialog.m3u.only_matches.click()
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    dialog.apply_button.click()
    qtbot.waitUntil(dialog.undo_button.isEnabled)
    assert not confirmations[0].rows
    assert "99 songs" in confirmations[0].summary
    assert "Song 2.mp3" in confirmations[0].extra_details
    assert "Song 100.mp3" in confirmations[0].extra_details
    assert "Kept line 2" in confirmations[0].extra_details
    assert "Moonlight” is in Plex now" in dialog.status.text()
    dialog.undo_button.click()
    qtbot.waitUntil(lambda: dialog.available)
    assert confirmations[1].rows and "Moonlight" in str(confirmations[1].rows)


def test_m3u_help_explains_omissions_and_undo(qtbot):
    from beatneat.ui.help_topics import help_topic

    dialog, _calls, _confirmations = _tool(qtbot)
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    assert not dialog.m3u.advice.isVisible()
    dialog.m3u.help_button.click()
    assert dialog.m3u.advice.isVisible()
    assert "10,000" in dialog.m3u.advice.text()
    assert "Undo" in dialog.m3u.advice.text()
    assert "Keep the list and close this change" in dialog.m3u.advice.text()
    assert "Keep the list" in help_topic("plex").intro
    assert "M3U" in help_topic("plex").intro


def test_first_skip_selected_plain_words_filters_and_visible_reason(qtbot, tmp_path):
    dialog, calls, _ = _tool(qtbot)
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    panel = dialog.m3u
    panel.choose(tmp_path / "Moonlight.m3u8")
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: panel.table.rowCount() == 100)
    assert panel.table.currentRow() == 2
    assert panel.table.item(0, 3).text() == "Found"
    assert not panel.table.wordWrap()
    assert panel.table.item(0, 2).toolTip() == "Song 0.mp3"
    assert panel.summary.text() == "99 found in Plex · 1 not found · 1 repeat left out"
    assert panel.only_matches.text() == "Create it with the 99 songs that were found"
    assert dialog.create_reason.text() == "Tick the box to go on without the 2 skipped lines."
    assert dialog.create_reason.isVisible() and dialog.create_reason.text()
    assert dialog.create_reason.text() == dialog.apply_button.toolTip()
    assert panel.skipped.text() == "Show only skipped lines (2)"
    panel.skipped.click()
    qtbot.waitUntil(lambda: panel.table.rowCount() == 2)
    assert calls[-1][1]["skipped_only"] is True and not dialog.apply_button.isEnabled()
    assert panel.table.item(1, 3).text() == "Repeat"
    panel.skipped.click()
    qtbot.waitUntil(lambda: panel.table.rowCount() == 100)
    panel.table.setCurrentCell(0, 0)
    assert "Relative path" in panel.detail.text()
    panel.only_matches.click()
    qtbot.waitUntil(dialog.apply_button.isEnabled)
    assert not dialog.create_reason.isVisible()
    assert dialog.apply_button.property("kind") == "primary"
    assert dialog.preview_button.property("kind") != "primary"
    panel.name.setText("Edited")
    assert dialog.preview_button.property("kind") == "primary"
    assert dialog.apply_button.property("kind") != "primary"


def test_resolution_and_name_conflict_guide_the_next_step(qtbot):
    dialog, *_ = _tool(qtbot)
    dialog.resize(800, 550)
    dialog.source.setCurrentIndex(dialog.source.findData("m3u"))
    panel = dialog.m3u
    table = panel.table
    qtbot.waitUntil(lambda: table.isVisible())
    assert table.isColumnHidden(1)
    qtbot.waitUntil(lambda: 2 * table.columnWidth(2) >= table.viewport().width())
    report = dict(
        name="Moonlight",
        suggested_name="Moonlight (2)",
        tracks=1,
        missing=0,
        repeats=0,
        entries=[dict(line=1, path="West.mp3", method="relative", outcome="matched", position=1)],
        encoding="utf-8",
        offset=0,
        limit=100,
        total=1,
        allow_missing=False,
        confirmation_id=None,
    )
    dialog._preview = report
    panel.show_preview(report)
    dialog._controls()
    assert not panel.details.isVisible() and not panel.skipped.isVisible()
    assert dialog.create_reason.text() == "Choose a name that is free."
    assert dialog.create_reason.text() == dialog.apply_button.toolTip()
    dialog.resize(1140, 750)
    assert not table.isColumnHidden(1)
    panel.suggest.click()
    assert panel.name.text() == "Moonlight (2)" and not dialog.create_reason.isVisible()


def test_no_changes_table_and_all_skipped_lines_are_visible_in_confirmation(qtbot):
    from beatneat.ui.m3u_playlist_panel import m3u_confirmation
    from beatneat.ui.write_confirmation import StructuredWriteDialog

    rows = [
        {"line": i + 1, "path": f"Song {i}", "outcome": "missing", "position": None}
        for i in range(250)
    ]
    for left_out in ([], rows):
        spec = m3u_confirmation(
            dict(
                name="Moonlight", path="Moonlight.m3u8", tracks=1, missing=len(left_out), repeats=0
            ),
            left_out,
        )
        assert spec.eyebrow == "Creates a Plex playlist"
        assert "with 1 song." in spec.summary
        dialog = StructuredWriteDialog(spec)
        qtbot.addWidget(dialog)
        dialog.show()
        assert not dialog.panel.table.isVisible()
        if left_out:
            details = dialog.panel.extra_details
            assert details.isVisible() and details.isReadOnly()
            assert len(details.toPlainText().splitlines()) == 250
            assert "Song 249" in details.toPlainText()
        else:
            assert "No lines were left out" in spec.summary
        dialog.reject()


def test_stale_or_incomplete_skipped_page_cannot_reach_confirmation():
    from beatneat.ui.m3u_playlist_panel import skipped_lines

    preview = {
        "preview_id": "chosen",
        "confirmation_id": "authorised",
        "missing": 250,
        "repeats": 0,
    }
    expected = [dict(line=i, position=None) for i in range(1, 251)]

    def invoke(_operation, args):
        offset = args["offset"]
        return {
            **preview,
            "total": 250,
            "offset": offset,
            "entries": expected[offset : offset + 100],
        }

    assert skipped_lines(SimpleNamespace(invoke=invoke), preview) == expected
    with pytest.raises(ValueError):
        skipped_lines(SimpleNamespace(invoke=invoke), preview, is_cancelled=lambda: True)
    for bad in ({"entries": []}, {"offset": 10}, {"confirmation_id": "earlier"}, {"total": 249}):
        with pytest.raises(ValueError):
            skipped_lines(
                SimpleNamespace(invoke=lambda *args, bad=bad: {**invoke(*args), **bad}), preview
            )
