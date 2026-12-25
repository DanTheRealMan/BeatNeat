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
from tests.ui.test_v097_write_access_question import HELPER, _read_only
from tests.ui.tool_pages import audit, open_page

from beatneat.ui import plex_sync_controller as plex_sync
from beatneat.ui import review_messages as msg
from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool
from beatneat.ui.kodi_library_tool import KodiCachedPicturesTool, KodiLibraryTool
from beatneat.ui.main_window import MainWindow
from beatneat.ui.media_servers_tool import MediaServersTool
from beatneat.ui.plex_sidecars_page import PlexSidecarsPage
from beatneat.ui.plex_sync_confirm import sync_confirmation
from beatneat.ui.plex_sync_form import PlexSyncForm
from beatneat.ui.plex_sync_rows import sync_review
from beatneat.ui.tool_steps import PAGE_SCOPE
from beatneat.ui.write_confirmation import WriteConfirmationPanel, WriteConfirmationSpec

_SONG = Path("C:/Synthetic/Example Band/Example Song.mp3")


def _compared(differences: dict[str, Any], **scope: Any) -> dict[str, Any]:
    """A comparison of the one song with these differences."""

    status = "different" if differences else "synchronized"
    compared = {"source_path": str(_SONG), "status": status, "differences": differences}
    return {"preview": {"sources": [{"path": str(_SONG)}], "comparisons": [compared], **scope}}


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
        sync_review(_compared({"title": ("Example Song", "Example Sng")})),
        ("synthetic",),
    )
    form.show_comparison(preview.review)
    controller._tool_preview = preview

    controller.apply_tool_preview(form)

    assert [ask.action for ask in questions.asked] == ["synchronize Plex"]
    assert controller._tool_preview is preview, "the comparison stays for after the switch"
    assert "AI app's helper" in form.outcome.message_label.text()


def test_with_nothing_selected_compare_waits_for_a_selection(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    controller = window.plex_sync_controller
    monkeypatch.setattr(controller, "plex_setup_blocker", lambda: None)
    form = PlexSyncForm(controller)
    qtbot.addWidget(form)
    roots = (Path("C:/Synthetic/Music"),)

    form.set_scope(0, roots)

    assert form.scope_cards.value() == ""
    assert not form.scope_cards.cards["tracks"].isEnabled()
    assert not form.compare_button.isEnabled()
    form.scope_cards.cards["folders"].button.click()  # a choice of its own
    assert form.compare_button.isEnabled() and form.chosen_roots() == roots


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
    monkeypatch.setattr(
        controller,
        "start_plex_sync_worker",
        lambda _phase, paths, **_options: started.append(paths),
    )
    form.set_scope(3, ())
    assert form.steps.fact(PAGE_SCOPE) == "3 selected tracks"

    selected["count"] = 5  # the Library selection changed meanwhile
    form.compare_button.click()
    assert started == []
    assert form.steps.fact(PAGE_SCOPE) == "5 selected tracks"
    assert form.outcome.message_label.text() == msg.TOOL_SYNC_SELECTION_CHANGED()

    form.compare_button.click()
    assert [len(paths) for paths in started] == [5]


def test_synchronize_is_off_when_plex_already_matches(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    form = PlexSyncForm(window.plex_sync_controller)
    qtbot.addWidget(form)

    matches = msg.PLEX_SYNC_MATCHES(n=1)
    form.show_comparison(sync_review(_compared({})))
    assert not form.apply_button.isEnabled()
    assert form.summary.headline_label.text() == matches

    # A folder to scan for a track Plex does not list.
    form.show_comparison(sync_review(_compared({}, target_directories=["/music/Example"])))
    assert form.apply_button.isEnabled()
    assert form.summary.headline_label.text() != matches
    form.show_comparison(sync_review(_compared({"title": ("A", "B")})))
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
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    form = PlexSyncForm(window.plex_sync_controller)
    qtbot.addWidget(form)

    form.show_comparison(sync_review(result))

    model = form.table.model()
    assert [model.index(row, 1).data() for row in range(model.rowCount())] == [
        "Example Album",
        "Example Band - One.mp3",
    ]
    assert form.apply_button.isEnabled()
    assert form.summary.headline_label.text() == "3 tracks would change in Plex"
    assert sync_review({"preview": {"comparisons": []}}).rows == ()


def test_the_confirmation_has_no_made_up_row_and_the_verified_line_no_zeros() -> None:
    scope = {"comparisons": [], "target_directories": ["/music/Example"]}
    assert sync_confirmation(sync_review({"preview": scope})).rows == ()

    verified = plex_sync.counts_line(2, 1, 0, 0)
    assert verified == (
        "Plex Sync verified · 2 direct updates · 1 root scan · 0 artwork refreshes · "
        "0 library fallback scans"
    )
    assert plex_sync.counts_line(1, 0, 1, 0, still=1, failed=2) == (
        "Plex Sync finished, but 1 track still needs you · 1 direct update · 0 root scans · "
        "1 artwork refresh · 0 library fallback scans · 2 request failures"
    )
    assert plex_sync.counts_line(0, 0, 0, 0, failed=1).startswith(
        "Plex Sync finished · 0 direct updates"
    )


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
    from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool
    from beatneat.ui.plex_artists_tool import merge_preview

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
                "groups": [
                    {
                        "group_id": "g",
                        "artist": {},
                        "primary": {"rating_key": "1"},
                        "duplicates": [{"rating_key": "2"}],
                    }
                ],
            }

    from beatneat.ui.tool_run import ToolRow

    # The plan is only offered when it holds the copies that the row showed.
    copies = [{"rating_key": "1", "role": "primary"}, {"rating_key": "2", "role": "duplicate"}]
    item = {"status": "consolidate", "containers": copies}
    row = ToolRow("g", ("A",) * 6, "why", payload={"item": item})
    albums = AlbumDuplicatesTool().preview(Albums(), [row])
    assert albums.spec is not None and albums.spec.no_undo


def test_a_restore_and_the_various_artists_repair_say_no_undo_in_view() -> None:
    """Review fix: the page shows no Undo step for them, so their confirmations say why."""

    from beatneat.ui.album_duplicates_tool import split_preview
    from beatneat.ui.backup_compare_tool import BackupCompareTool
    from beatneat.ui.tool_run import ToolRow

    repair = split_preview(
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


def test_kodi_clean_is_red_and_the_other_server_tasks_are_amber(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, object(), KodiLibraryTool())
    assert page.apply_button.property("kind") == "remove"

    # 0.9.9: every change is amber, also of a media server (owner ruling of 24 Dec 2026).
    page, _specs = open_page(qtbot, object(), KodiCachedPicturesTool())
    assert page.apply_button.property("kind") == "write"

    page, _specs = open_page(qtbot, object(), JRiverPlaylistsTool())
    assert page.apply_button.property("kind") == "write"
    assert page.apply_button.property("writeAction") is True


def test_plex_music_sidecars_opens_and_says_that_its_setting_is_off(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(_factory(tmp_path))
    qtbot.addWidget(window)
    opened: list[str] = []
    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", opened.append)

    window.tools_wiring.open_plex_sidecars()

    # 0.9.9: the page itself says it; Settings opens with its button only.
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, PlexSidecarsPage) and not opened
    assert page.start_heading.text() == msg.PLEX_SIDECARS_OFF()
    page.settings_button.click()
    assert opened == ["plex_music_nfo_enabled"]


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
    page = window.tools_wiring._playlists_dialog
    assert page is not None
    page._first_read.stop()
    assert page._paths == () and not page._from_selection and page.source.value() == "rules"
    assert page.outcome.message_label.text() == msg.TOOL_PLAYLISTS_TOO_MANY(n=501)
    # The first read keeps the line.
    page._fill_lists({"recipes": [], "targets": [], "changes": []})
    assert page.outcome.message_label.text() == msg.TOOL_PLAYLISTS_TOO_MANY(n=501)


def _not_called() -> tuple[Path, ...]:
    raise AssertionError("the selection's paths are not read")


# (0.9.9: the history per recipe, an unfinished change on opening and the kept preview are tested
# with the redesigned page: ``test_plex_playlists_dialog.py``.)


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
            if operation.endswith(".preview"):
                return {"before": [], "after": [], "decisions": [], "remove_count": 0}
            return {"changes": []}

    page, _specs = open_page(qtbot, Repeats(), PlexPlaylistRepeatsTool())
    audit(qtbot, page, 1)
    assert page.checked_rows() == []
