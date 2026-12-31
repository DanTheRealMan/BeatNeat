"""0.9.9: Read cover facts on the redesigned frame: the coverage card, one button at a time, the
albums the facts found, and the links to Albums and Settings. No library is read here: the page
is given its counts and runs; ``test_v08xaf_cover_facts.py`` reads real files."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt

from beatneat.ui.cover_facts_dialog import CoverFactsPage, percent_covered
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE


def _coverage(total: int, covered: int, changed: int = 0) -> dict[str, Any]:
    return {
        "tracks_with_facts": covered,
        "tracks_in_scope": total,
        "tracks_without_facts": total - covered,
        "tracks_changed_since_read": changed,
        "last_read_at": datetime.now(UTC).isoformat() if covered else None,
    }


class _Service:
    """Counts the albums; the page asks it on its worker."""

    def __init__(self, **albums: Any) -> None:
        self.albums = albums
        self.asked = 0

    def cover_facts_summary(self, *, limit: int) -> Mapping[str, Any]:
        assert limit == 1  # the counts, not the list
        self.asked += 1
        return self.albums


def _page(qtbot: Any, monkeypatch: pytest.MonkeyPatch, **options: Any) -> CoverFactsPage:
    monkeypatch.setattr(CoverFactsPage, "refresh_coverage", lambda _page: None)
    service = options.pop("service", _Service())
    page = CoverFactsPage(lambda: service, **options)
    qtbot.addWidget(page)
    page.resize(1000, 700)
    page.show()
    return page


def test_the_card_says_how_much_is_covered_and_the_button_what_it_reads(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _page(qtbot, monkeypatch)
    # Until the tracks are counted, there is no number and no button to press.
    assert page.card.headline_label.text() == "Reading how many tracks have cover facts…"
    assert not page.start_button.isVisible() and page.card.read.number.text() == "…"

    page._on_coverage("coverage", _coverage(1_479, 1_203, changed=3))
    card = page.card
    assert card.headline_label.text() == "81% of your tracks have cover facts"
    assert card.bar.value() == 81
    assert [figure.accessibleName() for figure in (card.read, card.left, card.changed)] == [
        "1,203 read",
        "273 to read",
        "3 changed since they were read",
    ]
    assert page.start_button.text() == "Read 276 tracks"
    assert page.summary.headline_label.text() == "276 tracks to read"
    assert page.steps.current == PAGE_CHECK
    assert page.steps.fact(PAGE_SCOPE) == "Tracks without cover facts"
    assert page.steps.fact(PAGE_CHECK) == "276 tracks to read"
    assert page.steps.fact(PAGE_REVIEW) == "For Albums' cover filters"


@pytest.mark.parametrize(
    ("total", "covered", "percent"), [(0, 0, 0), (3, 3, 100), (1_000, 999, 99), (3, 9, 100)]
)
def test_the_percentage_is_100_only_when_nothing_is_left(
    total: int, covered: int, percent: int
) -> None:
    assert percent_covered({"tracks_in_scope": total, "tracks_with_facts": covered}) == percent


def test_nothing_starts_when_there_is_nothing_to_read(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _page(qtbot, monkeypatch)
    page._on_coverage("coverage", _coverage(5, 5))
    assert not page.start_button.isEnabled() and page.steps.current == PAGE_REVIEW
    assert page.summary.headline_label.text() == "Every track already has cover facts."
    page._on_coverage("coverage", _coverage(0, 0))
    assert not page.start_button.isEnabled() and page.steps.current == PAGE_CHECK
    assert page.card.headline_label.text().startswith("Your library has no tracks yet")
    assert page.summary.headline_label.text() == "No tracks yet"


def test_a_failed_count_still_lets_the_read_start(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _page(qtbot, monkeypatch)
    page._on_coverage_failed("coverage", "synthetic")
    assert page.outcome.tone == "danger" and "synthetic" in page.outcome.message_label.text()
    assert page.start_button.isVisible() and page.start_button.isEnabled()


def test_it_says_where_the_read_runs_and_asks_only_when_nothing_can_store_facts(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = [True]
    asked: list[object] = []
    page = _page(
        qtbot,
        monkeypatch,
        on_server=lambda: server[0],
        start_blocked=lambda retry: not asked.append(retry),
    )
    page._on_coverage("coverage", _coverage(5, 2))
    assert "Runs on the background server" in page.summary.note_label.text()
    assert page.notice.isHidden() and asked == []  # opening asks nothing
    server[0] = False
    page._on_coverage("coverage", _coverage(5, 2))
    assert "Runs in this window" in page.summary.note_label.text()
    page.start_button.click()
    assert len(asked) == 1 and not page.running


def test_the_result_leads_to_the_albums_the_facts_found(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _Service(small_albums=1, mixed_albums=63)
    page = _page(qtbot, monkeypatch, service=service)
    opened: list[str] = []
    page.albums_requested.connect(opened.append)
    result = {"selected": 3, "stored": 3, "by_outcome": {"picture": 2, "unavailable": 1}}
    page._run_ended({"status": "completed", "result": {**result, "coverage": _coverage(3, 2)}})
    qtbot.waitUntil(lambda: bool(page.outcome.buttons), timeout=10_000)
    # 0.9.9: not green, one track was out of reach.
    assert page.outcome.tone == "neutral" and page.steps.current == PAGE_REVIEW
    assert "1 could not be read now" in page.outcome.message_label.text()
    small, mixed = page.outcome.buttons
    assert small.text() == "Show 1 album with a small cover"
    assert mixed.text() == "Show 63 albums with mixed covers"
    small.click()
    mixed.click()
    assert opened == ["small_cover", "mixed_covers"] and service.asked == 1
    # The one that could not be read can be tried again.
    assert page.start_button.isEnabled() and page.start_button.text() == "Read 1 track"

    page = _page(qtbot, monkeypatch, service=_Service(coverage=_coverage(3, 3)))
    whole = {"selected": 3, "stored": 3, "by_outcome": {"picture": 2, "no_picture": 1}}
    page._run_ended({"status": "completed", "result": {**whole, "coverage": _coverage(3, 3)}})
    qtbot.waitUntil(
        lambda: "No album has a small cover" in page.outcome.message_label.text(), timeout=10_000
    )
    assert page.outcome.buttons == []


@pytest.mark.parametrize(
    ("outcomes", "left"),
    [
        ({"picture": 2, "unavailable": 1}, 1),
        ({"picture": 2, "picture_unreadable": 1}, 0),
        ({"picture": 2, "tag_unreadable": 1}, 0),
        ({"picture": 3}, 1),  # another track has no facts yet
    ],
)
def test_nothing_is_said_of_every_album_while_a_track_is_unread(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, outcomes: dict[str, int], left: int
) -> None:
    service = _Service(coverage=_coverage(3, 3 - left))
    page = _page(qtbot, monkeypatch, service=service)
    result = {"selected": 3, "stored": 3, "by_outcome": outcomes, **service.albums}
    page._run_ended({"status": "completed", "result": result})
    qtbot.waitUntil(lambda: service.asked == 1 and not page._albums_runner.busy, timeout=10_000)
    qtbot.wait(20)
    text = page.outcome.message_label.text()
    assert text and "No album has" not in text and page.outcome.buttons == []


def test_the_keyboard_reaches_read_and_leaves_the_page(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[object] = []
    page = _page(qtbot, monkeypatch, start_blocked=lambda _retry: not started.append(True))
    page._on_coverage("coverage", _coverage(5, 0))
    left: list[bool] = []
    page.back_requested.connect(lambda: left.append(True))
    page.activateWindow()
    page.start_button.setFocus()
    qtbot.waitUntil(page.start_button.hasFocus)
    qtbot.keyClick(page.start_button, Qt.Key.Key_Return)
    assert started == [True]
    qtbot.keyClick(page.start_button, Qt.Key.Key_Escape)
    assert left == [True]


def test_the_links_open_albums_and_settings(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    window = MainWindow(create_session_factory(create_database(tmp_path / "library.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    try:
        window.open_cover_facts_dialog()
        page = window._cover_facts_page
        assert page is not None and page.help_topic == "cover-facts"
        page.card.settings_button.click()
        assert window.navigation.currentRow() == Workspace.SETTINGS
        focused = window.settings_workspace.focusWidget()
        assert focused is not None and focused.objectName() == "coverFactsAtScanComboBox"
        asked: list[str] = []
        window.library_page.open_albums = asked.append  # type: ignore[method-assign]
        page.albums_requested.emit("mixed_covers")
        assert asked == ["mixed_covers"]
    finally:
        window.close()


def test_a_running_read_says_where_and_what_it_waits_for(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _page(qtbot, monkeypatch)
    page._on_coverage("coverage", _coverage(12, 0))
    job = SimpleNamespace(
        active=True,
        can_continue=False,
        command_pending=False,
        on_server=True,
        error="",
        run={
            "controls": {"pause": True, "cancel": True},
            "progress": {
                "done": 5,
                "total": 12,
                "message": "Waiting for a write to finish before reading more tracks.",
            },
        },
        job=SimpleNamespace(line=lambda: "5 of 12 tracks done · 41%"),
    )
    monkeypatch.setattr(CoverFactsPage, "_job", property(lambda _page: job))
    page._show_run()
    line = page.run_line
    assert line.isVisible() and not page.start_button.isVisible()
    assert line.title_label.text() == "Reading cover facts · background server"
    assert line.progress_label.text() == "5 of 12 tracks done · 41%"
    assert "Waiting for a write" in line.note_label.text()
    assert (line.progress_bar.value(), line.progress_bar.maximum()) == (5, 12)
    assert page.pause_button.isEnabled() and page.cancel_button.isEnabled()
    # Polling a slow job must not replace the acknowledgement with stale progress.
    job.run["status"] = "running"
    job.run["control"] = "pause"
    page._show_run()
    assert line.note_label.text().startswith("Pausing")
    job.run["control"] = "cancel"
    page._show_run()
    assert line.note_label.text().startswith("Cancelling")
    job.run["control"] = None
    job.run["progress"] = {"done": 0, "total": None}
    page._show_run()
    assert line.note_label.text().startswith("Choosing the tracks to read")
    job.run["status"] = "paused"
    job.active, job.can_continue = False, True
    job.run["controls"] = {"resume": True, "cancel": True}
    page._show_run()
    assert page.steps.fact(PAGE_CHECK) == "Paused" and page.steps.current == PAGE_CHECK
    assert page.continue_button.isVisible() and page.continue_button.isEnabled()
    assert not page.pause_button.isVisible() and page.cancel_button.isEnabled()
    monkeypatch.undo()


def test_notification_counts_only_readable_covers() -> None:
    from beatneat.ui.cover_facts_dialog import result_text
    from beatneat.ui.main_window import MainWindow

    result = {"selected": 3, "stored": 3, "by_outcome": {"picture": 2, "tag_unreadable": 1}}
    announced = []
    host = SimpleNamespace(
        shell=SimpleNamespace(announce=lambda *a, **k: announced.append(a)),
        open_cover_facts_dialog=lambda: None,
    )
    MainWindow._on_cover_facts_read(host, result)
    assert result_text(result) in announced[0]
