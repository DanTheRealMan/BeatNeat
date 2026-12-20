"""0.8.15: what popped up without a click waits in the shell's banner area.

Example: when the desktop opened, two modal pop-ups came before the window was
usable: "Cache volume is nearly full" and the read-only notice with Take over writing…. They are
banners now (``ui/shell_banners.py``, ``ui/window_banners.py``): below the top bar, never amber,
up to two actions and Dismiss, newest on top with at most three shown, dismissed until the state
changes, and gone with the window. Problems from background work are banners too; successes are
completion messages. Everything here is synthetic: temporary databases, a fake lease and a fake
cache volume.

0.8.17: the read-only banner is a warning (the Blocked badge's red
edge, the padlock and its actions kept); the cache banner warns below 15 % free and turns red
below 5 % (``cache_space_warning_percent``, ``cache_space_danger_percent``, machine-local),
showing again at 15, 10, 5, 2 and 1 %; the banner area spans the workspace only (below the top
bar, beside the navigation rail and the side panels).

0.8.62: the banners no longer stack over the pages. Each
workspace's title row has a Needs you button (``ui/needs_you.py``) whose list holds every banner
with its actions and Dismiss; Home lists them in Configuration and health. The list opens over
the workspace only, like the area did.
"""

from __future__ import annotations

import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QPushButton, QWidget

from beatneat.application.cache_maintenance import CacheMaintenanceService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.action_availability import WriterOffer
from beatneat.ui.desktop_writer import DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.shell_banners import (
    MAX_VISIBLE,
    Banner,
    BannerAction,
    BannerArea,
    BannerSpec,
    split_detail,
)
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme
from beatneat.ui.window_banners import (
    CACHE_SPACE_STEPS,
    cache_space_step,
    cache_space_steps,
    cache_space_thresholds,
)
from beatneat.ui.writer_takeover import API_SERVER_KIND

SERVER = LeaseHolder(API_SERVER_KIND, 4242, f"{socket.gethostname()}:4242:abcd1234")


def _flush(qtbot: Any, ms: int = 20) -> None:
    QCoreApplication.processEvents()
    qtbot.wait(ms)


def _spec(key: str, **values: Any) -> BannerSpec:
    values.setdefault("tone", "warning")
    values.setdefault("title", f"Banner {key}")
    return BannerSpec(key=key, **values)


@pytest.fixture
def area(qtbot: Any) -> Iterator[BannerArea]:
    host = QWidget()
    qtbot.addWidget(host)
    banners = BannerArea(host)
    host.resize(900, 600)
    host.show()
    yield banners
    host.close()


# -- the component ------------------------------------------------------------------------------


def test_banners_stack_newest_on_top_three_shown_then_n_more(qtbot: Any, area: BannerArea) -> None:
    assert area.isHidden()  # nothing to say: no height taken
    for index in range(5):
        area.show_banner(_spec(f"b{index}"))

    assert area.keys() == ("b4", "b3", "b2", "b1", "b0")  # newest first
    assert [banner.key for banner in area.shown_banners()] == ["b4", "b3", "b2"]
    assert len(area.shown_banners()) == MAX_VISIBLE
    assert not area.more_button.isHidden() and area.more_button.text() == "2 more"

    area.more_button.click()
    assert len(area.shown_banners()) == 5 and area.more_button.text() == "Show fewer"
    area.more_button.click()
    assert len(area.shown_banners()) == 3

    area.dismiss("b4")
    area.dismiss("b3")
    assert len(area.shown_banners()) == 3 and area.more_button.isHidden()


def test_a_banner_has_an_icon_a_sentence_two_actions_at_most_and_dismiss(
    qtbot: Any, area: BannerArea
) -> None:
    ran: list[str] = []
    banner = area.show_banner(
        _spec(
            "b",
            tone="info",
            title="Read-only",
            text="Another process writes.\n\nMore about it.",
            actions=(
                BannerAction("First", lambda: ran.append("first"), name="firstAction"),
                BannerAction(
                    "Second", lambda: ran.append("second"), name="secondAction", dismisses=True
                ),
            ),
            icon="lock",
        )
    )
    assert banner is not None
    assert banner.icon.icon_name == "lock"
    assert banner.title_label.text() == "Read-only"
    # The first paragraph shows; Show details unfolds the rest in place.
    assert banner.text_label.text() == "Another process writes."
    assert banner.more_label.isHidden() and not banner.details_button.isHidden()
    banner.details_button.click()
    assert not banner.more_label.isHidden() and banner.more_label.text() == "More about it."
    assert banner.details_button.text() == "Hide details"

    first = banner.findChild(QPushButton, "firstAction")
    second = banner.findChild(QPushButton, "secondAction")
    assert first is not None and second is not None
    first.click()
    assert ran == ["first"] and area.banner("b") is banner
    second.click()  # an action that handles the condition dismisses the banner too
    assert ran == ["first", "second"] and area.banner("b") is None

    with pytest.raises(ValueError, match="at most two actions"):
        too_many = tuple(BannerAction(label, list) for label in ("1", "2", "3"))
        _spec("c", actions=too_many)
    with pytest.raises(ValueError, match="tone"):
        _spec("c", tone="amber")


def test_dismissing_sticks_until_the_state_changes(qtbot: Any, area: BannerArea) -> None:
    area.show_banner(_spec("disk", state="below-10", text="8% free"))
    banner = area.banner("disk")
    assert banner is not None
    banner.dismiss_button.click()
    assert area.banner("disk") is None and area.is_dismissed("disk")

    # A refresh with the same state shows nothing.
    assert area.show_banner(_spec("disk", state="below-10", text="7% free")) is None
    assert area.banner("disk") is None
    # A new state (the next step) shows it again.
    assert area.show_banner(_spec("disk", state="below-5", text="4% free")) is not None
    assert area.banner("disk") is not None and not area.is_dismissed("disk")

    # The condition cleared: removed, and the dismissal forgotten.
    area.dismiss("disk")
    area.remove("disk")
    assert not area.is_dismissed("disk")
    assert area.show_banner(_spec("disk", state="below-5")) is not None


def test_showing_a_key_again_updates_it_in_place(qtbot: Any, area: BannerArea) -> None:
    first = area.show_banner(_spec("a", state="1", text="first"))
    area.show_banner(_spec("b"))
    same = area.show_banner(_spec("a", state="1", text="second"))
    assert same is first and same is not None and same.text() == "second"
    assert area.keys() == ("b", "a")  # a refresh keeps its place
    area.show_banner(_spec("a", state="2", text="third"))
    assert area.keys() == ("a", "b")  # a new state is news: on top again


def test_escape_dismisses_the_focused_banner_and_shutdown_refuses_new_ones(
    qtbot: Any, area: BannerArea
) -> None:
    banner = area.show_banner(_spec("a"))
    assert banner is not None
    banner.setFocus()
    QTest.keyClick(banner, Qt.Key.Key_Escape)
    assert area.banner("a") is None

    area.show_banner(_spec("b"))
    area.shutdown()
    assert area.banners() == () and area.isHidden()
    assert area.show_banner(_spec("c")) is None


def test_long_details_fold_after_their_first_sentence() -> None:
    assert split_detail("Short.") == ("Short.", "")
    long_text = "First sentence. " + "word " * 80
    first, rest = split_detail(long_text)
    assert first == "First sentence." and rest.startswith("word")


def test_banner_tones_come_from_the_design_system_and_never_amber() -> None:
    for theme, tokens in THEME_TOKENS.items():
        sheet = stylesheet_for_theme(theme)
        blocks = [block for block in sheet.split("}") if "shellBanner" in block]
        banner_rules = " ".join(blocks).lower()
        assert banner_rules, theme
        for tone in ("info", "warning", "danger"):
            assert f'qframe[shellbanner="true"][tone="{tone}"]' in banner_rules
        # Amber's fills, hover, text and soft fill (its label colour on amber is plain white).
        amber = {
            tokens[key].lower()
            for key in ("write_danger", "write_danger_hover", "write_text", "write_soft")
        }
        assert amber, theme
        for colour in amber:
            assert colour not in banner_rules, (theme, colour)


# -- the window: startup -------------------------------------------------------------------------


class _Lease:
    """A writer lease another process holds until the test frees it."""

    def __init__(self) -> None:
        self.held = False
        self.other_holder: str | None = SERVER.describe()
        self.other_holder_record: LeaseHolder | None = SERVER
        self.on_acquired: Callable[[bool], None] | None = None
        self.admit: Callable[[], None] | None = None
        self.free = False

    def start(self) -> bool:
        return False

    def acquire(self) -> bool:
        if self.held or not self.free:
            return self.held
        self.held = True
        self.other_holder = None
        self.other_holder_record = None
        if self.on_acquired is not None:
            self.on_acquired(False)
        return True

    def stop(self) -> None:
        self.held = False

    @contextmanager
    def exempt(self) -> Iterator[None]:
        yield


@dataclass
class _Cache:
    free: float

    def statistics(self) -> object:
        return SimpleNamespace(
            total_cache_bytes=1024,
            record_count=2,
            cache_file_count=1,
            disk_free_percent=self.free,
        )

    def disk_free_percent(self) -> float:
        return self.free


def _modal_dialogs() -> list[QWidget]:
    return [
        widget
        for widget in QApplication.topLevelWidgets()
        if isinstance(widget, (QDialog, QMessageBox)) and widget.isVisible()
    ]


@pytest.mark.parametrize("replaced", [True, False])
def test_an_ignored_setting_gets_one_quiet_line_in_the_desktop(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replaced: bool
) -> None:
    from beatneat import environment_names
    from beatneat.ui import folder_choice

    opened = []
    monkeypatch.setattr(environment_names, "_notice_state", None)
    monkeypatch.setattr(folder_choice, "inform_desktop", lambda *a, **kw: opened.append(a))
    for suffix in ("SQLITE_LIBRARY", "WORKER_PROCESSES_CAP"):
        monkeypatch.setenv("MP3_CLEANER_" + suffix, "<private-setting>")
        if replaced:
            monkeypatch.setenv("BEATNEAT_" + suffix, "")
        else:
            monkeypatch.delenv("BEATNEAT_" + suffix, raising=False)
    assert environment_names.startup_allowed(desktop=True)
    assert not opened
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.show()
    try:
        _flush(qtbot)
        lines = window.findChildren(QLabel, "ignoredSettingReminder")
        assert len(lines) == (0 if replaced else 1)
        if not replaced:
            [line] = lines
            assert line.isVisible() and line.wordWrap()
            assert line.property("typeStyle") == "caption"
            assert line.textFormat() == Qt.TextFormat.PlainText
            assert "MP3_CLEANER_" in line.text() and "BEATNEAT_" in line.text()
            assert "private-setting" not in line.text()
            assert line.accessibleName() == line.text()
        assert environment_names.take_desktop_reminder() is None
        assert not opened and not _modal_dialogs()
    finally:
        window.close()


def test_no_modal_dialog_opens_at_startup_read_only_with_a_full_cache_volume(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The desktop's start (``ui/app.py``) with another holder and C: at 92 % used."""

    opened: list[str] = []
    for name in ("warning", "information", "critical", "question"):
        monkeypatch.setattr(
            QMessageBox, name, lambda *_args, kind=name, **_kwargs: opened.append(kind)
        )
    monkeypatch.setattr(QMessageBox, "exec", lambda box: opened.append(box.windowTitle()) or 0)
    monkeypatch.setattr(
        CacheMaintenanceService, "statistics", lambda _self: _Cache(8.0).statistics()
    )
    monkeypatch.setattr(CacheMaintenanceService, "disk_free_percent", lambda _self: 8.0)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory,
        user_settings=UserSettings(
            automation_token_file=str(tmp_path / "automation-api-token.txt"),
            automation_playback_token_file=str(tmp_path / "automation-api-playback-token.txt"),
        ),
        cache_dir=tmp_path / "cache",
        show_disk_alerts=True,
    )
    qtbot.addWidget(window)
    try:
        writer = DesktopWriter(_Lease(), recover=lambda: 0, start_thread=lambda _target: None)
        assert writer.start() is False
        window.attach_database_writer(writer)
        window.show()
        window.show_read_only_notice()  # what ui/app.py calls for a read-only start
        qtbot.waitUntil(lambda: window.banners.banner("cache-space") is not None, timeout=5000)
        _flush(qtbot, 100)

        assert opened == []
        assert _modal_dialogs() == []
        assert QApplication.activeModalWidget() is None
        read_only = window.banners.banner("writer")
        cache = window.banners.banner("cache-space")
        assert read_only is not None and cache is not None
        assert read_only.objectName() == "readOnlyStartupNotice" and read_only.tone == "warning"
        assert read_only.icon.icon_name == "lock"
        assert [button.text() for button in read_only.action_buttons()] == ["Check the server"]
        assert cache.tone == "warning" and "92.0% used" in cache.text()
        assert [button.text() for button in cache.action_buttons()] == [
            "Open cache settings",
            "Show disk space",
        ]
        # Home shows the notices inline. 0.8.62: nothing stacks over Library either; its title
        # row's Needs you button opens both notices, with their actions.
        assert not window.banners.area.isVisible()
        assert any(
            "92.0% used" in label.text() for label in window.home_workspace.findChildren(QLabel)
        )
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        _flush(qtbot)
        assert not window.banners.area.isVisible()
        button = window.needs_you.button_in(window.workspace_stack.currentWidget())
        assert button is not None and button.isVisible()
        assert button.property("needsLevel") == "attention"
        window.needs_you.open_panel(button)
        _flush(qtbot)
        assert {"writer", "cache-space"} <= {b.key for b in window.needs_you.panel.banners()}
        _assert_spans_the_workspace(window)
        window.needs_you.close_panel()
        # The "Read-only" title and chip stay.
        assert window.windowTitle().endswith("Read-only")
        assert window.top_bar.writer_chip.text() == "Read-only"
    finally:
        window.close()


@pytest.mark.parametrize("defer", (False, True))
def test_the_cache_banners_actions_open_the_settings(
    qtbot: Any, tmp_path: Path, defer: bool
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, defer_startup_work=defer)
    qtbot.addWidget(window)
    window.show()
    try:
        window._cache_maintenance = _Cache(4.0)  # type: ignore[assignment]
        window.maintenance_controller.refresh_cache_status(show_alert=True)
        qtbot.waitUntil(lambda: window.banners.banner("cache-space") is not None, timeout=5000)
        banner = window.banners.banner("cache-space")
        assert banner is not None
        retention = banner.findChild(QPushButton, "cacheSpaceRetentionButton")
        disk = banner.findChild(QPushButton, "cacheSpaceDiskButton")
        assert retention is not None and disk is not None

        if defer:
            assert window.findChild(QWidget, "diskFreePercentIndicator") is None
        disk.click()
        _flush(qtbot)
        assert window.navigation.currentRow() == Workspace.SETTINGS
        assert window.settings_workspace.current_group() == "library"
        assert window.settings_controls.disk_free_indicator.isVisible()
        assert window.settings_controls.disk_free_indicator.format() == "Disk free · 4.0%"

        window.navigation.setCurrentRow(Workspace.HOME)
        retention.click()
        _flush(qtbot)
        assert window.navigation.currentRow() == Workspace.SETTINGS
        assert window.focusWidget() is window.settings_controls.cache_ttl_setting
        # The actions leave the banner: the volume is still nearly full.
        assert window.banners.banner("cache-space") is banner
    finally:
        window.close()


def test_the_read_only_banners_take_over_writing_starts_the_existing_flow(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory,
        user_settings=UserSettings(
            automation_token_file=str(tmp_path / "automation-api-token.txt"),
            automation_playback_token_file=str(tmp_path / "automation-api-playback-token.txt"),
        ),
    )
    qtbot.addWidget(window)
    started: list[bool] = []
    monkeypatch.setattr(
        window.writer_lease_controller._writer_takeover_runner,
        "start",
        lambda *_a: started.append(True),
    )
    try:
        writer = DesktopWriter(_Lease(), recover=lambda: 0, start_thread=lambda _target: None)
        writer.start()
        window.attach_database_writer(writer)
        window.show()
        window.writer_lease_controller._show_server_connection(SERVER.holder, True, "")
        banner = window.banners.banner("writer")
        assert banner is not None
        button = banner.findChild(QPushButton, "readOnlyTakeOverButton")
        assert button is not None
        button.click()
        assert started == [True]  # the status read of Take over writing… (a background task)
    finally:
        window.close()


# -- dismissal and state -------------------------------------------------------------------------


@dataclass
class _Writer:
    state: str = "read_only"
    holder: str | None = "automation API server (process 4242)"
    recovery_error: str | None = None


def test_every_page_lists_every_notice_in_its_needs_you_list(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.62: the general notices Home carries no longer leave Library and Review out: no page
    stacks them over its content, and every page's Needs you list holds them all."""

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(1366, 900)
    destinations: list[tuple[str, str]] = []
    announcements: list[str] = []
    monkeypatch.setattr(
        window,
        "_open_documented_setting",
        lambda group, control: destinations.append((group, control)),
    )
    monkeypatch.setattr(
        "beatneat.ui.shell_banners.announce",
        lambda _widget, message: announcements.append(message),
    )
    try:
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        banners = window.banners
        area = banners.area
        hub = window.needs_you
        banners.cache_space(8.0, alert=True)
        banners.provider_credentials(
            {"rejected": [{"provider": "acoustid", "label": "AcoustID", "reason": "Rejected"}]}
        )
        banners.crash_report()
        # 0.8.61 (recovery-resolve): the notice names its entries and offers Check and resolve.
        recovery = SimpleNamespace(total=1, projection_blocked=0, recovery_required=1, items=())
        banners.recovery_attention(recovery, lambda: None, lambda: None)
        health_keys = {
            "cache-space",
            "provider-key:acoustid",
            "crash-report",
            "transaction-recovery",
        }
        assert health_keys <= set(area.keys())
        assert not area.isVisible() and area.folded_count == 0 and area.in_list
        assert len(announcements) == 4  # screen readers still hear each one
        library = hub.button_in(window.workspace_stack.currentWidget())
        assert library is not None and library.isVisible()
        # Three warnings (the crash report is for information); the window's own checks may
        # add to the count once Home's status read lands.
        assert library.full_text.endswith("need you · 3 new")
        assert {"cache-space", "provider-key:acoustid", "transaction-recovery"} <= {
            banner.key for banner in area.banners() if banner.tone == "warning"
        }

        window.open_albums(None)
        assert window.library_workspace.library_view == "albums"
        assert library.isVisible() and not area.isVisible()
        window.navigation.setCurrentRow(Workspace.REVIEW)
        banners.cache_space(4.0, alert=False)  # stronger: a failure now
        writer = _Writer()
        banners.follow_writer(writer, WriterOffer.TAKE_OVER)
        banners.problem("Review Apply failed", "The file changed after preview.")
        review = hub.button_in(window.workspace_stack.currentWidget())
        assert review is not None and review.property("needsLevel") == "failed"
        hub.open_panel(review)
        _flush(qtbot)
        # Every notice is in the list (a rejected key the window's own key check cleared
        # meanwhile has gone from the notices too).
        listed = {banner.key for banner in hub.panel.banners()}
        assert listed == set(area.keys())
        assert (health_keys - {"provider-key:acoustid"}) | {
            "writer",
            "problem:Review Apply failed",
        } <= listed
        assert area.more_button.isHidden()
        hub.close_panel()

        window.navigation.setCurrentRow(Workspace.HOME)
        assert not area.isVisible()
        panel = window.home_workspace._configuration
        need = next(
            row
            for row in panel.need_rows()
            if row.fact and row.fact.destination == "banner:cache-space"
        )
        assert need.fact is not None and "4.0% free" in need.fact.why
        need.fix_button.click()
        assert destinations == [("library", "cacheTtlDaysComboBox")]
    finally:
        window.close()


def test_startup_database_notices_and_page_problems_wait_in_every_pages_list(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(1366, 900)
    try:
        window.show()
        area = window.banners.area
        hub = window.needs_you
        window.show_startup_health_notice("Database restore postponed", "Another writer.")
        window.show_startup_health_notice(
            "Making the database smaller needs attention", "The plan was not valid."
        )
        # A problem with a Plex sync started from this window is its own result.
        window.show_startup_notice(
            "Plex synchronization needs attention", "1 track remains unmatched.", warning=True
        )
        titles = {
            "Database restore postponed",
            "Making the database smaller needs attention",
            "Plex synchronization needs attention",
        }
        for workspace in (Workspace.LIBRARY, Workspace.REVIEW, Workspace.ACTIVITY):
            window.navigation.setCurrentRow(workspace)
            _flush(qtbot)
            assert not area.isVisible()
            button = hub.button_in(window.workspace_stack.currentWidget())
            assert button is not None and button.isVisible()
            assert titles <= set(hub.summary.titles)
            hub.open_panel(button)
            _flush(qtbot)
            assert {banner.title() for banner in hub.panel.banners()} == titles
            hub.close_panel()

        window.navigation.setCurrentRow(Workspace.HOME)
        _flush(qtbot)
        needs = {
            row.fact.label
            for row in window.home_workspace._configuration.need_rows()
            if row.fact is not None
        }
        assert titles <= needs
    finally:
        window.close()


def test_a_dismissed_read_only_banner_returns_only_when_the_lease_is_lost_again(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        banners = window.banners
        writer = _Writer()
        route = WriterOffer.TAKE_OVER
        banners.follow_writer(writer, route)
        banner = banners.banner("writer")
        assert banner is not None
        banner.dismiss()
        for _refresh in range(3):  # periodic refreshes, progress updates
            banners.follow_writer(writer, route)
        assert banners.banner("writer") is None

        writer.state = "ready"  # regained
        banners.follow_writer(writer, route)
        assert banners.banner("writer") is None
        writer.state = "read_only"  # lost again
        banners.follow_writer(writer, route)
        assert banners.banner("writer") is not None

        # A failed recovery is news too: a danger banner even after a dismissal.
        banners.banner("writer").dismiss()  # type: ignore[union-attr]
        writer.state = "recovery_failed"
        writer.recovery_error = "OSError"
        banners.follow_writer(writer, route)
        failed = banners.banner("writer")
        assert failed is not None and failed.tone == "danger" and "(OSError)" in failed.text()
    finally:
        window.close()


def test_a_regained_lease_removes_the_read_only_banner(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        lease = _Lease()
        threads: list[Callable[[], None]] = []
        writer = DesktopWriter(lease, recover=lambda: 0, start_thread=threads.append)
        writer.start()
        window.attach_database_writer(writer)
        assert window.banners.banner("writer") is not None
        lease.free = True
        assert writer.check_change() is not None  # took the lease; recovery runs first
        _flush(qtbot)
        threads[0]()
        _flush(qtbot)
        assert writer.state == "ready"
        assert window.banners.banner("writer") is None
    finally:
        window.close()


def test_the_cache_banner_returns_only_below_the_next_step(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        cache = _Cache(16.0)  # above the 15 % warning: nothing
        window._cache_maintenance = cache  # type: ignore[assignment]
        window.maintenance_controller.refresh_cache_status(show_alert=True)
        assert window.banners.banner("cache-space") is None

        cache.free = 12.0  # below 15 %: a warning
        window.banners.check_free_space()
        banner = window.banners.banner("cache-space")
        assert banner is not None and banner.tone == "warning"
        banner.dismiss()

        cache.free = 11.0  # still below 15 %: the periodic check brings nothing back
        window.banners.check_free_space()
        window.maintenance_controller.refresh_cache_status(show_alert=False)
        assert window.banners.banner("cache-space") is None

        cache.free = 8.0  # below the next step (10 %)
        window.banners.check_free_space()
        banner = window.banners.banner("cache-space")
        assert banner is not None and banner.tone == "warning" and "8.0% free" in banner.text()
        banner.dismiss()

        cache.free = 4.0  # below 5 %: shown again, a danger banner
        window.banners.check_free_space()
        banner = window.banners.banner("cache-space")
        assert banner is not None and banner.tone == "danger" and "4.0% free" in banner.text()

        cache.free = 1.5  # below 2 %: still red
        window.banners.check_free_space()
        assert window.banners.banner("cache-space").tone == "danger"  # type: ignore[union-attr]

        cache.free = 30.0  # space freed: the banner goes
        window.banners.check_free_space()
        assert window.banners.banner("cache-space") is None
    finally:
        window.close()


def test_cache_space_steps() -> None:
    assert CACHE_SPACE_STEPS == (15.0, 10.0, 5.0, 2.0, 1.0)
    assert cache_space_step(15.0) is None
    assert cache_space_step(14.9) == 15.0
    assert cache_space_step(9.9) == 10.0
    assert cache_space_step(4.9) == 5.0
    assert cache_space_step(1.5) == 2.0
    assert cache_space_step(0.2) == 1.0
    # Other thresholds: the warning and the danger shares are steps of their own.
    assert cache_space_steps(20, 8) == (20.0, 15.0, 10.0, 8.0, 5.0, 2.0, 1.0)
    assert cache_space_steps(12, 3) == (12.0, 10.0, 5.0, 3.0, 2.0, 1.0)
    assert cache_space_step(19.0, 20, 8) == 20.0
    assert cache_space_step(16.0, 15, 5) is None
    # The danger share never counts above the warning share.
    assert cache_space_thresholds(UserSettings()) == (15.0, 5.0)
    assert cache_space_thresholds(
        UserSettings(cache_space_warning_percent=10, cache_space_danger_percent=30)
    ) == (10.0, 10.0)


def test_the_thresholds_are_settings(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory,
        user_settings=UserSettings(cache_space_warning_percent=25, cache_space_danger_percent=12),
    )
    qtbot.addWidget(window)
    try:
        cache = _Cache(22.0)
        window._cache_maintenance = cache  # type: ignore[assignment]
        window.maintenance_controller.refresh_cache_status(show_alert=True)
        banner = window.banners.banner("cache-space")
        assert banner is not None and banner.tone == "warning"
        cache.free = 11.0
        window.banners.check_free_space()
        assert window.banners.banner("cache-space").tone == "danger"  # type: ignore[union-attr]
        controls = window.settings_controls.cache_space_settings
        assert controls.warning.value() == 25 and controls.danger.value() == 12
        assert controls.warning.objectName() == "cacheSpaceWarningPercentSpinBox"
    finally:
        window.close()


def _assert_spans_the_workspace(window: MainWindow) -> None:
    """0.8.62: the Needs you list (which holds the banners): below the top bar and the button,
    over the workspace stack, beside the rail and the side panels (never under the rail)."""

    central = window.centralWidget()
    panel_shown = window.needs_you.panel

    def rect(widget: QWidget) -> Any:
        top_left = widget.mapTo(central, widget.rect().topLeft())
        return widget.rect().translated(top_left)

    assert panel_shown.isVisible()
    shown = rect(panel_shown)
    stack = rect(window.workspace_stack)
    rail = rect(window.navigation_panel)
    assert shown.top() >= rect(window.top_bar).bottom()
    assert stack.left() <= shown.left() and shown.right() <= stack.right()
    assert shown.bottom() <= stack.bottom()
    assert shown.left() > rail.right()
    for panel in (window.help_panel, window.assistant_panel):
        if panel.isVisible():
            assert shown.right() < rect(panel).left()


@pytest.mark.parametrize("width", [1366, 1024])
def test_the_banners_list_spans_the_workspace_only(qtbot: Any, tmp_path: Path, width: int) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(width, 768)
    window.show()
    qtbot.waitExposed(window)
    hub = window.needs_you

    def open_list() -> None:
        button = hub.button_in(window.workspace_stack.currentWidget())
        assert button is not None and button.isVisible()
        hub.open_panel(button)
        _flush(qtbot)
        assert [banner.title() for banner in hub.panel.banners()] == ["Plex sync failed"]
        _assert_spans_the_workspace(window)
        hub.close_panel()

    try:
        window.banners.problem("Plex sync failed", "The server did not answer.")
        _flush(qtbot)
        for workspace in Workspace:
            item = window.navigation.item(int(workspace))
            if item is None or item.isHidden():
                continue
            window.navigation.setCurrentRow(workspace)
            _flush(qtbot)
            assert not window.banners.area.isVisible()  # nothing stacks over a page
            if workspace is Workspace.HOME:
                # Home displays the same notices inline and has no Needs you button.
                assert hub.button_in(window.home_workspace) is None
                assert any(
                    label.text() == "Plex sync failed"
                    for label in window.home_workspace.findChildren(QLabel)
                )
                continue
            open_list()
        window.guidance.toggle_help()
        _flush(qtbot, 300)
        assert window.help_panel.isVisible()
        open_list()
        window.guidance.toggle_help()
        _flush(qtbot, 300)
        window.assistant.open()
        _flush(qtbot, 300)
        assert window.assistant_panel.isVisible()
        open_list()
        window.assistant.toggle()
        _flush(qtbot, 300)
        window.job_surface_controller.toggle_navigation_panel()  # the rail collapsed to icons
        _flush(qtbot, 300)
        open_list()
    finally:
        window.close()


def test_a_window_without_disk_alerts_shows_no_cache_banner(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window._cache_maintenance = _Cache(3.0)  # type: ignore[assignment]
        window.maintenance_controller.refresh_cache_status(show_alert=False)
        assert window.banners.banner("cache-space") is None
        assert not window.banners.space_timer.isActive()
    finally:
        window.close()


# -- lifetime ------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["close", "delete"])
def test_banners_stop_their_timer_and_go_when_the_window_closes(
    qtbot: Any, tmp_path: Path, how: str
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window._cache_maintenance = _Cache(5.5)  # type: ignore[assignment]
    window.maintenance_controller.refresh_cache_status(show_alert=True)
    banners = window.banners
    timer = banners.space_timer
    assert timer.isActive() and banners.banner("cache-space") is not None

    if how == "close":
        window.close()
        assert not timer.isActive()
        assert banners.area.banners() == ()
        # Later results show nothing on a closed window.
        assert banners.problem("Late", "a result after the close") is None
        assert banners.cache_space(1.0, alert=True) is None
    else:
        window._shut_down_components()  # what a deletion without a close runs
        assert not timer.isActive() and banners.area.banners() == ()
        window.close()


# -- background problems and successes ----------------------------------------------------------


def test_a_jobs_problem_is_a_banner_and_a_repeat_updates_it(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window._show_operation_warning("Artwork transaction failed", "First.")
        window._show_operation_warning("Artwork transaction failed", "Second.")
        problems = [
            banner
            for banner in window.banners.area.banners()
            if banner.objectName() == "operationProblemBanner"
        ]
        assert len(problems) == 1 and problems[0].text() == "Second."
        assert problems[0].tone == "danger"  # a failure: the Failed badge's red
        window._show_operation_warning("Apply refused before any write", "Changed on disk.")
        refused = window.banners.banner("problem:Apply refused before any write")
        assert refused is not None and refused.tone == "warning"
        assert not window._operation_message_boxes and window.findChildren(QMessageBox) == []
    finally:
        window.close()


def test_a_notice_is_a_banner_when_it_warns_and_a_completion_message_otherwise(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window.show_startup_notice("Database restored", "From a verified backup.", warning=False)
        assert window.banners.area.banners() == ()
        assert [toast.message.title for toast in window.toast_host.toasts] == ["Database restored"]

        window.show_startup_notice("Database restore postponed", "Another writer.", warning=True)
        [banner] = window.banners.area.banners()
        assert banner.title() == "Database restore postponed" and banner.tone == "warning"
        assert window.findChildren(QMessageBox) == []
    finally:
        window.close()


def test_a_refusal_that_answers_a_click_stays_a_box(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        window.library_delete_controller.start_recoverable_library_delete(())
        _flush(qtbot)
        boxes = [box for box in window.findChildren(QMessageBox) if box.isVisible()]
        assert [box.windowTitle() for box in boxes] == ["No files selected"]
        assert window.banners.area.banners() == ()
        for box in boxes:
            box.close()
    finally:
        window.close()


def test_a_finished_coverage_check_is_a_banner_with_its_scan(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    scanned: list[list[Any]] = []
    monkeypatch.setattr(
        window.scan_controller, "start_scan_scope", lambda roots, *_a, **_k: scanned.append(roots)
    )
    music = tmp_path / "Music"
    music.mkdir()
    try:
        result = {
            "complete": True,
            "summary": "2 files are never in the Library.",
            "missing": {"count": 2, "by_extension": {".mp3": 2}, "folders": [], "samples": []},
            "next_steps": [
                {
                    "operation": "library.scan",
                    "arguments": {"roots": [str(music)], "recursive": True},
                    "note": "Scan the folder that holds them.",
                }
            ],
        }
        window.scan_controller._show_library_coverage_audit(result)
        banner = window.banners.banner("library-coverage")
        assert banner is not None and window.findChildren(QMessageBox) == []
        assert "2 files are never in the Library." in banner.text()
        scan = banner.findChild(QPushButton, "libraryCoverageScanButton")
        assert scan is not None
        scan.click()
        assert len(scanned) == 1 and window.banners.banner("library-coverage") is None

        window.scan_controller._show_library_coverage_audit(
            {"complete": True, "summary": "Nothing is missing.", "next_steps": []}
        )
        assert window.banners.banner("library-coverage") is None
        assert window.toast_host.toasts[-1].message.title == "Coverage check finished"
    finally:
        window.close()


def test_the_banner_is_a_banner_class_with_its_tone_property(qtbot: Any, area: BannerArea) -> None:
    banner = area.show_banner(_spec("x", tone="danger"))
    assert isinstance(banner, Banner)
    assert banner.property("shellBanner") is True and banner.property("tone") == "danger"
    banner.update_spec(_spec("x", tone="info"))
    assert banner.property("tone") == "info" and banner.icon.icon_name == "info"


def test_a_narrow_banner_puts_its_buttons_under_the_words(qtbot: Any, area: BannerArea) -> None:
    """0.8.17: beside the rail and a side panel a banner can be narrow; its buttons then take a
    row of their own under the words, at their full width, instead of being cut short."""

    banner = area.show_banner(
        _spec(
            "narrow",
            text="The cache volume is 88.0% used and only 12.0% free.",
            actions=(
                BannerAction("Open cache settings", lambda: None, name="narrowFirst"),
                BannerAction("Show disk space", lambda: None, name="narrowSecond"),
            ),
        )
    )
    assert banner is not None
    area.setFixedWidth(1400)
    _flush(qtbot, 100)
    assert not banner.stacked
    # Too narrow for the words and the buttons side by side, wide enough for the buttons' row.
    narrow = banner.buttons.sizeHint().width() + 120
    area.setFixedWidth(narrow)
    _flush(qtbot, 100)
    assert banner.stacked
    for button in banner.action_buttons():
        assert button.width() >= button.sizeHint().width()
        assert button.geometry().top() >= 0
    words_bottom = banner.text_label.mapTo(banner, banner.text_label.rect().bottomLeft()).y()
    buttons_top = banner.buttons.mapTo(banner, banner.buttons.rect().topLeft()).y()
    assert buttons_top >= words_bottom
    assert not banner.buttons_in_column
    # Narrower than the buttons' row: one under the other, each at its full width.
    area.setFixedWidth(banner.buttons.sizeHint().width() - 40)
    _flush(qtbot, 100)
    assert banner.stacked and banner.buttons_in_column
    first, second = banner.action_buttons()
    assert second.geometry().top() > first.geometry().top()
    for button in banner.action_buttons():
        assert button.width() >= button.sizeHint().width()
    area.setFixedWidth(1400)
    _flush(qtbot, 100)
    assert not banner.stacked and not banner.buttons_in_column


def test_banners_scroll_beyond_their_share_of_the_window(qtbot: Any, area: BannerArea) -> None:
    """0.8.17: in a short window the banners take at most MAX_HEIGHT_SHARE of its height and
    scroll, instead of being squeezed until their words and buttons overlap."""

    from beatneat.ui.shell_banners import MAX_HEIGHT_SHARE

    long_text = " ".join(["The cache volume is nearly full and needs attention."] * 6)
    for key in ("a", "b", "c"):
        area.show_banner(_spec(key, text=long_text))
    host = area.window()
    area.setFixedWidth(520)
    host.resize(900, 420)
    _flush(qtbot, 150)
    assert area.scroll_area.height() <= int(host.height() * MAX_HEIGHT_SHARE)
    assert area.scrolls
    for banner in area.shown_banners():
        assert banner.height() >= banner.minimumSizeHint().height()
    host.resize(900, 4000)
    area.setFixedWidth(1400)
    _flush(qtbot, 150)
    assert not area.scrolls
    area.shutdown()
    assert not area.fit_timer.isActive()
