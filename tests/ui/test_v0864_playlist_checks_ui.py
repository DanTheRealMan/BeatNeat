"""0.8.64: Check for new playlists on the desktop.

Review's progress line offers Skip while an Apply waits on a check of every library folder that
can fall back on the last one; Settings has the choice of when to check and Check for new
playlists now; the window's check runs as a job with Pause, steps aside for other work, and a
check that finds playlists still naming a moved song's old place shows Playlists to catch up
with Preview… and Leave unchanged.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QThread

from beatneat.application import playlist_file_updates as updates
from beatneat.application.playlist_check import skip_note
from beatneat.application.playlist_index import forget_playlist_indexes, playlist_index_for
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.scope import ScanRoot
from beatneat.filesystem.folder_listing import list_folder, stat_entry
from beatneat.ui import playlist_check_controller as check_module
from beatneat.ui.job_inventory import LONG_JOBS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.path_naming_settings import PLAYLIST_CHECK_MODES, PathNamingSettingsGroup
from beatneat.ui.playlist_check_controller import (
    CATCH_UP_KEY,
    catch_up_confirmation,
    catch_up_notice,
)
from beatneat.ui.review_progress import (
    STEP_PLAYLIST_SEARCH,
    STEP_READING_TAGS,
    ReviewProgressLine,
)
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def _shown(widget: Any) -> bool:
    # The window is not shown in tests: a control the line shows is one it has not hidden.
    return not widget.isHidden()


@pytest.fixture(autouse=True)
def _fresh_indexes() -> Iterator[None]:
    forget_playlist_indexes()
    yield
    forget_playlist_indexes()


class _Library:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "Library"
        self.album = self.root / "Artist" / "Album"
        self.album.mkdir(parents=True)
        self.lists = self.root / "Lists"
        self.lists.mkdir()
        self.old = self.album / "Old Song.mp3"
        self.new = self.album / "New Song.mp3"
        self.new.write_bytes(b"audio")
        self.recovery = tmp_path / "Recovery"
        self.database = tmp_path / "inventory.sqlite3"
        self.factory = create_session_factory(create_database(self.database))
        with self.factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(self.root), available=True)
            session.add(
                InventoryRecordModel(
                    id=1,
                    path=str(self.new),
                    normalized_path=normalize_path(self.new),
                    filename=self.new.name,
                    size_bytes=5,
                    modified_time_ns=1,
                    status="ok",
                    discovered_at=datetime.now(UTC),
                )
            )

    def window(self, qtbot: Any, **settings: Any) -> MainWindow:
        values: dict[str, Any] = {
            "playlist_files_follow_changes": True,
            "playlist_index_enabled": True,
            "backup_directory": str(self.recovery),
            **settings,
        }
        window = MainWindow(self.factory, user_settings=UserSettings(**values))
        qtbot.addWidget(window)
        return window

    def move(self) -> None:
        """History's row of the song's move, as an Apply records it."""

        with self.factory.begin() as session:
            record_path_left(session, inventory_record_id=1, path=str(self.old), reason="apply")


def _checked(qtbot: Any, window: MainWindow) -> None:
    controller = window.playlist_check_controller
    assert controller.check_now()
    qtbot.waitUntil(lambda: controller.job.thread is None, timeout=30_000)
    qtbot.waitUntil(lambda: not controller._summary.busy, timeout=30_000)


def _previewed(qtbot: Any, window: MainWindow) -> None:
    """Preview… of Playlists to catch up, until its read (and its write) on the worker end."""

    controller = window.playlist_check_controller
    assert controller.preview_catch_up()
    qtbot.waitUntil(lambda: not controller.catch_up_busy(), timeout=30_000)
    qtbot.waitUntil(lambda: not controller._summary.busy, timeout=30_000)


def test_the_progress_line_offers_skip_only_while_a_whole_check_can_fall_back(
    qtbot: Any,
) -> None:
    line = ReviewProgressLine()
    qtbot.addWidget(line)
    line.start("Applying 1 change", "Searching for playlists", cancellable=True)
    line.show_search_controls(True)
    # No previous check to fall back on: no Skip.
    assert not _shown(line.skip_button) and _shown(line.pause_button)

    line.offer_skip("use the playlists known from 14:05")
    assert _shown(line.skip_button) and line.skip_button.isEnabled()
    assert line.skip_button.text() == "Skip"
    assert "use the playlists known from 14:05" in line.skip_button.toolTip()
    with qtbot.waitSignal(line.skip_requested, timeout=1_000):
        line.skip_button.click()
    assert not line.skip_button.isEnabled()
    assert "use the playlists known from 14:05" in line.step_text()
    # A second click asks nothing more.
    heard: list[bool] = []
    line.skip_requested.connect(lambda: heard.append(True))
    line.skip_button.click()
    assert heard == []

    # The search is over, or the offer is withdrawn: no Skip.
    line.offer_skip("use the playlists known from 14:05")
    line.show_search_controls(False)
    assert not _shown(line.skip_button)
    line.show_search_controls(True)
    line.offer_skip("")
    assert not _shown(line.skip_button)
    line.finish()
    assert not _shown(line.skip_button)


def test_reviews_skip_ends_the_whole_check_an_apply_waits_on_and_history_notes_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = _Library(tmp_path)
    for number in range(30):
        (library.root / f"Folder {number}").mkdir()
    (library.album / "Album.m3u8").write_text("Old Song.mp3\n", encoding="utf-8")
    window = library.window(qtbot)
    controller = window.review_apply_controller
    line = window.review_page.review_progress
    index = playlist_index_for(window._session_factory)
    roots = (ScanRoot(library.root),)
    index.refresh(roots)
    previous = index.whole_check_ns()
    # Two days later the last check is too old: the Apply checks every folder first.
    monkeypatch.setattr(index, "_clock_ns", lambda: time.time_ns() + 2 * 86_400 * 10**9)

    def slow_stat(path: str):  # type: ignore[no-untyped-def]
        time.sleep(0.05)
        return stat_entry(path)

    def slow_listing(path: str):  # type: ignore[no-untyped-def]
        time.sleep(0.05)
        return list_folder(path)

    monkeypatch.setattr(index, "_stat", slow_stat)
    monkeypatch.setattr(index, "_lister", slow_listing)
    reviews: list[updates.PlaylistReview] = []
    notes: list[str] = []

    def check() -> object:
        controller._preflight_step(STEP_PLAYLIST_SEARCH)
        reviews.append(
            updates.plan_playlist_review(
                roots,
                {library.old: library.new},
                cancelled=controller._preflight_stopped,
                search=controller.playlist_search(),
            )
        )
        notes.append(controller._playlist_note)
        controller._preflight_step(STEP_READING_TAGS)
        return object()

    controller._file_workflow_operation_id = "c" * 32
    controller._start_file_preflight(check, action="apply", status="Preparing")
    qtbot.waitUntil(lambda: _shown(line.skip_button), timeout=10_000)
    assert "use the playlists known from" in line.skip_button.toolTip()
    line.skip_button.click()
    qtbot.waitUntil(lambda: not controller.busy(), timeout=30_000)

    [review] = reviews
    assert [edit.path.name for edit in review.edits] == ["Album.m3u8"]
    facts = index.last_apply_search
    assert facts is not None and facts.skipped
    assert index.whole_check_ns() == previous
    # The Apply's History line says so (this test's check has no write to finish).
    assert notes == [skip_note(previous)]
    recorded: list[str] = []
    monkeypatch.setattr(
        window, "_record_workflow_activity", lambda **values: recorded.append(values["message"])
    )
    controller._playlist_note = notes[0]
    controller._record_apply_activity(bulk=False, event_type="COMPLETED", message="Applied 1.")
    assert recorded == [f"Applied 1. {skip_note(previous)}"]
    controller._record_apply_activity(bulk=False, event_type="COMPLETED", message="Applied 1.")
    assert recorded[-1] == "Applied 1."


def test_settings_say_when_to_check_and_offer_a_check_now(qtbot: Any) -> None:
    assert [value for value, _label in PLAYLIST_CHECK_MODES] == [
        "background",
        "each_apply",
        "app_open",
        "manual",
    ]
    # qtbot provides the QApplication (the group is a QObject holding parentless widgets);
    # without it the widgets abort the process when this test runs first in a worker.
    group = PathNamingSettingsGroup(
        UserSettings(playlist_index_enabled=False, playlist_index_check_mode="manual")
    )
    combo = group.playlist_index_check_mode_setting
    assert combo.objectName() == "playlistIndexCheckModeComboBox"
    assert [combo.itemData(row) for row in range(combo.count())] == [
        value for value, _label in PLAYLIST_CHECK_MODES
    ]
    assert [combo.itemText(row) for row in range(combo.count())] == [
        "In the background",
        "Before each Apply",
        "Once when BeatNeat opens",
        "Only after scans and when asked",
    ]
    assert group.values()["playlist_index_check_mode"] == "manual"
    assert group.field_widgets()["playlist_index_check_mode"] is combo
    # They follow Use the playlist index.
    assert not combo.isEnabled() and not group.playlist_check_now_button.isEnabled()
    group.playlist_index_enabled_setting.setChecked(True)
    assert combo.isEnabled() and group.playlist_check_now_button.isEnabled()
    assert group.playlist_check_now_button.objectName() == "playlistCheckNowButton"
    assert group.playlist_check_now_button.text() == "Check for new playlists now"
    assert group.playlist_check_status.objectName() == "playlistCheckStatus"
    combo.setCurrentIndex(combo.findData("background"))
    assert group.values()["playlist_index_check_mode"] == "background"
    # A saved value the list does not know shows the first choice.
    group.set_values(UserSettings(playlist_index_check_mode="background"))
    assert combo.currentData() == "background"


def test_the_check_is_a_long_job_of_the_library() -> None:
    [row] = [job for job in LONG_JOBS if job.key == "playlist_check"]
    assert row.controller == "playlist_check_controller"


def test_check_now_runs_the_check_and_a_late_playlist_is_caught_up_with_a_preview(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = _Library(tmp_path)
    window = library.window(qtbot)
    controller = window.playlist_check_controller
    index = playlist_index_for(window._session_factory)
    assert index.whole_check_ns() is None

    _checked(qtbot, window)
    assert controller.last_outcome is not None and controller.last_outcome.state == "done"
    assert index.whole_check_ns() is not None
    assert window.banners.area.banner(CATCH_UP_KEY) is None
    assert not controller.job.active()
    events = WorkflowActivityEventStore(window._session_factory).list_recent()
    assert [(event.event_type, event.source_path) for event in reversed(events)] == [
        ("STARTED", "Maintenance · Library folders"),
        ("COMPLETED", "Maintenance · Library folders"),
    ]

    # A playlist added after the song moved, outside the moving song's folder.
    library.move()
    late = library.lists / "Late.m3u8"
    late.write_text("#EXTM3U\n../Artist/Album/Old Song.mp3\n", encoding="utf-8")
    _checked(qtbot, window)
    banner = window.banners.area.banner(CATCH_UP_KEY)
    assert banner is not None
    assert banner.title() == "Playlists to catch up"
    assert banner.text().startswith("1 playlist still names a moved song's old place.")
    assert [button.text() for button in banner.action_buttons()] == ["Preview…", "Leave unchanged"]

    # Cancel in the confirmation writes nothing.
    shown: list[WriteConfirmationSpec] = []

    def refuse(_parent: Any, spec: WriteConfirmationSpec, **_options: object) -> bool:
        shown.append(spec)
        return False

    monkeypatch.setattr(check_module, "confirm_write", refuse)
    _previewed(qtbot, window)
    [spec] = shown
    assert spec.title == "Catch up 1 playlist"
    [row] = spec.rows
    assert (row.track, row.field, row.before, row.after) == (
        "Late.m3u8",
        "Playlist line 2",
        "../Artist/Album/Old Song.mp3",
        "../Artist/Album/New Song.mp3",
    )
    assert "Old Song.mp3" in late.read_text(encoding="utf-8")
    assert window.banners.area.banner(CATCH_UP_KEY) is not None

    # Apply in the confirmation keeps a copy first and changes the playlist.
    monkeypatch.setattr(check_module, "confirm_write", lambda _parent, _spec, **_options: True)
    _previewed(qtbot, window)
    assert late.read_text(encoding="utf-8") == "#EXTM3U\n../Artist/Album/New Song.mp3\n"
    [copy] = (library.recovery / "playlist-catch-up").rglob("*.m3u8")
    assert "Old Song.mp3" in copy.read_text(encoding="utf-8")
    assert window.banners.area.banner(CATCH_UP_KEY) is None


def test_historys_undo_puts_a_caught_up_playlist_back(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.ui.lazy_pages import build_page

    from beatneat.application.activity_feed import _workflow_entries
    from beatneat.db.settings_repository import UserSettingsRepository
    from beatneat.ui import activity_wiring
    from beatneat.ui.navigation_map import Workspace

    library = _Library(tmp_path)
    window = library.window(qtbot)
    # The Undo runs on the window's automation service, which reads the saved settings.
    with window._session_factory.begin() as session:
        UserSettingsRepository(session).save(window._user_settings)
    _checked(qtbot, window)
    library.move()
    late = library.lists / "Late.m3u8"
    late.write_text("#EXTM3U\n../Artist/Album/Old Song.mp3\n", encoding="utf-8")
    before = late.read_bytes()
    _checked(qtbot, window)
    monkeypatch.setattr(check_module, "confirm_write", lambda _parent, _spec, **_options: True)
    _previewed(qtbot, window)
    assert late.read_bytes() != before

    build_page(window, Workspace.ACTIVITY)
    activity = window.activity_controller
    entries, _runs, _older = _workflow_entries(window._session_factory)
    (row,) = [entry for entry in entries if entry.undo_operation is not None]
    assert activity.can_undo(row)
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec, **_options: object) -> bool:
        asked.append(spec)
        return True

    monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
    activity.undo(row)
    qtbot.waitUntil(lambda: not activity.busy, timeout=30_000)

    assert len(asked) == 1
    assert late.read_bytes() == before
    entries, _runs, _older = _workflow_entries(window._session_factory)
    (done,) = [entry for entry in entries if entry.operation_ids == row.operation_ids]
    assert done.outcome == "undone" and not activity.can_undo(done)


def test_leave_unchanged_takes_the_playlists_off_the_list(qtbot: Any, tmp_path: Path) -> None:
    library = _Library(tmp_path)
    window = library.window(qtbot)
    _checked(qtbot, window)
    library.move()
    late = library.lists / "Late.m3u8"
    late.write_text("#EXTM3U\n../Artist/Album/Old Song.mp3\n", encoding="utf-8")
    before = late.read_bytes()
    _checked(qtbot, window)
    banner = window.banners.area.banner(CATCH_UP_KEY)
    assert banner is not None

    banner.action_buttons()[1].click()
    qtbot.waitUntil(lambda: window.banners.area.banner(CATCH_UP_KEY) is None, timeout=30_000)

    assert window.banners.area.banner(CATCH_UP_KEY) is None
    assert playlist_index_for(window._session_factory).catch_up() == ()
    assert late.read_bytes() == before


def test_check_now_says_why_it_cannot_run(qtbot: Any, tmp_path: Path) -> None:
    library = _Library(tmp_path)
    window = library.window(qtbot, playlist_index_enabled=False)
    assert not window.playlist_check_controller.check_now()
    assert not window.playlist_check_controller.job.active()


def test_playlist_check_names_the_active_job_and_reenables_after_it_finishes(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _Library(tmp_path).window(qtbot)
    controller = window.playlist_check_controller
    button = window.settings_workspace.find_control("playlistCheckNowButton")
    group = controller._group()
    assert button is not None and group is not None

    window.scan_controller.job.thread = QThread(window)
    try:
        qtbot.waitUntil(lambda: not button.isEnabled(), timeout=3000)
        assert "scanning" in group.playlist_check_blocked.text().casefold()
        assert not controller.check_now()
        assert "scanning" in window.status_label.text().casefold()
    finally:
        window.scan_controller.job.thread = None

    qtbot.waitUntil(button.isEnabled, timeout=3000)
    assert not group.playlist_check_blocked.text()


def test_an_asked_check_steps_aside_for_other_work_and_starts_again_when_quiet(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = _Library(tmp_path)
    for number in range(30):
        (library.root / f"Folder {number}").mkdir()
    window = library.window(qtbot)
    controller = window.playlist_check_controller
    index = playlist_index_for(window._session_factory)
    listing = threading.Event()

    def slow_listing(path: str):  # type: ignore[no-untyped-def]
        listing.set()
        time.sleep(0.05)
        return list_folder(path)

    monkeypatch.setattr(index, "_lister", slow_listing)
    busy = [False]
    monkeypatch.setattr(controller, "window_busy", lambda: busy[0])
    monkeypatch.setattr(check_module, "_ASKED_AGAIN_MS", 100)
    controller._again.setInterval(100)
    controller._watch.setInterval(50)

    assert controller.check_now()
    qtbot.waitUntil(listing.is_set, timeout=10_000)
    busy[0] = True
    qtbot.waitUntil(lambda: controller.job.thread is None, timeout=30_000)
    # Out of sight: not a pause the person asked for, and asked again later.
    assert controller.last_outcome is not None and controller.last_outcome.state == "paused"
    assert not controller.job.active() and controller.job.state != "paused"
    assert controller._again_reason == "asked"
    assert index.whole_check_ns() is None

    # The window is quiet again: the check starts again and finishes.
    busy[0] = False
    qtbot.waitUntil(
        lambda: (
            controller.last_outcome is not None
            and controller.last_outcome.state == "done"
            and controller.job.thread is None
        ),
        timeout=30_000,
    )
    assert index.whole_check_ns() is not None


def test_the_window_closes_once_the_check_it_waited_for_has_paused(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.10: "Pausing the check for new playlists before exit..." was said, and it stayed open."""

    library = _Library(tmp_path)
    window = library.window(qtbot)
    controller = window.playlist_check_controller
    listing, asked = threading.Event(), threading.Event()

    def held_listing(path: str):  # type: ignore[no-untyped-def]
        listing.set()
        assert asked.wait(20)
        return list_folder(path)

    monkeypatch.setattr(playlist_index_for(window._session_factory), "_lister", held_listing)
    window.show()
    assert controller.check_now()
    qtbot.waitUntil(listing.is_set, timeout=10_000)
    assert not window.close() and window.isVisible()
    assert "before exit" in window.status_label.text()
    asked.set()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=30_000)
    assert controller.job.thread is None and not window._close_after_scan


def test_the_notice_and_confirmation_words() -> None:
    items = (("C:/Music/Lists/A.m3u8", {}), ("C:/Music/Lists/B.m3u8", {}))
    notice = catch_up_notice(items, lambda: None, lambda: None)
    assert notice.text.startswith("2 playlists still name a moved song's old place.")
    assert notice.health_notice and notice.name == "playlistCatchUpBanner"
    assert catch_up_notice(items, lambda: None, lambda: None).state == notice.state
    assert catch_up_notice(items[:1], lambda: None, lambda: None).state != notice.state
    spec = catch_up_confirmation(
        {
            "playlists": [
                {
                    "path": "C:/Music/Lists/A.m3u8",
                    "entries": [{"line": 3, "before": "Old.mp3", "after": "New.mp3"}],
                },
                {
                    "path": "C:/Music/Lists/B.m3u8",
                    "entries": [{"line": 1, "before": "Old.mp3", "after": "New.mp3"}],
                },
            ],
            "playlist_problems": [
                {"path": "C:/Music/Lists/C.m3u8", "reason": "The playlist could not be read."}
            ],
        }
    )
    assert spec.title == "Catch up 2 playlists"
    assert spec.button_label == spec.title
    assert "Catch up" in notice.actions[0].tooltip and "Apply" not in notice.actions[0].tooltip
    guide = Path(__file__).resolve().parents[2] / "docs/user-guide/review-and-apply.md"
    section = guide.read_text(encoding="utf8").split("**Playlists to catch up.**")[1]
    assert f"**{spec.button_label}**" in section and "**Catch up 1 playlist**" in section
    assert [row.track for row in spec.rows] == ["A.m3u8", "B.m3u8"]
    assert spec.problems == ("C.m3u8: The playlist could not be read. It stays on the list.",)
    assert spec.reversibility.startswith("Undo in Activity puts each playlist back")
    for text in (spec.title, spec.summary, *spec.steps, *spec.problems, notice.text):
        assert "index" not in text.casefold() and "_" not in text
