"""A replaced export has an Undo entry in History."""

from unittest.mock import Mock

from tests.ui.playlists_page_fakes import open_named, playlists_page
from tests.ui.test_v0911_playlist_copies import LONG, card, copy_dialog


def test_export_result_distinguishes_a_replacement(qtbot):
    dialog, _ = copy_dialog(qtbot, "file")
    written = {"status": "applied", "path": "List.csv", "written": 1, "left_out": []}
    dialog._show_written(written)
    assert "Undo" not in card(dialog)
    dialog._show_written({**written, "change_id": "saved"})
    assert "Undo" in card(dialog) and "old file" in card(dialog)


def test_file_export_rereads_history_only_for_a_replacement(qtbot, monkeypatch):
    written = {"change_id": None}

    def finish(dialog):
        dialog.written = written
        return 0

    page, _, _ = playlists_page(qtbot, run_copy=finish)
    open_named(qtbot, page, LONG)
    start = Mock()
    monkeypatch.setattr(page, "_start", start)
    page.file_action.trigger()
    start.assert_not_called()
    written["change_id"] = "saved"
    page.file_action.trigger()
    assert start.call_args.args[0] == "list"
