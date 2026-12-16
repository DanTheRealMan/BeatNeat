"""0.8.60: the Library page's coverage notice is a need on Home.

The Library page showed "1 of 1 library roots needs a rescan" while Home's
Configuration and health listed three other needs. Configuration and
health is the one place for what needs attention. The roots that need a rescan, and a coverage
check that is due, are now needs there: the need as a sentence, why, its age when the last whole
scan is on record, and one Fix button (Scan library roots starts the rescan of exactly those
roots; Check coverage starts the check). 0.8.61 removed the Library page's notice, which said
the same (``test_v0861_library_coverage_on_home_only``). Synthetic data only.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.home_configuration import (
    COVERAGE_CHECK_DESTINATION,
    RESCAN_DESTINATION,
    coverage_rows,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
# Operation names and setting keys never reach the words (dotted or snake_case words).
INTERNAL = re.compile(r"\b[a-z]+(?:[._][a-z]+)+\b")


def _status(
    music: Path,
    *,
    needed: bool = True,
    last_whole_scan: datetime | None = None,
    due: bool = False,
    policy: str = "propose",
) -> dict[str, Any]:
    root = {
        "path": str(music),
        "recursive": True,
        "covered": not needed,
        "basis": "recorded" if last_whole_scan else None,
        "last_whole_scan": None if last_whole_scan is None else last_whole_scan.isoformat(),
        "rules_signature": None,
        "reason": "",
    }
    return {
        "needed": needed,
        "policy": policy,
        "roots": [root],
        "roots_to_scan": [{"path": str(music), "recursive": True}] if needed else [],
        # The automation interface's own message names its operations; Home never shows it.
        "message": "1 of 1 library root(s) need a rescan: Scan them (library.scan).",
        "next_steps": [],
        "coverage_check": {
            "every_days": 30 if due else 0,
            "due": due,
            "oldest_whole_scan": None if last_whole_scan is None else last_whole_scan.isoformat(),
            "message": "A library coverage check is due: library.coverage.audit lists it.",
        },
    }


def test_a_root_never_scanned_whole_is_a_rescan_need(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    (row,) = coverage_rows(_status(music), now=NOW)
    assert row.tone == "attention" and row.need == "1 of 1 library root needs a rescan"
    assert row.why.startswith(f"{music} has not been scanned whole since a release changed")
    assert "changes none of them" in row.why
    assert row.action == "Scan library roots" and row.destination == RESCAN_DESTINATION
    # No whole scan on record: no age.
    assert row.due == "" and row.due_at is None
    assert row.group == "Library & storage"
    for text in (row.need, row.why, row.action, row.detail, row.state):
        assert not INTERNAL.search(text.replace(str(music), "")), text


def test_the_need_gives_its_age_when_the_last_whole_scan_is_on_record(tmp_path: Path) -> None:
    scanned = NOW - timedelta(days=31)
    (row,) = coverage_rows(_status(tmp_path, last_whole_scan=scanned), now=NOW)
    assert row.due == "31 days old" and row.due_at == scanned
    assert row.due_note.startswith("last whole scan ")
    automatic = coverage_rows(_status(tmp_path, policy="automatic"), now=NOW)[0]
    assert "starts by itself" in automatic.why


def test_two_roots_and_a_due_check_are_needs_and_nothing_else_is(tmp_path: Path) -> None:
    status = _status(tmp_path / "A", due=True, last_whole_scan=NOW - timedelta(days=40))
    status["roots"].append({**status["roots"][0], "path": str(tmp_path / "B")})
    status["roots_to_scan"].append({"path": str(tmp_path / "B"), "recursive": True})
    rescan, check = coverage_rows(status, now=NOW)
    assert rescan.need == "2 of 2 library roots need a rescan" and rescan.detail == "2 roots"
    assert rescan.why.startswith("They have not been scanned whole")
    assert check.need == "A library coverage check is due"
    assert check.action == "Check coverage" and check.destination == COVERAGE_CHECK_DESTINATION
    assert "30 days old or more" in check.why and check.due == "40 days old"
    assert not INTERNAL.search(check.why)
    assert coverage_rows(_status(tmp_path, needed=False), now=NOW) == ()
    assert coverage_rows(None, now=NOW) == ()


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.HOME)
    return window


def test_home_lists_the_rescan_and_its_fix_starts_it(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    music = tmp_path / "Music"
    started: list[tuple[Any, ...]] = []
    window.scan_controller.start_scan_scope = lambda roots, files, *, scope_label: started.append(  # type: ignore[method-assign]
        (tuple(roots), files)
    )
    checks: list[bool] = []
    window.scan_controller.toggle_library_coverage_audit = lambda: checks.append(True)  # type: ignore[method-assign]
    status = _status(music, due=True)

    window.scan_controller.show_library_coverage_status(status)

    panel = window.home_workspace._configuration
    needs = {row.fact.need: row for row in panel.need_rows() if row.fact is not None}
    rescan = needs["1 of 1 library root needs a rescan"]
    check = needs["A library coverage check is due"]
    rescan.fix_button.click()
    ((roots, files),) = started
    assert [(root.path, root.recursive) for root in roots] == [(music, True)] and files == ()
    check.fix_button.click()
    assert checks == [True]

    # A whole scan clears the need (the card lists no other need yet: its strip is hidden).
    window.scan_controller.show_library_coverage_status(_status(music, needed=False))
    shown = [row.fact for row in panel.need_rows() if row.isVisibleTo(panel)]
    assert not any(fact is not None and "rescan" in fact.need for fact in shown)
    # 0.8.62: the other workspaces' Needs you buttons follow the same rows.
    assert not any("rescan" in title for title in window.needs_you.summary.titles)
