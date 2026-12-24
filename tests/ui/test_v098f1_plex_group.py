"""0.9.8 (part F1): the Plex group's tools say what they do and act on what is shown.

The tool designers' Plex-group bugs: Sync to Plex refused Compare (which only reads) in a
read-only window (2); with nothing selected it compared every Scan Scope folder, and its note
kept the selection count of when it opened (3); Synchronize Plex… stayed on with nothing to do,
its confirmation showed a made-up "No Differences" row and its verified line always said "0
track(s) need attention" (4); a Plex merge's "no Undo" hid in the folded How this is done (5);
Plex playlists put a new playlist's order under "Current order", emptied the preview it had just
shown on Save, offered another playlist's newest change to Undo, and turned more than 500
selected tracks into none (9); Plex music sidecars opened Settings without a word (10); Other
media servers' Help opened the Plex topic (11); Kodi's Clean (no Undo) and JRiver's Repair were
plain buttons (12).

Everything is synthetic: temporary databases, fake services, invented names.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0775_writer_takeover_window import _flush
from tests.ui.test_v097_write_access_question import HELPER, _read_only
from tests.ui.tool_pages import audit, open_page

from beatneat.ui import plex_sync_controller as plex_sync
from beatneat.ui import review_messages as msg
from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool
from beatneat.ui.kodi_library_tool import KodiLibraryTool
from beatneat.ui.main_window import MainWindow
from beatneat.ui.media_servers_tool import MediaServersTool
from beatneat.ui.plex_sync_form import PlexSyncForm
from beatneat.ui.write_confirmation import WriteConfirmationPanel, WriteConfirmationSpec

_SONG = Path("C:/Synthetic/Example Band/Example Song.mp3")


def _factory(tmp_path: Path) -> Any:
    from beatneat.db.engine import create_database, create_session_factory

    return create_session_factory(create_database(tmp_path / "plain.sqlite3"))


# -- Sync to Plex --------------------------------------------------------------------------------


def test_compare_runs_in_a_read_only_window_and_its_write_asks(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _writer, _lease, _threads, transport, questions = _read_only(qtbot, tmp_path, HELPER)
    controller = window.plex_sync_controller
    refused: list[str] = []
    original = window.writer_lease_controller.change_refused

    def change_refused(show: Any, **options: Any) -> bool:
        refused.append(str(options.get("action")))
        return bool(original(show, **options))

    monkeypatch.setattr(window.writer_lease_controller, "change_refused", change_refused)
    monkeypatch.setattr(controller, "_new_sync_service", lambda: None)

    # A comparison only reads: it is not refused (here it stops at the missing database).
    controller.start_plex_sync_worker("preview", (_SONG,))
    assert refused == [] and questions.asked == []
    assert window.status_label.text() == msg.SYNC_DIALOG_DATABASE()

    # Its write is: the click says why and asks to switch.
    holder = plex_sync._SyncService(lambda: None)  # type: ignore[arg-type,return-value]
    controller.start_plex_sync_worker("execute", (_SONG,), "confirmation", service=holder)
    assert refused == ["synchronize Plex"]
    assert [ask.action for ask in questions.asked] == ["synchronize Plex"]
    assert transport.requests == []


def test_apply_of_a_read_only_comparison_asks_and_keeps_it(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    controller = window.plex_sync_controller
    form = PlexSyncForm(controller)
    qtbot.addWidget(form)
    preview = plex_sync._ToolSyncPreview(
        form,
        plex_sync._SyncService(lambda: None),  # type: ignore[arg-type,return-value]
        (_SONG,),
        (),
        True,
        "confirmation",
        {"sources": [{"path": str(_SONG)}]},
        (("Example Song.mp3", "Title", "Example Song", "Example Sng"),),
        ("synthetic",),
    )
    controller._tool_preview = preview

    controller.apply_tool_preview(form)

    assert [ask.action for ask in questions.asked] == ["synchronize Plex"]
    assert controller._tool_preview is preview, "the comparison stays for after the switch"
    assert "AI app's helper" in form.status.text()


def test_with_nothing_selected_compare_waits_for_a_selection(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    controller = window.plex_sync_controller
    form = PlexSyncForm(controller)
    qtbot.addWidget(form)
    roots = (Path("C:/Synthetic/Music"),)

    form.set_scope(0, roots)

    assert form.scope.currentData() == "tracks"
    assert not form.compare_button.isEnabled()
    assert form.status.text() == msg.TOOL_SYNC_SELECT()
    form.scope.setCurrentIndex(form.scope.findData("folders"))  # a choice of its own
    assert form.compare_button.isEnabled()


def test_compare_shows_a_changed_selection_before_comparing_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    controller = window.plex_sync_controller
    form = PlexSyncForm(controller)
    qtbot.addWidget(form)
    selected = {"count": 3}
    started: list[tuple[Path, ...]] = []
    selection = window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: selected["count"])
    monkeypatch.setattr(selection, "selected_inventory_paths", lambda: (_SONG,) * selected["count"])
    monkeypatch.setattr(controller, "plex_setup_blocker", lambda: None)
    monkeypatch.setattr(controller, "_confirm_manual_plex_comparison", lambda: True)
    monkeypatch.setattr(
        controller,
        "start_plex_sync_worker",
        lambda _phase, paths, **_options: started.append(paths),
    )
    form.set_scope(3, ())
    assert form.scope_note.text() == "3 selected tracks"

    selected["count"] = 5  # the Library selection changed meanwhile
    form.compare_button.click()
    assert started == []
    assert form.scope_note.text() == "5 selected tracks"
    assert form.status.text() == msg.TOOL_SYNC_SELECTION_CHANGED()

    form.compare_button.click()
    assert [len(paths) for paths in started] == [5]


def test_synchronize_is_off_when_plex_already_matches(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    form = PlexSyncForm(window.plex_sync_controller)
    qtbot.addWidget(form)

    form.show_comparison((), 12, 0)
    assert not form.apply_button.isEnabled()
    assert msg.TOOL_SYNC_IN_STEP() in form.status.text()

    form.show_comparison((), 12, 1)  # a folder to scan for a track Plex does not list
    assert form.apply_button.isEnabled()
    form.show_comparison((("Example Song.mp3", "Title", "A", "B"),), 12, 0)
    assert form.apply_button.isEnabled()


def test_a_split_album_or_another_plex_artist_keeps_synchronize_on(
    qtbot: Any, tmp_path: Path
) -> None:
    """Review fix: the tags all match, but the sync would merge an album Plex splits and check
    an artist Plex lists the tracks under. Both are listed and Synchronize stays on."""

    result: dict[str, object] = {
        "preview": {"comparisons": [{"source_path": "C:/Music/A.mp3", "status": "synchronized"}]},
        "album_split_merges": [
            {"album": "Example Album", "plex_album_count": 2, "paths": ["C:/M/1.mp3", "C:/M/2.mp3"]}
        ],
        "artist_container_checks": [
            {
                "plex_artist": "Example Stranger",
                "expected_album_artist": "Example Band",
                "paths": ["C:/Music/Example Band - One.mp3"],
            }
        ],
    }
    rows = plex_sync._plex_sync_rows(result)
    assert rows == (
        ("Example Album · 2 tracks", "Split album", "One album", "2 Plex albums"),
        ("Example Band - One.mp3", "Plex artist", "Example Band", "Example Stranger"),
    )
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    form = PlexSyncForm(window.plex_sync_controller)
    qtbot.addWidget(form)

    form.show_comparison(rows, 1, 0)

    assert form.apply_button.isEnabled()
    assert msg.TOOL_SYNC_IN_STEP() not in form.status.text()
    assert plex_sync._plex_sync_rows({"preview": {"comparisons": []}}) == ()


def test_the_confirmation_has_no_made_up_row_and_the_verified_line_no_zeros(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QDialog, QTableView

    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    seen: list[QDialog] = []

    def show(dialog: QDialog) -> int:
        seen.append(dialog)
        return int(QDialog.DialogCode.Rejected)

    monkeypatch.setattr(QDialog, "exec", show)
    window.plex_sync_controller._confirm_plex_sync_preview(
        {"comparisons": [], "target_directories": ["/music/Example"]}, track_count=3
    )
    table = seen[0].findChild(QTableView, "plexComparisonTable")
    assert table is not None and table.model().rowCount() == 0 and table.isHidden()

    verified = msg.SYNC_DIALOG_VERIFIED(scans=1, updates=2, refreshes=0, fallbacks=0)
    assert "need attention" not in verified and "failure" not in verified


# -- confirmations -------------------------------------------------------------------------------


def test_a_merge_says_no_undo_in_view(qtbot: Any) -> None:
    spec = WriteConfirmationSpec(
        title="Merge 2 artists",
        summary="",
        rows=(),
        steps=("Merge.",),
        kind="change",
        reversibility="A Plex merge has no automatic Undo.",
        no_undo=True,
    )
    dialog = WriteConfirmationPanel(spec)
    qtbot.addWidget(dialog)
    dialog.show()

    assert dialog.no_undo_label is not None and dialog.no_undo_label.isVisible()
    assert "no automatic Undo" not in dialog.steps_label.text()


def test_the_plex_merges_declare_no_undo() -> None:
    from beatneat.ui.tool_adapters_plex import AlbumDuplicatesTool, merge_preview

    merge = merge_preview(
        {
            "confirmation_id": "c",
            "groups": [{"canonical": "Example", "primary": {}, "duplicates": [{}]}],
        },
        ["1"],
    )
    assert merge.spec is not None and merge.spec.no_undo

    class Albums:
        def preview_plex_album_consolidation(self, ids: list[str]) -> dict[str, Any]:
            return {
                "confirmation_id": "c",
                "groups": [{"group_id": "g", "artist": {}, "primary": {}, "duplicates": [{}]}],
            }

    from beatneat.ui.tool_run import ToolRow

    albums = AlbumDuplicatesTool().preview(Albums(), [ToolRow("g", ("A",) * 6, "why")])
    assert albums.spec is not None and albums.spec.no_undo


def test_a_restore_and_the_various_artists_repair_say_no_undo_in_view() -> None:
    """Review fix: the page shows no Undo step for them, so their confirmations say why."""

    from beatneat.ui.backup_compare_tool import BackupCompareTool
    from beatneat.ui.tool_adapters_plex import va_repair_preview
    from beatneat.ui.tool_run import ToolRow

    repair = va_repair_preview(
        {"paths": ["C:/Music/Example.mp3"], "confirmation_id": "c", "folders": []}
    )
    assert repair.spec is not None and repair.spec.no_undo
    assert repair.spec.reversibility == msg.TOOL_PLEXPLAN_NO_UNDO()

    class Recovery:
        def preview_recovery_restore(self, operation_ids: list[str]) -> dict[str, Any]:
            return {
                "confirmation_id": "c",
                "restorable": [{"path": "C:/Music/Example Song.mp3"}],
                "refused": [],
            }

    row = ToolRow("k", ("A",) * 4, "why", payload={"restore_operation_id": "op-1"})
    restore = BackupCompareTool().preview(Recovery(), [row])
    assert restore.spec is not None and restore.spec.no_undo
    assert restore.spec.reversibility == msg.TOOL_META_RESTORE_NO_UNDO()


# -- media servers and sidecars -----------------------------------------------------------------


def test_other_media_servers_open_their_own_help() -> None:
    assert MediaServersTool.help_topic == "media-servers"


def test_kodi_clean_is_red_and_jriver_repair_amber(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, object(), KodiLibraryTool())
    assert page.apply_button.property("kind") == "remove"
    action = page._filter_widgets["action"]
    action.setCurrentIndex(action.findData("covers"))
    assert page.apply_button.property("kind") == "primary"

    page, _specs = open_page(qtbot, object(), JRiverPlaylistsTool())
    assert page.apply_button.property("kind") == "write"
    assert page.apply_button.property("writeAction") is True


def test_plex_music_sidecars_says_why_settings_opens(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    opened: list[str] = []
    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", opened.append)

    window.tools_wiring.open_plex_sidecars()

    assert opened == ["plex_music_nfo_enabled"]
    assert window.status_label.text() == msg.LIBRARY_SIDECAR_OFF()


# -- Plex playlists ------------------------------------------------------------------------------


def test_plex_playlists_says_when_the_selection_is_too_large(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    selection = window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: 501)
    monkeypatch.setattr(window.track_menu_controller, "server_change_blocker", lambda _kind: None)

    monkeypatch.setattr(selection, "selected_inventory_paths", _not_called)

    window.tools_wiring.open_plex_playlists()

    # Review fix: the page opens on rules and says why there (it refused to open).
    dialog = window.tools_wiring._playlists_dialog
    assert dialog is not None
    dialog._initial_read.stop()
    assert dialog._paths == () and not dialog._from_selection
    assert dialog.status.text() == msg.TOOL_PLAYLISTS_TOO_MANY(n=501)
    dialog.status.show_loading()  # the first read keeps the line
    dialog._fill_lists(_lists([]))
    assert dialog.status.text() == msg.TOOL_PLAYLISTS_TOO_MANY(n=501)


def _not_called() -> tuple[Path, ...]:
    raise AssertionError("the selection's paths are not read")


def _playlists_dialog(qtbot: Any) -> Any:
    from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog

    dialog = PlexPlaylistsDialog(
        lambda: object(),
        paths=(),
        from_selection=False,
        source_filter=None,
        show_help=lambda _topic: None,
        blocker=lambda: None,
        embedded=True,
    )
    qtbot.addWidget(dialog)
    dialog._initial_read.stop()
    return dialog


def _lists(changes: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "recipes": [
            {"recipe_id": "r1", "name": "Example Road Trip", "rule": {}},
            {"recipe_id": "r2", "name": "Example Workout", "rule": {}},
        ],
        "targets": [],
        "changes": changes,
    }


def test_the_history_follows_the_recipe_shown(qtbot: Any) -> None:
    dialog = _playlists_dialog(qtbot)
    changes = [
        {"id": "c2", "state": "EDITED", "started": {"title": "Example Workout", "recipe_id": "r2"}},
        {"id": "c1", "state": "EDITED", "started": {"title": "Road Trip", "recipe_id": "r1"}},
    ]
    dialog._fill_lists(_lists(changes))
    assert dialog.changes.currentIndex() == -1  # a new recipe: nothing to undo by default

    dialog.recipe.setCurrentIndex(dialog.recipe.findData("r1"))
    _flush(qtbot)
    assert dialog.changes.currentData()["id"] == "c1", "never the other playlist's newest change"

    dialog.recipe.setCurrentIndex(dialog.recipe.findData("r2"))
    _flush(qtbot)
    assert dialog.changes.currentData()["id"] == "c2"


def test_an_unfinished_change_waits_chosen_and_the_list_never_says_there_is_none(
    qtbot: Any,
) -> None:
    """Review fix: on opening, no change belongs to the shown recipe. The list said "No changes
    to undo" and an unfinished M3U import had no Undo and no Keep, although the guide sends
    people here to settle it."""

    dialog = _playlists_dialog(qtbot)
    dialog.resize(1200, 800)
    dialog.show()
    workout = {
        "id": "c2",
        "state": "EDITED",
        "started": {"title": "Example Workout", "recipe_id": "r2"},
    }
    unfinished = {
        "id": "c9",
        "state": "STARTED",
        "recovery": ("keep",),
        "started": {"title": "Example Import", "source": "m3u"},
    }

    dialog._fill_lists(_lists([unfinished, workout]))
    _flush(qtbot)

    # The unfinished change is chosen and named in the list: its Undo and Keep act on it.
    assert dialog.changes.currentData()["id"] == "c9"
    assert "Example Import" in dialog.changes.currentText()
    assert dialog.undo_button.isEnabled()
    assert dialog.keep_button.isVisible() and dialog.keep_button.isEnabled()

    dialog._fill_lists(_lists([workout]))
    _flush(qtbot)
    assert dialog.changes.currentIndex() == -1  # never another playlist's finished change
    assert dialog.changes.placeholderText() == msg.RECIPE_EDITOR_CHOOSE_UNDO()
    assert not dialog.undo_button.isEnabled()

    dialog._fill_lists(_lists([]))
    _flush(qtbot)
    assert dialog.changes.placeholderText() == msg.RECIPE_EDITOR_NO_UNDO()


def test_a_new_playlist_order_is_not_called_current(qtbot: Any) -> None:
    dialog = _playlists_dialog(qtbot)
    dialog._fill_lists(_lists([]))
    assert dialog.target.currentData() is None  # a new playlist
    assert dialog._order_headings["before"].text() == msg.RECIPE_EDITOR_PROPOSED()


def test_save_previews_the_saved_recipe_again(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    dialog = _playlists_dialog(qtbot)
    dialog._fill_lists(_lists([]))
    previews: list[str] = []
    monkeypatch.setattr(dialog, "_make_preview", lambda: previews.append("preview"))
    dialog._preview = {"before": [], "after": [], "unsaved": True}

    dialog._finished("save", (object(), {"recipe_id": "r3", "name": "Example Drive", "rule": {}}))
    _flush(qtbot)

    assert previews == ["preview"]


# -- the shared page's words ---------------------------------------------------------------------


def test_status_words_and_singulars() -> None:
    from beatneat.ui.tool_common import status_note

    assert status_note("ok") == "" and status_note(None) == ""
    assert status_note("partial") == " · partly done"
    assert status_note("needs_attention") == " · needs attention"
    one = msg.TOOL_RUN_CANCEL_RESULTS(n=1)
    assert "the 1 result found so far stays listed" in one
    assert "the 2 results found so far stay listed" in msg.TOOL_RUN_CANCEL_RESULTS(n=2)


def test_a_live_choice_filter_is_cleared_and_named_in_words(qtbot: Any) -> None:
    from beatneat.ui.tool_run import AuditOutcome, ToolFilter, ToolRow

    class States:
        key = "example_states"
        name = "Example states"
        description = "A synthetic tool."
        help_topic = "tools"
        columns = ("Name",)
        why_column = ""
        noun = "file"
        cancellable = False
        has_full_tool = False
        filters = (
            ToolFilter(
                "state",
                "Show",
                kind="choice",
                choices=(("Every file", ""), ("Left out", "left_out")),
                live=True,
                match=lambda row, value: row.why == value,
            ),
        )

        def audit(self, service: Any, progress: Any, is_cancelled: Any) -> AuditOutcome:
            rows = (ToolRow("a", ("Example",), "kept"),)
            return AuditOutcome(rows=rows, headline="1 file", read_note="", found=1)

    page, _specs = open_page(qtbot, object(), States())
    caption = page.findChild(type(page.title_label), "toolRunFilterLabel_state")
    assert caption is not None and caption.buddy() is page._filter_widgets["state"]
    assert caption.text() == "Show"
    audit(qtbot, page, 1)
    state = page._filter_widgets["state"]
    state.setCurrentIndex(state.findData("left_out"))  # hides the only row

    assert page.table.rowCount() == 0
    assert "“Left out”" in page._empty_text() and "left_out" not in page._empty_text()
    page._empty_action()
    assert state.currentIndex() == 0 and page.table.rowCount() == 1


def test_credit_details_name_reasons_without_codes() -> None:
    from beatneat.ui import credit_details

    source = Path(credit_details.__file__).read_text(encoding="utf-8")
    assert "[{code}]" not in source


def test_the_tool_page_audits_the_repeats_without_a_choice(qtbot: Any) -> None:
    """Sanity: the shared page opens Plex playlist repeats with its More action that reads."""

    from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool

    class Repeats:
        def invoke(self, operation: str, _arguments: dict[str, Any]) -> dict[str, Any]:
            if operation.endswith(".audit"):
                return {"playlists": [{"rating_key": "p1", "title": "Example", "leaf_count": 3}]}
            return {"changes": []}

    page, _specs = open_page(qtbot, Repeats(), PlexPlaylistRepeatsTool())
    audit(qtbot, page, 1)
    assert page.checked_rows() == []
