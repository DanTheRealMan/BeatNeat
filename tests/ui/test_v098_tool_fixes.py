"""0.9.8: tag, name and audio tools that lost work, stuck or said the wrong thing."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PySide6.QtCore import Qt
from tests.ui.test_v0775_writer_takeover_window import _flush
from tests.ui.test_v08xp2_genres_dialog import _PLAN
from tests.ui.test_v08xp2_genres_dialog import _Service as _GenreService
from tests.ui.test_v097_write_access_question import HELPER, _read_only
from tests.ui.test_v099l_musicbrainz_check import _LIBRARY, FakeService, _Call, _job, _page
from tests.unit.application.test_v0743_folder_art import write_track

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.genres_page import GenresPage
from beatneat.ui.main_window import MainWindow
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool, _CoverPlan, _match
from beatneat.ui.tool_steps import PAGE_SCOPE
from beatneat.ui.write_access_question import SameClick


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    return window


def test_folder_artwork_keeps_its_decisions_when_opened_again(qtbot: Any, tmp_path: Path) -> None:
    folder = tmp_path / "Music" / "Glass Harbour"
    write_track(folder / "01 Song.mp3", album="Glass Harbour", artist="Example Act", title="Tide")
    window = _window(qtbot, tmp_path)
    window.library_page._open_folder_art_for(folder)
    page = window.tools_workspace.run_page
    qtbot.waitUntil(lambda: bool(page.rows) and not page.busy)
    tool = page.adapter
    assert page.select_key(str(folder))
    panel = page.picture_panel
    assert panel is not None
    panel.keep.click()  # type: ignore[attr-defined]
    assert page.rows[0].payload.decision == "kept"
    # Approved lists the approved folders only, not the ones kept as they are.
    assert _match(page.rows[0], "kept") and not _match(page.rows[0], "approved")

    window.tools_workspace.open_tool("folder_art", filters={"folder": str(folder)})
    page = window.tools_workspace.run_page
    assert page.adapter is tool
    page.audit()
    qtbot.waitUntil(lambda: bool(page.rows) and not page.busy)
    assert page.rows[0].payload.decision == "kept"


def test_mood_review_words_follow_the_language() -> None:
    from beatneat.ui.mood_review_panel import band_text

    assert band_text("High") == "High"
    assert band_text("Custom") == "Custom"  # a value the panel does not know stays as it is
    with using_catalog(load_catalog("de")):
        assert band_text("High") == "Hoch"
        assert band_text("Unknown") == "Unbekannt"


def test_the_musicbrainz_check_says_its_first_step_and_where_it_runs(qtbot: Any) -> None:
    service = FakeService()
    job = _job(service)
    page = _page(qtbot, job, _Call(_LIBRARY), _Call({"items": []}))
    page.show()
    qtbot.waitUntil(lambda: page.start_button.isEnabled(), timeout=5_000)
    assert page.steps.current == PAGE_SCOPE
    # 0.9.9: its first step has a choice, how old a match must be.
    assert page.steps.fact(PAGE_SCOPE) == "Matches older than 90 days"
    page.start_button.click()
    qtbot.waitUntil(lambda: page.pause_button.isEnabled(), timeout=5_000)
    assert page.run_line.note_label.text().startswith("It runs in this window.")
    page.pause_button.click()
    qtbot.waitUntil(lambda: page.continue_button.isEnabled(), timeout=5_000)
    # 0.9.9: a paused check can start over at once (Start was off, and said to cancel first).
    assert page.start_button.isEnabled() and page.start_button.text() == "Start over…"
    job.shutdown()
    page.shutdown()


def test_the_conversion_quality_starts_at_the_format_s_default(qtbot: Any) -> None:
    from beatneat.ui.format_conversion_page import FormatConversionPage

    page = FormatConversionPage(lambda: None, confirm=lambda _parent, _spec: False)
    qtbot.addWidget(page)
    page.target.setCurrentIndex(page.target.findData("flac"))
    # FLAC takes 0 to 8: the lowest value is "Default quality", never a level of -1.
    assert page.quality.minimum() == -1 and page.quality.value() == -1
    assert "quality" not in page._request()
    page.quality.setValue(5)
    assert page._request()["quality"] == 5


def test_missing_albums_export_before_any_run_says_to_run_the_check() -> None:
    from beatneat.ui.missing_albums_tool import EXPORT_CSV, MissingAlbumsTool

    tool = MissingAlbumsTool(choose_path=lambda _artist: None)
    assert tool.prepare_action(EXPORT_CSV, ())  # no file dialog without a report
    outcome = tool.run_action(None, EXPORT_CSV, (), {})
    assert (
        outcome.message == "Not exported: there is no report yet. Run the check to the end first."
    )


def _genre_group(qtbot: Any, page: GenresPage, group: str) -> None:
    page.open_group(group)
    qtbot.waitUntil(lambda: bool(page.tracks.rows), timeout=10_000)


def test_a_genre_pick_keeps_its_order_when_its_group_is_opened_again(qtbot: Any) -> None:
    page = GenresPage(lambda: _GenreService())  # type: ignore[arg-type, return-value]
    qtbot.addWidget(page)
    page.show_plan(_PLAN)
    _genre_group(qtbot, page, "list")
    picked = list(reversed(page.pane.order.genres))  # the second genre is the main one now
    page.set_choice("2", picked)
    page.show_groups()
    _genre_group(qtbot, page, "list")
    assert page.pane.order.genres == picked
    assert page.tracks.table.item(0, 2).text() == "Rock · Hard Rock (your choice)"


def test_the_genre_pick_reorders_with_the_keyboard(qtbot: Any) -> None:
    page = GenresPage(lambda: _GenreService())  # type: ignore[arg-type, return-value]
    qtbot.addWidget(page)
    page.resize(1040, 800)
    page.show()
    page.show_plan(_PLAN)
    _genre_group(qtbot, page, "list")
    order = page.pane.order
    later = order.buttons[("Hard Rock", "later")]
    assert later.focusPolicy() & Qt.FocusPolicy.TabFocus
    later.setFocus()
    qtbot.keyClick(later, Qt.Key.Key_Space)
    assert order.genres == ["Rock", "Hard Rock"]
    # The focus goes with the genre that moved, so the next key acts on it again.
    back = order.buttons[("Hard Rock", "earlier")]
    assert page.window().focusWidget() is back
    qtbot.keyClick(back, Qt.Key.Key_Space)
    assert order.genres == ["Hard Rock", "Rock"]


def test_paging_a_kept_genre_plan_only_reads(qtbot: Any, tmp_path: Path) -> None:
    window, _writer, _lease, _threads, _transport, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()
    window.tools_wiring.open_tool("genres")
    _flush(qtbot)
    page = window.tools_workspace._genres_page
    assert page is not None
    page.show_plan(_PLAN)
    page.open_group("junk")
    qtbot.waitUntil(lambda: not page._pages.busy, timeout=10_000)
    _flush(qtbot)
    assert questions.asked == []  # another page of a kept plan writes nothing


def test_a_genre_click_retried_after_the_switch_checks_the_plan_then(qtbot: Any) -> None:
    asked: list[SameClick] = []

    def blocked(_action: str, retry: Any) -> bool:
        asked.append(retry)
        return True

    page = GenresPage(
        lambda: _GenreService(),  # type: ignore[arg-type, return-value]
        write_blocked=blocked,
    )
    qtbot.addWidget(page)
    page.show_plan(_PLAN)
    assert not page.start_repair()
    retry = asked[0]
    at_click = retry.targets()
    page.show_plan({**_PLAN, "plan_id": "b" * 32})
    assert retry.targets() != at_click  # another plan: the click does not start again


def test_a_written_folder_forgets_its_staged_decision() -> None:
    tool = FolderArtworkTool()
    track = Path("Music/Glass Harbour/01 Tide.mp3")
    folder = str(track.parent)
    tool._staged[folder] = ("approved", "d" * 64)
    tool._run_plans = (
        _CoverPlan(track, "c" * 64, 1, False, (track,), backup_retained=True, folder=folder),
    )
    tool._forget_written([{"source_path": str(track), "operation_id": "op-1"}])
    assert folder not in tool._staged
    # Approved again later, its Undo forgets it too: it never comes back ticked for a write.
    tool._staged[folder] = ("approved", "d" * 64)
    tool._cover_undo = {"op-1": (track,)}

    class _Undo:
        def undo_artwork(self, _operation_id: str) -> None:
            return None

    tool.undo(_Undo(), "covers:batch")
    assert folder not in tool._staged


def test_missing_albums_progress_counts_release_groups_in_every_language() -> None:
    from beatneat.ui.home_running import _unit

    with using_catalog(load_catalog("fr")):
        assert _unit("release groups") == "groupes de parutions"


def test_each_tempo_and_key_click_has_its_own_name() -> None:
    from beatneat.ui.tempo_key_page import _ACTIONS

    steps = ("measure", "preview", "write", "undo")
    assert [_ACTIONS[step][0] for step in steps] == [
        "measure tempo and key",
        "preview tempo and key tags",
        "write tempo and key tags",
        "undo the tempo and key tags",
    ]
    assert [_ACTIONS[step][1] for step in steps] == [
        "measure mood",
        "preview mood tags",
        "write mood tags",
        "undo the mood tag",
    ]


def test_trim_undo_lists_only_the_songs_still_trimmed() -> None:
    from beatneat.ui.audio_trim_page import AudioTrimPage
    from beatneat.ui.audio_trim_work import trims_now

    run = "r" * 32

    class _Journal:
        def lossless_repairs_journal(self, *, run_id: str, limit: int) -> dict[str, Any]:
            assert run_id == run
            return {
                "entries": [
                    {"state": "REPAIRED", "outcome": {}, "scope": "Music/Tide.mp3"},
                    {"state": "UNDONE", "outcome": {}, "scope": "Music/Ebb.mp3"},
                ]
            }

    now = trims_now(_Journal(), [run])  # type: ignore[arg-type]
    assert now["paths"] == ("Music/Tide.mp3",)
    page = SimpleNamespace(_undo_runs=[run], _undo_paths=["Music/Tide.mp3", "Music/Ebb.mp3"])
    AudioTrimPage._follow_undo_paths(page, now)  # type: ignore[arg-type]
    assert page._undo_paths == ["Music/Tide.mp3"]
