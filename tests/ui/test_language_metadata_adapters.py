"""The catalog changes presentation only, even when an artist looks like a command."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QComboBox
from pytestqt.qtbot import QtBot

from beatneat.application.missing_albums import missing_albums_csv
from beatneat.automation.rolled_back_approval_operations import LEFT_OUT_REASONS
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.missing_albums_tool import EXPORT_CSV, USE_ARTIST, MissingAlbumsTool, parse_years
from beatneat.ui.rolled_back_approvals_tool import RolledBackApprovalsTool
from beatneat.ui.tool_run import ToolRunPage

pytestmark = pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])


def test_metadata_controls_keep_filter_values_and_action_keys(qtbot: QtBot, language: str) -> None:
    with using_catalog(load_catalog(language)):
        page = ToolRunPage(object)
        qtbot.addWidget(page)
        # Missing albums and Give back lost approvals have the redesigned page:
        # ``test_v099a_tool_seams.py`` checks its texts.
        for tool in (BackupCompareTool(),):
            page.open_tool(tool, last_audit=None)
            assert page.description_label.text() != tool.description
            assert page.table.horizontalHeaderItem(len(tool.columns) + 1).text() != tool.why_column
            for spec in tool.filters:
                control = page._filter_widgets[spec.key]
                assert control.toolTip() != spec.tooltip
                if isinstance(control, QComboBox):
                    for index, (label, value) in enumerate(spec.choices):
                        control.setCurrentIndex(index)
                        assert page.filter_value(spec.key) == value
                        assert control.currentText() != label
                else:
                    assert control.placeholderText() != spec.placeholder
            for spec in getattr(tool, "options", ()):
                box = page.option_checkbox(spec.key)
                assert box.text() != spec.label
                assert page.option(spec.key) == spec.default
            commands = [a for a in page.more_menu.actions() if not a.isSeparator()]
            for action, spec in zip(commands, getattr(tool, "actions", ()), strict=True):
                assert action.text() != spec.label
                assert action.property("toolActionKey") == spec.key
        assert RolledBackApprovalsTool().apply_label(2) == words.LOST_APPROVALS_APPLY(n=2)
        assert page.undo_button.text() != "Undo…"


def test_missing_albums_keeps_choices_data_and_export_bytes(tmp_path: Path, language: str) -> None:
    target = tmp_path / "Artist {name}.csv"
    tool = MissingAlbumsTool(lambda _name: target)
    artist = "Use this artist"
    query = {"artist": artist, "types": "ep", "releases": "official", "owned": True}
    candidate = {"name": artist, "musicbrainz_id": "art-{id}", "disambiguation": "Missing"}
    album = {
        "title": "=Été {album}",
        "release_type": "ep",
        "release_group_id": "release-1",
        "musicbrainz_url": "release-{link}",
        "in_library": False,
        "same_title_albums": ["Artist"],
    }
    service = SimpleNamespace(
        missing_albums_report=Mock(
            side_effect=[
                {"status": "choose_artist", "artist": {"name": artist}, "candidates": [candidate]},
                {"status": "stopped", "artist": {"name": artist}},
                {"status": "complete", "artist": {"name": artist}, "albums": [album]},
            ]
        )
    )
    with using_catalog(load_catalog(language)):
        result = tool.audit(service, Mock(), bool, query=query)
        [row] = result.rows
        # 0.9.9: the redesigned page has its rows and heading in the reader's language; the names
        # and the saved record stay as they are.
        assert artist in tool.found_text(result.found)
        assert result.headline == f"Choose which MusicBrainz artist is {artist}"
        cells, _why, _tip = row.text_for_display()
        assert cells[0] == f"{artist} · Missing" and cells[1] != "Artist"
        choice = tool.run_action(service, USE_ARTIST, [row], query)
        assert choice.reaudit and f"{artist} · Missing" in choice.message
        tool.audit(service, Mock(), bool, query=query)
        assert tool.prepare_action(EXPORT_CSV, ())
        refusal = tool.run_action(service, EXPORT_CSV, [row], query)
        assert not target.exists() and not refusal.message.startswith("Not exported:")
        report = tool.audit(service, Mock(), bool, offset=1, query={"artist": "Changed"})
        arguments = service.missing_albums_report.call_args.kwargs
        assert arguments["artist_id"] == "art-{id}" and arguments["artist"] == artist
        assert arguments["types"] == ["ep"] and arguments["official_only"] is True
        assert report.headline == f"1 release group missing for {artist}"
        [row] = report.rows
        cells, why, tooltip = row.text_for_display()
        assert cells[0] == album["title"] and cells[2] != "Undated"
        assert "Artist" in why and not why.startswith("Your album")
        assert tooltip == album["musicbrainz_url"]
        assert tool.prepare_action(EXPORT_CSV, ())
        export = tool.run_action(service, EXPORT_CSV, report.rows, query)
        assert str(target) in export.message and export.lines == (str(target),)
        assert target.read_bytes() == missing_albums_csv(artist, [album]).encode("utf-8-sig")


def test_invalid_years_keep_support_text(qtbot: QtBot, language: str) -> None:
    with using_catalog(load_catalog(language)):
        page = ToolRunPage(object)
        qtbot.addWidget(page)
        page.open_tool(MissingAlbumsTool(), last_audit=None)
        with pytest.raises(ValueError, match="Years: write a year") as error:
            parse_years("never")
        detail = str(error.value)
        page._on_failed("audit", detail)
        assert detail in page.log.toPlainText() and detail not in page.message_label.text()
        page._on_failed("audit", "Artist")
        assert "Artist" in page.message_label.text()


def test_give_back_keeps_original_records_and_undo(language: str) -> None:
    tool = RolledBackApprovalsTool()
    path = "Artist/{date}/Missing.mp3"
    item = {
        "record_id": 42,
        "path": path,
        "artist": "Artist",
        "approved": {"title": "State", "artist": "Approval", "date": "1999"},
        "reason_text": "Journal detail {value}",
    }
    left = {
        "record_id": 99,
        "path": "other.mp3",
        "reason": "file_changed",
        "reason_text": LEFT_OUT_REASONS["file_changed"],
    }
    record = {"items": [item], "left_out": [left], "confirmation_id": "scope-{1}"}
    summary = (
        "1 approval given back: it is in Review's Approved queue, ready to write. "
        "No file was written."
    )
    service = SimpleNamespace(
        preview_rolled_back_approvals=Mock(return_value=record),
        execute_rolled_back_approvals=Mock(
            return_value={
                "restored": [item],
                "undo": True,
                "run_id": "undo-{2}",
                "message": summary,
            }
        ),
    )
    original = tool.audit(service, Mock(), bool)
    preview = tool.preview(service, original.rows)
    with using_catalog(load_catalog(language)):
        result = tool.audit(service, Mock(), bool)
        assert result.headline == original.headline and result.counts == original.counts
        row, blocked = result.rows
        assert row.selectable and not blocked.selectable
        assert (row.key, row.payload) == (original.rows[0].key, original.rows[0].payload)
        assert row.cells[0] == "Artist" and row.tooltip == path
        assert row.cells[1] == "State · Approval"  # the approval's own values
        assert tool.why(blocked).text != LEFT_OUT_REASONS["file_changed"]
        plan = tool.preview(service, result.rows)
        assert plan.spec and preview.spec and plan.spec.title != preview.spec.title
        assert plan.spec.title == plan.spec.confirm_label and plan.spec.steps != preview.spec.steps
        assert "State · Approval (1999)" in plan.spec.rows[0].after
        assert plan.spec.rows[0].tooltip == path
        progress = Mock()
        applied = tool.apply(service, plan, progress)
        service.execute_rolled_back_approvals.assert_called_once_with(
            record_ids=[42], confirmation_id="scope-{1}", progress=progress
        )
        assert applied.undo_operation_id == "undo-{2}"
        assert applied.message == words.LOST_APPROVALS_DONE(n=1)
        assert applied.lines == (f"Approved again: {path}",)
        undo = tool.undo_spec(applied)
        assert undo.title == undo.confirm_label and undo.title != "Undo 1 approval"
        service.preview_rolled_back_approvals.return_value = {
            "left_out": [{**left, "reason_text": left["reason_text"] + " Journal {key}"}]
        }
        refused = tool.preview(service, result.rows)
        assert refused.spec is None and refused.message.endswith(
            left["reason_text"] + " Journal {key}"
        )


def test_backup_comparison_keeps_recovery_scope_and_refusals(language: str) -> None:
    tool = BackupCompareTool()
    path = "Album/Artist {title}.mp3"
    item = {
        "library_path": path,
        "mirror_path": "copy/{path}",
        "class": "unexpected",
        "kind": "missing",
        "removal": {"id": "raw"},
        "recovery": "present",
        "restore_operation_id": "removal-{1}",
        "note": "External note {key}",
    }
    refused = {"path": "Album/Other.mp3", "message": "Evidence {field}"}
    service = SimpleNamespace(
        backup_compare_audit=Mock(
            return_value={
                "rows": [item, {**item, "index": 1, "class": "removed_by_app"}],
                "listed": 2,
            }
        ),
        preview_recovery_restore=Mock(
            return_value={
                "restorable": [{"path": path}, {"path": "Companion.mp3", "companion": True}],
                "refused": [refused],
                "album_companion_count": 1,
                "confirmation_id": "scope-{2}",
            }
        ),
        execute_recovery_restore=Mock(
            return_value={"restored": [{"path": path}], "failed": [refused, {"path": "a.mp3"}]}
        ),
    )
    original = tool.audit(service, Mock(), bool)
    preview = tool.preview(service, original.rows)
    with using_catalog(load_catalog(language)):
        result = tool.audit(service, Mock(), bool)
        assert result == original
        assert result.display_summary and result.display_summary()[0] != result.headline
        row, optional = result.rows
        assert row.selectable and not row.needs_choice and optional.needs_choice
        cells, why, tooltip = row.text_for_display()
        assert cells[0] == row.cells[0] and cells[1:] != row.cells[1:]
        assert row.why == why == item["note"]
        assert item["mirror_path"] in tooltip and tooltip != row.tooltip
        plan = tool.preview(service, result.rows)
        assert plan.spec and preview.spec and plan.spec.summary != preview.spec.summary
        assert plan.spec.title == plan.spec.confirm_label and plan.spec.steps != preview.spec.steps
        assert plan.spec.rows[1].after != preview.spec.rows[1].after
        assert plan.spec.problems == ("Other.mp3: Evidence {field}",)
        progress = Mock()
        applied = tool.apply(service, plan, progress)
        service.execute_recovery_restore.assert_called_once_with(
            operation_ids=["removal-{1}"], confirmation_id="scope-{2}", progress=progress
        )
        assert applied.lines == (f"Restored {path}",) and applied.undo_operation_id is None
        assert applied.problems[0] == "Album/Other.mp3: Evidence {field}"
        assert applied.problems[1].startswith("a.mp3: ")
        assert applied.problems[1] != "a.mp3: not restored"
        assert "2" in applied.message and applied.message != "Restored 1 file · 2 refused"
        blocked = tool._row(
            {
                **item,
                "restore_operation_id": None,
                "note": "The app saw this file, and no removal or move is recorded",
            }
        )
        assert not blocked.selectable and blocked.text_for_display()[1] != blocked.why
        assert tool.preview(service, [blocked]).spec is None
