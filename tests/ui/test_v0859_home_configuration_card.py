"""Home's Configuration and health card: needs first, then the checks in groups (0.8.59).

The "N need you" strip lists each need as a sentence,
with its age or deadline and one Fix button; the other checks follow under Library & storage,
Identification, Media servers and This computer. Needs are a red outline and failing checks a
solid red tile with a cross; nothing is amber.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QStyle,
    QVBoxLayout,
    QWidget,
)
from tests.ui.home_clock import freeze_home_clock, local_moment

from beatneat.application.database_maintenance import DatabaseBackupRecord
from beatneat.application.home_status import (
    HomeConfiguration,
    HomeProviderHealth,
    HomeRuntime,
    ProviderHealth,
    read_home_provider_health,
)
from beatneat.application.media_server_health import MediaServerHealth
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import shell_wiring
from beatneat.ui.home_configuration import configuration_rows
from beatneat.ui.home_configuration_panel import ConfigurationPanel
from beatneat.ui.home_configuration_styles import _CARD
from beatneat.ui.home_dashboard import STATUS_GROUPS, StatusRow, ordered_needs
from beatneat.ui.home_health_icons import ICON_SHAPES, icon_pixmap
from beatneat.ui.main_window import MainWindow
from beatneat.ui.shell_banners import BannerAction, BannerSpec

# The outage started last year, while the checks are only minutes old.
NOW = local_moment(2027, 1, 1, 1).astimezone(UTC)
GB = 1000**3


@pytest.fixture(autouse=True)
def _home_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    freeze_home_clock(monkeypatch, NOW)


def _configuration(**changes: Any) -> HomeConfiguration:
    base = HomeConfiguration(
        checked_at=NOW - timedelta(minutes=2),
        database_bytes=int(12.3 * GB),
        last_backup=DatabaseBackupRecord(NOW - timedelta(days=9, hours=3), 12 * GB, "0122"),
        backup_overdue=True,
        data_free_percent=63.0,
        library_free_percent=41.0,
        settings_profile="Recommended",
        settings_changes=4,
        assistant_label="Claude · claude-sonnet-4-6",
        recovery_bytes=196 * GB,
        recovery_limit_bytes=429 * GB,
        recovery_percent=45.7,
        recovery_near_limit=False,
        recovery_checked_at=NOW - timedelta(minutes=12),
        acoustid_key_configured=False,
        acoustid_days_left=36,
        acoustid_warning=True,
        fpcalc_version="1.6.2",
        fpcalc_outdated=False,
        fpcalc_available=True,
        newer_version=None,
        update_checked_at=NOW - timedelta(hours=2),
        backup_warning_days=7,
    )
    return replace(base, **changes)


def _providers(plex: ProviderHealth | None = None) -> HomeProviderHealth:
    return HomeProviderHealth(
        musicbrainz=ProviderHealth("ok", NOW - timedelta(minutes=4)),
        plex=plex or ProviderHealth("ok", NOW - timedelta(minutes=6)),
        other_servers=(MediaServerHealth("Jellyfin", "clear", NOW - timedelta(hours=1)),),
    )


RUNTIME = HomeRuntime(
    checked_at=NOW - timedelta(minutes=1),
    writer="desktop",
    writer_process_id=4812,
    server_version=None,
    server_started_at=None,
    runs=(),
    scheduled=(),
)
PLEX_DOWN = ProviderHealth(
    "unavailable", NOW - timedelta(minutes=3), since=NOW - timedelta(hours=2, minutes=48)
)


def _rows(
    configuration: HomeConfiguration | None = None, plex: ProviderHealth | None = None
) -> tuple[StatusRow, ...]:
    return configuration_rows(
        configuration or _configuration(),
        RUNTIME,
        _providers(plex),
        read_only=False,
        recovery_configured=True,
        plex_updates_waiting=3,
        now=NOW,
    )


def _row(rows: tuple[StatusRow, ...], label: str) -> StatusRow:
    return next(row for row in rows if row.label == label)


_HOSTS: list[QWidget] = []


def _panel(qtbot: Any, rows: tuple[StatusRow, ...], *, compact: bool = False) -> ConfigurationPanel:
    # In a host, as on Home: the card's own minimum (not its widest rows) bounds the host.
    host = QWidget()
    qtbot.addWidget(host)
    _HOSTS[:] = [host]  # keeps the host (and the card in it) alive for the test
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    panel = ConfigurationPanel()
    layout.addWidget(panel)
    layout.addStretch(1)
    host.resize(760, 1100)
    panel.set_compact(compact)
    panel.set_rows(rows)
    host.show()
    qtbot.waitExposed(panel)
    return panel


@pytest.mark.parametrize("height_quarter", [1, 2, 3])
def test_configuration_settles_with_an_as_needed_scrollbar(qtbot, height_quarter):
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    panel = ConfigurationPanel()
    panel.set_compact(False)
    panel.set_rows(_rows())
    scroll.setWidget(panel)
    fits = QSignalSpy(panel._width_timer.timeout)
    scrollbar = scroll.verticalScrollBar()
    extent = panel.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, panel)

    scroll.resize(1200, 1100)
    scroll.show()
    qtbot.waitExposed(scroll)
    qtbot.waitUntil(lambda: fits.count() > 0 and not panel._narrow)
    threshold = panel._wide_minimum
    wide_height = panel.minimumSizeHint().height()
    scroll.resize(threshold - 1, 1100)
    qtbot.waitUntil(lambda: panel._narrow)
    narrow_height = panel.minimumSizeHint().height()
    height = narrow_height + (wide_height - narrow_height) * height_quarter // 4
    assert narrow_height < height < wide_height

    scroll.resize(threshold + 100, height)
    qtbot.waitUntil(lambda: not panel._narrow and scrollbar.isVisible())
    busy = {}
    unexpected = {}
    for width in range(threshold, threshold + 21):
        scroll.resize(width, height)
        qtbot.wait(100)
        before = fits.count()
        qtbot.wait(1500)
        if ran := fits.count() - before:
            busy[width] = ran
        narrow = width < threshold + extent + 2
        shown = panel._narrow, scrollbar.isVisible()
        if shown != (narrow, not narrow) or panel.width() < panel.layout().minimumSize().width():
            unexpected[width] = shown

    geometry = f"{narrow_height=} {wide_height=} {height=} {threshold=} {extent=}"
    assert not busy, f"{geometry}. Fits per 1.5 seconds by width: {busy}"
    assert not unexpected, f"{geometry}. Unexpected forms or scrollbar states: {unexpected}"


# -- the facts ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "older"), [("0.7.1", "background server"), ("99.0.1", "desktop")]
)
def test_the_writing_need_keeps_the_version_refusal(version: str, older: str) -> None:
    from beatneat.application.upgrade_reservation import API_SERVER_KIND
    from beatneat.automation.desktop_versions import version_refusal

    runtime = replace(RUNTIME, writer=API_SERVER_KIND, server_version=version)
    rows = configuration_rows(
        _configuration(), runtime, None, read_only=True, recovery_configured=True
    )
    writing = _row(rows, "Writing")
    assert writing.why == writing.detail == version_refusal(version)
    assert f"The {older} is too old" in writing.why and "Update both" in writing.why
    assert writing.need == "This window is read-only"
    assert len([row for row in rows if "Update both" in row.why]) == 1


def test_a_server_this_window_stopped_is_no_trouble() -> None:
    """0.9.13: after Take over writing, Home said in red that the background server stopped."""

    runtime = replace(RUNTIME, writer="desktop", api_seen=True)

    def server(here: bool) -> StatusRow:
        return _row(
            configuration_rows(
                _configuration(),
                runtime,
                None,
                read_only=False,
                recovery_configured=True,
                stopped_here=here,
            ),
            "Server",
        )

    gone, taken = server(False), server(True)
    assert gone.need == "The background server stopped" and gone.failing
    assert not (taken.need or taken.failing or taken.action) and taken.tone == "neutral"
    assert "took writing over" in taken.detail and "Give writing back" in taken.detail


def test_each_need_says_what_why_when_and_how_to_fix_it() -> None:
    rows = _rows()
    backup = _row(rows, "Database backup")
    assert backup.need == "Database backup is overdue"
    assert backup.why == (
        "The last verified backup (12.0 GB) finished 9 days ago. Home asks for one every 7 days."
    )
    assert (backup.due, backup.action, backup.destination) == (
        "9 days old",
        "Create backup…",
        "backups",
    )
    assert backup.due_note.startswith("due since ")
    assert backup.due_at == NOW - timedelta(days=9, hours=3) + timedelta(days=7)
    key = _row(rows, "AcoustID user API key")
    assert key.need == "Add your AcoustID user API key"
    assert key.why.startswith("Finding songs by sound needs your own AcoustID key.")
    assert (key.due, key.action, key.destination) == (
        "36 days left",
        "Connect account…",
        "acoustid_connect",
    )
    deadline = NOW.astimezone().date() + timedelta(days=36)
    assert key.due_note == f"due {deadline.day} {deadline:%b} {deadline.year}"
    # Fingerprints says only whether Chromaprint is ready; the key is its own row.
    fingerprints = _row(rows, "Fingerprints")
    assert (fingerprints.tone, fingerprints.detail) == ("ok", "Chromaprint 1.6.2")


def test_a_failing_check_is_marked_apart_and_says_since_when() -> None:
    plex = _row(_rows(plex=PLEX_DOWN), "Plex")
    assert plex.failing and plex.tone == "attention"
    assert plex.need == "Plex is not answering"
    assert plex.why == (
        "The server did not answer its last saved check. 3 updates are waiting to be sent."
    )
    assert PLEX_DOWN.since is not None
    local = PLEX_DOWN.since.astimezone()
    assert plex.due == f"since {local.day} {local:%b %Y}"
    assert plex.action == "Check connection…"
    assert not _row(_rows(), "Database backup").failing


def test_needs_are_ordered_failures_first_then_the_most_overdue() -> None:
    needs = ordered_needs(_rows(plex=PLEX_DOWN))
    assert [need.label for need in needs] == ["Plex", "Database backup", "AcoustID user API key"]


def test_every_row_has_a_group_an_icon_and_a_destination_home_can_open() -> None:
    routes = (
        set(shell_wiring._HOME_SETTINGS_FIELDS)
        | set(shell_wiring._HOME_SETTINGS_ACTIONS)
        | {"server", "writer", "profile", "refresh", "acoustid_connect"}
    )
    for rows in (_rows(), _rows(plex=PLEX_DOWN), _rows(_configuration(newer_version="9.9.9"))):
        for row in rows:
            assert row.group in STATUS_GROUPS, row.label
            assert row.icon in ICON_SHAPES, row.label
            assert row.destination in routes, row.label
            if row.tone == "attention":
                assert row.need and row.why and row.action, row.label


def test_healthy_disk_space_and_updates_are_working_not_grey() -> None:
    rows = _rows()
    assert _row(rows, "Disk space").tone == "ok"
    updates = _row(rows, "Application updates")
    assert (updates.tone, updates.state) == ("ok", "Up to date")
    assert updates.detail.endswith(", the latest")
    recovery = _row(rows, "Recovery folder")
    assert recovery.share == pytest.approx(45.7)
    assert _row(rows, "Plex").tag == "3 updates waiting"


# -- the card -----------------------------------------------------------------------------------


def test_the_strip_lists_each_need_with_its_when_and_one_fix_button(qtbot: Any) -> None:
    panel = _panel(qtbot, _rows(plex=PLEX_DOWN))
    needs = panel.need_rows()
    assert [row.fact.label for row in needs if row.fact] == [
        "Plex",
        "Database backup",
        "AcoustID user API key",
    ]
    strip = panel.findChild(QWidget, "homeConfigurationNeeds")
    assert strip is not None and strip.isVisible()
    title = strip.findChild(QLabel, "homeConfigurationNeedsTitle")
    assert title is not None and title.text() == "3 need you"
    backup = needs[1]
    labels = {label.text() for label in backup.findChildren(QLabel)}
    assert {"Database backup is overdue", "9 days old"} <= labels
    assert backup.fix_button.text() == "Create backup…"
    assert backup.fix_button.property("kind") in (None, "")  # never a write (amber) button
    # A failing check leads with a solid red tile and a cross; a need has a red outline.
    plex_tile = needs[0].findChild(QLabel, "homeConfigurationNeedTile")
    backup_tile = backup.findChild(QLabel, "homeConfigurationNeedTile")
    assert plex_tile is not None and backup_tile is not None
    assert (plex_tile.property("tone"), plex_tile.key) == ("failing", "cross")
    assert (backup_tile.property("tone"), backup_tile.key) == ("need", "shield")
    # 0.8.62: no badge beside the heading; the strip's own heading counts.
    assert panel.findChild(QLabel, "homeHealthBadge") is None
    title = panel.findChild(QLabel, "homeConfigurationNeedsTitle")
    assert title is not None and title.text() == "3 need you"


def test_the_fix_button_and_a_click_on_the_need_open_its_destination(qtbot: Any) -> None:
    panel = _panel(qtbot, _rows())
    opened: list[str] = []
    panel.activated.connect(opened.append)
    backup, key = panel.need_rows()
    qtbot.mouseClick(key.fix_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(backup, Qt.MouseButton.LeftButton)
    assert opened == ["acoustid_connect", "backups"]


def test_checks_are_grouped_with_counts_and_needs_point_up(qtbot: Any) -> None:
    panel = _panel(qtbot, _rows())
    groups = [
        group
        for group in panel.findChildren(QWidget, "homeConfigurationGroup")
        if group.isVisible()
    ]
    titles = [group.findChild(QLabel, "homeConfigurationGroupTitle").text() for group in groups]
    assert titles == [name.upper() for name in STATUS_GROUPS]
    headers = {
        header.accessibleName()
        for header in panel.findChildren(QWidget, "homeConfigurationGroupHeader")
    }
    assert "Library & storage: 3 working, 1 needs you above" in headers
    assert "Identification: 2 working, 1 for information, 1 needs you above" in headers
    listed = [row.fact.label for row in panel.check_rows() if row.isVisible()]
    # Needs are listed only in the strip, not again in their groups.
    assert "Database backup" not in listed and "AcoustID user API key" not in listed
    assert listed[:3] == ["Database", "Recovery folder", "Disk space"]


def test_rows_show_their_freshness_or_state(qtbot: Any) -> None:
    panel = _panel(qtbot, _rows())
    rows = {row.fact.label: row for row in panel.check_rows()}
    database = rows["Database"]
    assert database.findChild(QLabel, "homeConfigurationAge").text() == "checked 2 min ago"
    server = rows["Server"]
    state = server.findChild(QLabel, "homeConfigurationState")
    assert state.text() == "Not active" and state.property("tone") == "off"
    assert server.findChild(QLabel, "homeConfigurationAge").text() == "· 1 min ago"
    assistant = rows["Assistant"].findChild(QLabel, "homeConfigurationState")
    assert (assistant.text(), assistant.property("tone")) == ("Configured", "info")
    assert rows["Recovery folder"].findChild(QWidget, "homeConfigurationMeter").isVisible()


def test_compact_lists_every_need_and_the_main_checks_with_show_all(qtbot: Any) -> None:
    panel = _panel(qtbot, _rows(), compact=True)
    show_all = panel.findChild(QPushButton, "homeShowAllConfigurationButton")
    assert show_all.isVisible() and show_all.text() == "Show all 14"
    assert len(panel.need_rows()) == 2

    def listed() -> list[str]:
        return [row.fact.label for row in panel.check_rows() if row.isVisible()]

    assert listed() == [
        "Database",
        "Recovery folder",
        "MusicBrainz",
        "Fingerprints",
        "Plex",
        "Jellyfin",
        "Writing",
    ]
    show_all.click()
    assert len(listed()) == 12 and show_all.text() == "Show fewer"
    show_all.click()
    assert len(listed()) == 7
    settings = panel.findChild(QPushButton, "homeConfigurationSettingsButton")
    assert settings.isVisible()  # the Settings shortcut stays at every width


def test_nothing_needs_you_shows_one_calm_line(qtbot: Any) -> None:
    healthy = _configuration(
        backup_overdue=False,
        acoustid_key_configured=True,
        acoustid_warning=False,
        last_backup=DatabaseBackupRecord(NOW - timedelta(days=2), 12 * GB, "0122"),
    )
    panel = _panel(qtbot, _rows(healthy))
    strip = panel.findChild(QWidget, "homeConfigurationNeeds")
    assert panel.need_rows() == () and (strip is None or strip.isHidden())
    assert panel.findChild(QLabel, "homeHealthBadge") is None
    calm = panel.findChild(QWidget, "homeConfigurationAllWorking")
    assert calm is not None and calm.isVisible()
    caption = calm.findChild(QLabel, "homeConfigurationAllWorkingCaption")
    assert caption.text().startswith("Nothing needs you · 14 checks · last checked ")


def test_narrow_cards_put_the_age_and_button_under_the_sentence(qtbot: Any) -> None:
    panel = _panel(qtbot, _rows())
    backup = panel.need_rows()[0]
    wide_fix = backup.fix_button.geometry()
    words = backup.findChild(QWidget, "homeConfigurationNeedWords").geometry()
    assert wide_fix.left() > words.right()  # beside the words
    panel.window().resize(550, 1100)

    def under() -> bool:
        words = backup.findChild(QWidget, "homeConfigurationNeedWords").geometry()
        return backup.fix_button.geometry().top() >= words.bottom()

    qtbot.waitUntil(under, timeout=2000)
    # The checks' details go under their names, so none is cut.
    assert all(row.stacked for row in panel.check_rows() if row.isVisible())


def test_keyboard_moves_from_the_header_to_the_needs_and_checks(qtbot: Any) -> None:
    panel = _panel(qtbot, _rows())
    panel.window().activateWindow()
    settings = panel.findChild(QPushButton, "homeConfigurationSettingsButton")
    settings.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is settings, timeout=2000)
    first_fix = panel.need_rows()[0].fix_button
    qtbot.keyClick(settings, Qt.Key.Key_Tab)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is first_fix, timeout=2000)
    database = panel.check_rows()[0]
    assert database.focusPolicy() == Qt.FocusPolicy.StrongFocus
    opened: list[str] = []
    panel.activated.connect(opened.append)
    database.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is database, timeout=2000)
    qtbot.keyClick(database, Qt.Key.Key_Return)
    qtbot.keyClick(database, Qt.Key.Key_Space)
    assert opened == ["database", "database"]


def test_a_refresh_keeps_the_rows_it_already_built(qtbot: Any) -> None:
    panel = _panel(qtbot, _rows())
    needs, checks = panel.need_rows(), panel.check_rows()
    panel.set_rows(_rows())
    assert panel.need_rows() == needs and panel.check_rows() == checks
    panel.set_rows(_rows(plex=PLEX_DOWN))
    assert panel.need_rows()[1:] == needs
    assert "Plex" not in [row.fact.label for row in panel.check_rows()]


def test_the_card_builds_nothing_before_its_first_facts() -> None:
    panel = ConfigurationPanel()
    try:
        assert panel.findChild(QWidget, "homeConfigurationNeeds") is None
        assert panel.findChildren(QWidget, "homeConfigurationGroup") == []
    finally:
        panel.deleteLater()


def test_icons_render_in_their_colour_and_the_card_has_no_amber() -> None:
    for key in ICON_SHAPES:
        image = icon_pixmap(key, 16, QColor("#B8352B")).toImage()
        assert any(
            image.pixelColor(x, y).alpha() for x in range(image.width()) for y in range(16)
        ), key
    assert "write" not in _CARD.template  # amber marks only controls that change files


# -- the window ---------------------------------------------------------------------------------


def test_a_banner_need_opens_what_the_banners_first_button_does(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    ran: list[str] = []
    window.banners.show(
        BannerSpec(
            key="synthetic-need",
            tone="warning",
            title="Something synthetic needs you",
            text="A detail about it.\n\nMore about it.",
            actions=(BannerAction("Open the place…", lambda: ran.append("opened")),),
        )
    )
    panel = window.shell.home._configuration
    qtbot.waitUntil(lambda: bool(panel.need_rows()), timeout=5000)
    need = next(
        row for row in panel.need_rows() if row.fact and row.fact.label.startswith("Something")
    )
    assert need.fact is not None
    assert need.fact.destination == "banner:synthetic-need"
    assert need.fact.why == "A detail about it."
    assert need.fix_button.text() == "Open the place…"
    need.fix_button.click()
    assert ran == ["opened"]


def test_the_dashboard_check_offers_refresh(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    refreshed: list[bool] = []
    monkeypatch.setattr(window.shell, "refresh_home", lambda: refreshed.append(True))
    window.shell._status_error = True
    window.shell._show_home_status()
    panel = window.shell.home._configuration
    need = next(row for row in panel.need_rows() if row.fact and row.fact.destination == "refresh")
    assert need.fix_button.text() == "Refresh"
    need.fix_button.click()
    assert refreshed == [True]


def test_a_read_only_window_offers_the_writer_banners_action(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    took_over: list[bool] = []
    monkeypatch.setattr(window, "_safe_mode", True)  # read-only here
    window.shell._home_configuration = _configuration()
    window.shell._home_runtime = RUNTIME
    window.banners.show(
        BannerSpec(
            key="writer",
            tone="warning",
            title="Read-only",
            text="Another writer holds the library.",
            actions=(BannerAction("Take over writing…", lambda: took_over.append(True)),),
        )
    )
    window.shell._show_home_status()
    panel = window.shell.home._configuration
    writing = next(row for row in panel.need_rows() if row.fact and row.fact.label == "Writing")
    assert writing.fact is not None
    assert writing.fact.need == "This window is read-only"
    assert writing.fact.destination == "banner:writer"
    assert writing.fix_button.text() == "Take over writing…"
    # The banner is the Writing need, not a second one.
    assert not any(row.fact and row.fact.label == "Read-only" for row in panel.need_rows())
    writing.fix_button.click()
    assert took_over == [True]


# -- the API keeps the facts Home shows ---------------------------------------------------------


def test_saved_provider_health_says_since_when_it_failed(tmp_path: Path) -> None:
    since = "2026-11-26T09:12:00+00:00"
    (tmp_path / "plex-health.json").write_text(
        json.dumps({"unavailable_since": since, "last_failure_at": "2026-11-26T11:57:00+00:00"}),
        encoding="utf-8",
    )
    health = read_home_provider_health(UserSettings(plex_enabled=True), tmp_path)
    assert health.plex.state == "unavailable"
    assert health.plex.since == datetime(2026, 11, 26, 9, 12, tzinfo=UTC)
    assert health.plex.checked_at == datetime(2026, 11, 26, 11, 57, tzinfo=UTC)


def test_system_status_reports_the_facts_home_now_shows(tmp_path: Path) -> None:
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        home = service.system_status()["home"]
        assert home["configuration"]["backup_warning_days"] == 7
        assert "since" in home["providers"]["plex"]
    finally:
        service.close()
