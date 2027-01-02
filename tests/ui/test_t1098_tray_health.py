"""The status window opens on request. These widgets never speak to a real server."""

from dataclasses import replace
from datetime import UTC, datetime
from threading import Event, current_thread

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QLabel, QPushButton
from tests.ui.test_t1093_tray_panel import Control, Shell, working

from beatneat.application.service_control import View
from beatneat.application.tray_health import HealthFacts
from beatneat.ui.tray import Presenter

_GB = 1024**3
_NOW = int(datetime(2026, 12, 14, 15, 30, tzinfo=UTC).timestamp())


def _facts(**changes):
    return replace(
        HealthFacts(
            backup_days=7,
            warn_percent=15,
            database_bytes=3 * _GB,
            data_free=56 * _GB,
            data_total=200 * _GB,
            backup_time=_NOW - 1000,
            backup_bytes=2 * _GB,
            recovery_time=_NOW - 600,
            interrupted=0,
            earlier=0,
            step_failures=0,
        ),
        **changes,
    )


@pytest.mark.parametrize(
    ("changes", "summary"),
    [
        ({"data_free": 20 * _GB}, "Disk space is getting low. "),
        ({"folders": 0, "checked": 0, "reached": 0}, "No problems reported."),
        ({"interrupted": None}, "Some checks have no result."),
        ({}, "No problems reported."),
    ],
)
def test_completed_checks_are_not_pending(qtbot, changes, summary):
    from beatneat.ui.tray_health import HealthWindow

    window = HealthWindow(lambda: None, lambda _: None)
    qtbot.addWidget(window)
    facts = _facts(folders=1, checked=1, reached=1, recovery_free=_GB, recovery_total=2 * _GB)
    window.display(
        replace(working(), health=replace(facts, **changes)), folders=True, mirror=None, now=_NOW
    )
    assert summary in window.summary.text()


@pytest.mark.parametrize("free", [56, 20, 2])
def test_a_missing_recovery_drive_result_is_named_even_when_data_space_is_low(qtbot, free):
    from beatneat.ui.tray_health import HealthWindow

    window = HealthWindow(lambda: None, lambda _: None)
    qtbot.addWidget(window)
    facts = _facts(folders=1, checked=1, reached=1, data_free=free * _GB, recovery_chosen=1)
    window.display(replace(working(), health=facts), folders=True, mirror=None, now=_NOW)
    assert "No problems reported." not in window.summary.text()
    labels = [label.text() for label in window.checks_area.findChildren(QLabel)]
    assert "Could not check free space on the recovery drive." in labels
    if free == 2:
        assert any("Less than 5 % free" in text for text in labels)


def test_nobody_is_told_about_a_recovery_drive_they_never_chose(qtbot):
    from beatneat.ui.tray_health import HealthWindow

    window = HealthWindow(lambda: None, lambda _: None)
    qtbot.addWidget(window)
    facts = _facts(folders=1, checked=1, reached=1)
    window.display(replace(working(), health=facts), folders=True, mirror=None, now=_NOW)
    assert "No problems reported." in window.summary.text()
    labels = [label.text() for label in window.checks_area.findChildren(QLabel)]
    assert "Could not check free space on the recovery drive." not in labels


def words(widget):
    return "\n".join(label.text() for label in widget.findChildren(QLabel) if label.isVisible())


@pytest.fixture
def tray(qtbot, monkeypatch):
    from beatneat.ui import tray_health

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(_NOW, tz)

    monkeypatch.setattr(tray_health, "datetime", Clock)
    control = Control()
    calls = []
    pages = []

    def read(view, *, folders):
        assert current_thread() != main
        calls.append(folders)
        return replace(
            control.observed,
            health=(_facts(folders=2, checked=2, reached=1) if folders else _facts()),
        )

    main = current_thread()
    control.read_health = read
    status = Presenter(control, tray=Shell(), open_program=pages.append, quit_app=lambda: None)
    try:
        status.show_status()
        qtbot.waitUntil(lambda: not status.pending)
        qtbot.addWidget(status.panel)
        yield status, control, calls, pages
    finally:
        status.finish()


def test_health_opens_once_from_the_panel_and_no_idle_refresh_probes_music(tray, qtbot):
    status, control, calls, pages = tray
    assert status.health is None and calls == []
    button = status.panel.health
    assert button.text() == button.accessibleName() == "Health and logs"
    assert button.isVisible() and button.height() >= 24
    qtbot.keyClick(button, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: not status.pending)
    window = status.health
    assert window.isVisible() and not status.panel.isVisible()
    assert window.windowTitle() == window.accessibleName() == "BeatNeat health and logs"
    assert calls == [False]
    assert "Check now" in words(window) and "Last look" in words(window)
    assert "Music folders" in words(window)
    status.refresh()
    qtbot.waitUntil(lambda: not status.pending)
    assert calls == [False]
    assert window.check.isEnabled() and window.check.accessibleName()
    qtbot.keyClick(window.check, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: not status.pending)
    assert calls == [False, True]
    assert "1 of 2" in words(window)
    assert not control.commands and not pages
    qtbot.keyClick(window, Qt.Key.Key_Escape)
    assert not window.isVisible()
    status.show_status()
    qtbot.waitUntil(lambda: not status.pending)
    status.panel.health.click()
    qtbot.waitUntil(lambda: not status.pending)
    assert status.health is window and calls == [False, True, False]
    assert "1 of 2" not in words(window)


@pytest.mark.parametrize(
    "state", ["down", "unreachable", "occupied", "stopped", "starting", "stopping"]
)
def test_a_server_change_or_loss_discards_previous_details_and_offers_a_safe_retry(
    qtbot, tray, state
):
    status, control, _, _ = tray
    status.panel.health.click()
    qtbot.waitUntil(lambda: not status.pending)
    window = status.health
    assert "56.0 GB" in words(window)
    control.observed = View(state)
    status.display(control.observed)
    assert "56.0 GB" not in words(window)
    assert window.check.isVisible() and window.check.isEnabled()
    assert "server" in words(window).lower()
    assert len(words(window)) > 80
    assert not any(
        b.text() in ("Stop", "Start", "Restart") for b in window.findChildren(QPushButton)
    )
    control.observed = working()
    window.check.click()
    qtbot.waitUntil(lambda: not status.pending)
    assert "56.0 GB" in words(window) and not control.commands


def test_invalid_packaged_identifier_explained_without_its_contents(qtbot, tray):
    status, control, _, _ = tray
    control.read_health = lambda view, **kwargs: replace(
        working(), health=_facts(invalid_acoustid_application=1)
    )
    status.panel.health.click()
    qtbot.waitUntil(lambda: not status.pending)
    text = words(status.health)
    assert "AcoustID" in text and "invalid" in text and "Settings" in text


def test_health_available_without_a_tray(qtbot):
    control = Control()
    control.read_health = lambda view, **kwargs: View("unreachable")
    status = Presenter(control, tray=None, open_program=lambda _: None, quit_app=lambda: None)
    try:
        status.show_status()
        qtbot.waitUntil(lambda: not status.pending)
        button = next(b for b in status.window.buttons if b.text() == "Health and logs")
        assert button.isVisible() and button.accessibleName()
        button.click()
        qtbot.waitUntil(lambda: not status.pending)
        assert status.health.isVisible()
        assert "server" in words(status.health).lower()
        status.close()
        assert not status.health.isVisible()
    finally:
        status.finish()


def test_writer_handoff_cannot_leave_the_old_writer_on_screen(tray, qtbot):
    status, control, calls, _ = tray
    status.panel.health.click()
    qtbot.waitUntil(lambda: not status.pending)
    window = status.health
    assert "The background server" in words(window)
    observed = control.observed.observation
    status.display(
        replace(
            control.observed,
            observation=replace(observed, status=replace(observed.status, writer="window")),
        )
    )
    assert "The BeatNeat window" in words(window)
    assert "The background server" not in words(window)
    assert calls == [False]


def test_unfinished_folder_checks_do_not_claim_a_connection_failure(tray, qtbot):
    status, control, _, _ = tray
    control.read_health = lambda view, **kwargs: replace(
        working(), health=_facts(folders=5, reached=2, checked=2)
    )
    status.panel.health.click()
    qtbot.waitUntil(lambda: not status.pending)
    status.health.check.click()
    qtbot.waitUntil(lambda: not status.pending)
    text = words(status.health)
    assert "3 still unchecked" in text
    assert "did not answer" not in text
    assert "Check now" in text


def test_normal_width_has_room_for_both_the_name_and_value(tray, qtbot, qapp):
    status, _, _, _ = tray
    status.panel.health.click()
    qtbot.waitUntil(lambda: not status.pending)
    window = status.health
    for width in (690, 510, 620):
        window.resize(width, 500)
        qapp.processEvents()
        assert window.width() == width
        labels = {label.text(): label for label in window.findChildren(QLabel)}
        title = labels["Who may change files"]
        value = labels["The background server"]
        assert title.width() >= title.fontMetrics().horizontalAdvance(title.text())
        assert not title.geometry().intersects(value.geometry())


@pytest.mark.parametrize(
    "free, level",
    [(15, "ok"), (14, "hint"), (5, "hint"), (4, "problem")],
)
def test_only_the_lower_threshold_changes_the_badge(tray, qtbot, free, level):
    from beatneat.ui.tray_icon import icon_state

    status, control, _, _ = tray
    facts = _facts(data_free=free * _GB, data_total=100 * _GB, plex_answered=_NOW - 300)
    control.read_health = lambda view, **kwargs: replace(working(), health=facts)
    status.panel.health.click()
    qtbot.waitUntil(lambda: not status.pending)
    window = status.health
    assert ("needs you" in window.summary.text()) == (level == "problem")
    assert (icon_state(status.view)[0] == "attention") == (level == "problem")
    text = words(window)
    assert ("Getting low" in text) == (level == "hint")
    assert ("Less than 5 % free" in text) == (level == "problem")
    assert "Plex\n" in text and "Only watched" not in text and "answered 5 minutes ago" in text


def test_recovery_space_and_next_backup_are_separate_problems(tray, qtbot):
    from beatneat.ui.tray_icon import icon_state

    status, control, _, _ = tray
    facts = _facts(
        minimum_percent=8,
        backup_required=60 * _GB,
        recovery_free=7 * _GB,
        recovery_total=100 * _GB,
    )
    control.read_health = lambda view, **kwargs: replace(working(), health=facts)
    status.panel.health.click()
    qtbot.waitUntil(lambda: not status.pending)
    text = words(status.health)
    assert "2 of" in status.health.summary.text()
    assert "Recovery" in text and "Less than 8 % free" in text
    assert "Not enough room for the next backup of the database (60.0 GB)." in text
    assert icon_state(status.view)[0] == "attention"
    status.display(working())
    assert icon_state(status.view)[0] == "attention"
    status.show_status()
    qtbot.waitUntil(lambda: not status.pending)
    assert icon_state(status.view)[0] == "working"


def test_panel_badge_retains_severity_only_for_the_verified_server(tray, qtbot):
    from beatneat.application.service_control import PanelFacts
    from beatneat.ui.tray_icon import icon_state

    status, _, _, _ = tray
    facts = PanelFacts(None, 10, 50, space_level=1)
    status.display(replace(working(), facts=facts))
    assert "Getting low" in status.panel.space.text()
    assert icon_state(status.view)[0] == "working"
    status.display(replace(working(), facts=replace(facts, space_level=2)))
    assert icon_state(status.view)[0] == "attention"
    status.display(working())
    assert icon_state(status.view)[0] == "attention"
    status.dispatch("refresh", status.view)
    qtbot.waitUntil(lambda: not status.pending)
    assert icon_state(status.view)[0] == "working"
    assert not status.panel.storage.isVisible()
    status.display(replace(working(), facts=replace(facts, space_level=2)))
    observed = working().observation
    changed = replace(observed, instance=replace(observed.instance, birth=19))
    status.display(replace(working(), observation=changed))
    assert icon_state(status.view)[0] == "working"


def test_closing_health_ignores_a_slow_check_and_cannot_reopen_the_window(qtbot, tray):
    status, control, calls, _ = tray
    entered, release = Event(), Event()

    def slow(view, **kwargs):
        entered.set()
        assert release.wait(10)
        return replace(working(), health=_facts())

    control.read_health = slow
    try:
        status.panel.health.click()
        qtbot.waitUntil(entered.is_set)
        assert status.health.isVisible() and not status.health.check.isEnabled()
        qtbot.keyClick(status.health, Qt.Key.Key_Escape)
        assert not status.health.isVisible()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not status.pending)
    assert not status.health.isVisible()
    assert "56.0 GB" not in words(status.health)
    assert calls == [] and not control.commands


def test_problem_order_actions_and_privacy_even_with_large_text(qtbot, tray, qapp):
    status, control, _, pages = tray
    ordinary = qapp.font()
    large = QFont(ordinary)
    large.setPointSize(18)
    qapp.setFont(large)
    try:
        control.read_health = lambda view, **kwargs: replace(
            working(),
            health=_facts(
                interrupted=2,
                backup_time=None,
                backup_bytes=None,
                data_free=1 * _GB,
                plex_answered=_NOW - 300,
            ),
        )
        status.panel.health.click()
        qtbot.waitUntil(lambda: not status.pending)
        window = status.health
        window.resize(510, 400)
        qtbot.waitUntil(lambda: window.checks_area.verticalScrollBar().maximum() > 0)
        assert window.checks_area.horizontalScrollBar().maximum() == 0
        text = words(window)
        assert "2 interrupted" in text and "Plex" in text and "ago" in text
        assert "Ollama" not in text and "MusicBrainz" not in text
        assert "run_id" not in text and "private" not in text and "lease" not in text
        assert "no database backup" in text.lower()
        assert "3 of" in window.summary.text()
        buttons = [b for b in window.findChildren(QPushButton) if b.isVisible()]
        assert all(b.accessibleName() and min(b.width(), b.height()) >= 24 for b in buttons)
        next(b for b in buttons if b.text() == "Open backups").click()
        qtbot.waitUntil(lambda: not status.pending)
        assert pages == ["backups"] and control.commands == []
    finally:
        qapp.setFont(ordinary)
