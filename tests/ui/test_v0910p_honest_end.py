"""0.9.10: Integrity check and Repair files say "all is well" only when they know it.

One table for each page: every way a file can stay unchecked, for every scope. None of them may
show the all-clear, and the numbers add up to the files the button named. Synthetic files only.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.ui.test_v0863_stale_verdicts_ui import OLD_DAMAGE, _audit
from tests.unit.automation.cover_facts_support import track

from beatneat.application.audio_integrity import AudioIntegrityFinding
from beatneat.application.tool_states import read_tool_states
from beatneat.automation import integrity_recheck_runs as engine
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.repositories import InventoryRepository
from beatneat.ui import integrity_recheck, job_choices
from beatneat.ui.integrity_check_page import (
    ALL,
    LOOK,
    NEVER,
    OUTDATED,
    PASSED,
    PLACE,
    SELECTED,
    SKIPPED,
    IntegrityCheckPage,
)
from beatneat.ui.integrity_recheck import IntegrityRecheck
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

SONGS = ("Song 1", "Song 2", "Song 3", "Song 4")  # in the order of the check
LAST = SONGS[-1]
WHOLE = "whole library"
SCOPES = (SELECTED, OUTDATED, NEVER, PLACE, WHOLE)


def _finding(code: str) -> AudioIntegrityFinding:
    return AudioIntegrityFinding(code, "fail", "Synthetic.")


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    for name in SONGS:
        track(song(tmp_path, name), title=name)
    with closing(opened):
        opened.add_root(tmp_path / "Music")
        opened.update_settings({"cover_facts_at_scan": "off"})
        opened.scan(roots=[tmp_path / "Music"])
        yield opened


def song(folder: Path, name: str) -> Path:
    return folder / "Music" / "Synthetic Act" / "One" / f"{name}.mp3"


class Audit:
    """Today's check without its bytes: every file passes, but what the table says of it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.says: dict[str, str] = {}  # the finding of a song
        self.fails: set[str] = set()
        self.at: dict[str, Callable[[], None]] = {}  # what happens while it is read
        self.read: list[str] = []
        real = engine.inspect_audio_integrity
        monkeypatch.setattr(engine, "CHUNK", 1)

        def audited(record: Any, **arguments: Any) -> Any:
            name = record.path.stem
            self.read.append(name)
            self.at.get(name, lambda: None)()
            if name in self.fails:
                raise RuntimeError("Synthetic failure.")
            result = real(record, **arguments)
            code = self.says.get(name)
            if code is None:
                return replace(result, state="pass", findings=())
            return replace(result, state="fail", findings=(_finding(code),))

        monkeypatch.setattr(engine, "inspect_audio_integrity", audited)


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch) -> Audit:
    return Audit(monkeypatch)


def _open(qtbot: Any, service: AutomationService, tmp_path: Path, scope: str) -> IntegrityCheckPage:
    """The page with one of its scopes, which holds every song."""

    if scope == OUTDATED:
        for name in SONGS:
            _audit(
                service.session_factory,
                song(tmp_path, name),
                OLD_DAMAGE,
                version="media-structural-v6",
            )
    recheck = IntegrityRecheck(lambda: service)
    page = IntegrityCheckPage(recheck, service.session_factory)
    qtbot.addWidget(page)
    page._kept = recheck  # type: ignore[attr-defined]
    page.resize(1100, 800)
    page.show()
    if scope == SELECTED:
        page.set_scope("", tuple(song(tmp_path, name) for name in SONGS))
    elif scope == PLACE:
        page.folder.widgets["folder"].setText(str(tmp_path / "Music" / "Synthetic Act"))
        page.cards.set_value(PLACE)
    else:
        page.cards.set_value(PLACE if scope == WHOLE else scope)
    _counted(qtbot, page)
    assert page.start_button.text() == f"Check {len(SONGS)} files"
    return page


def _counted(qtbot: Any, page: IntegrityCheckPage) -> None:
    qtbot.waitUntil(
        lambda: (
            page._coverage is not None and not page._counter.busy and not page._typing.isActive()
        ),
        timeout=20_000,
    )


def _ended(qtbot: Any, page: IntegrityCheckPage) -> None:
    qtbot.waitUntil(lambda: page._results is not None and not page._loader.busy, timeout=30_000)


def _hold(qtbot: Any, page: IntegrityCheckPage, audit: Audit, press: Callable[[], None]) -> None:
    """Press a control while the third song is read."""

    reached, release = threading.Event(), threading.Event()

    def held() -> None:
        reached.set()
        assert release.wait(20)

    audit.at["Song 3"] = held
    page.start_button.click()
    try:
        qtbot.waitUntil(reached.is_set, timeout=20_000)
        press()
    finally:
        release.set()


def _gone(service: AutomationService, monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """The song leaves the library while the check runs."""

    real = InventoryRepository.get_by_ids

    def without(self: InventoryRepository, ids: Any) -> Any:
        return {key: item for key, item in real(self, ids).items() if item.path != path}

    monkeypatch.setattr(InventoryRepository, "get_by_ids", without)


CODES = {
    "missing": "unavailable",
    "drive gone": "unreachable",
    "unreadable": "read_failed",
    "changed": "stale_inventory",
}
WAYS = (*CODES, "failed", "left the library", "cancelled", "paused", "run failed")


@pytest.mark.parametrize("scope", SCOPES)
@pytest.mark.parametrize("way", WAYS)
def test_integrity_check_never_says_all_is_well_of_a_file_it_did_not_check(
    qtbot: Any,
    tmp_path: Path,
    service: AutomationService,
    audit: Audit,
    monkeypatch: pytest.MonkeyPatch,
    scope: str,
    way: str,
) -> None:
    page = _open(qtbot, service, tmp_path, scope)
    skipped, waiting = 1, 0
    if way in CODES:
        audit.says[LAST] = CODES[way]
    elif way == "failed":
        audit.fails.add(LAST)
    elif way == "left the library":
        _gone(service, monkeypatch, song(tmp_path, LAST))
    if way in {"cancelled", "paused"}:
        skipped, waiting = 0, 1
        monkeypatch.setattr(job_choices, "confirm_run_cancel", lambda *_a, **_k: True)
        asked = threading.Event()
        name = "pause_operation_run" if way == "paused" else "cancel_operation_run"
        real = getattr(AutomationService, name)

        def control(self: AutomationService, run_id: str) -> Any:
            answer = real(self, run_id)
            asked.set()
            return answer

        monkeypatch.setattr(AutomationService, name, control)
        button = page.pause_button if way == "paused" else page.cancel_button

        def press() -> None:
            qtbot.waitUntil(button.isEnabled, timeout=10_000)
            button.click()
            qtbot.waitUntil(asked.is_set, timeout=20_000)

        _hold(qtbot, page, audit, press)
    elif way == "run failed":
        skipped, waiting = 0, 1
        real_get = InventoryRepository.get_by_ids
        calls: list[int] = []

        def broken(self: InventoryRepository, ids: Any) -> Any:
            calls.append(1)
            if len(calls) == len(SONGS):
                raise RuntimeError("Synthetic failure of the run.")
            return real_get(self, ids)

        monkeypatch.setattr(InventoryRepository, "get_by_ids", broken)
        page.start_button.click()
    else:
        page.start_button.click()
    _ended(qtbot, page)
    results = page._results
    assert results is not None

    assert "No damage found" not in page.summary.headline_label.text()
    assert "Nothing" not in page.steps.fact(PAGE_REVIEW)
    assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}  # never the green step
    assert page.outcome.isHidden() or page.outcome.property("outcome") != "ok"
    # The numbers are those of the button.
    counts = (results.checked, results.skipped, results.not_reached)
    assert counts == (3, skipped, waiting)
    assert not results.complete
    if way == "paused":
        assert page.paused and page.steps.fact(PAGE_CHECK) == "Paused"
        page.continue_button.click()
        qtbot.waitUntil(lambda: page._job.run.get("status") == "completed", timeout=20_000)
        qtbot.waitUntil(lambda: page._results is not results, timeout=20_000)
        # Now every file was read, and the numbers cover the whole check.
        assert page.summary.headline_label.text() == "No damage found"
        assert page.outcome.message_label.text() == "Checked 4 files. No file changed."
        assert page._job.run["progress"]["done"] == page._job.run["progress"]["total"] == 4
        assert page.steps.current == PAGE_REVIEW and not page.steps.stopped
        return
    # A check that ended is at Review, one that broke off stays at Check.
    assert page.steps.stopped is bool(waiting)
    assert page.steps.current == (PAGE_CHECK if waiting else PAGE_REVIEW)
    assert page.steps.fact(PAGE_CHECK) == "3 read"
    assert page.summary.headline_label.text() == "No damage in the 3 files checked"
    said = page.outcome.message_label.text()
    assert ("1 file could not be checked." in said) is bool(skipped)
    assert ("1 file was not reached." in said) is bool(waiting)
    if skipped:
        assert page.steps.fact(PAGE_REVIEW) == "1 not checked"
        page.chips.set_value(SKIPPED)
        (row,) = page.model.rows
        assert row.name == f"{LAST}.mp3" and page.why.text.text()


@pytest.mark.parametrize("scope", SCOPES)
def test_a_file_the_scan_could_not_read_is_checked_in_every_scope(
    qtbot: Any, tmp_path: Path, service: AutomationService, audit: Audit, scope: str
) -> None:
    """The most damaged files: their inspection failed, so they were left out without a word."""

    with service.session_factory() as session:
        session.execute(
            text("UPDATE inventory_records SET status = 'error' WHERE filename = :name"),
            {"name": f"{LAST}.mp3"},
        )
        session.commit()
    audit.says[LAST] = "parser_failed"
    page = _open(qtbot, service, tmp_path, scope)
    page.start_button.click()
    _ended(qtbot, page)
    assert sorted(audit.read) == sorted(SONGS)
    assert page.summary.headline_label.text() == "1 file needs a look"
    assert page.chips.count(LOOK) == 1 and page.chips.count(ALL) == len(SONGS)
    assert [row.name for row in page.model.rows] == [f"{LAST}.mp3"]


@pytest.mark.parametrize("absent", [SONGS[0], LAST])
def test_cancel_separates_pending_files_from_those_unavailable_at_the_scan(
    qtbot: Any, tmp_path: Path, service: AutomationService, absent: str
) -> None:
    page = _open(qtbot, service, tmp_path, WHOLE)
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE inventory_records SET status = 'unavailable', error_message = :why"
                " WHERE filename = :name"
            ),
            {"name": f"{absent}.mp3", "why": UNREACHABLE_AT_SCAN_REASON},
        )
    for _ in range(2):
        previous = page._results
        page._run_ended(
            {
                "arguments": {"which": "all", "checked_before": "2026-01-01T00:00:00+00:00"},
                "status": "cancelled",
                "result": {"by_outcome": {"failed": 1}},
            }
        )
        qtbot.waitUntil(
            lambda previous=previous: page._results is not previous and not page._loader.busy
        )
        result = page._results
        assert result and not result.complete
        assert (result.checked, result.skipped, result.not_reached) == (0, 1, 2)
        said = page.outcome.message_label.text()
        assert "1 file could not be checked." in said
        assert "2 files were not reached." in said
        assert said.count("1 file could not be reached at the last scan.") == 1


@pytest.mark.parametrize("scope", (OUTDATED, NEVER, PLACE, WHOLE))
def test_a_file_out_of_reach_stands_against_the_all_clear_and_a_deleted_one_does_not(
    qtbot: Any, tmp_path: Path, service: AutomationService, audit: Audit, scope: str
) -> None:
    """The last scan did not find it. Its drive was away: nothing is known of it. Or a person
    deleted it: there is nothing to check."""

    page = _open(qtbot, service, tmp_path, scope)

    def missing(why: str) -> None:
        with service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE inventory_records SET status = 'unavailable', error_message = :why"
                    " WHERE filename = :name"
                ),
                {"name": f"{LAST}.mp3", "why": why},
            )
        page.refresh_counts()
        _counted(qtbot, page)
        assert page.start_button.text() == "Check 3 files"

    missing(UNREACHABLE_AT_SCAN_REASON)
    assert page.coverage.text().endswith(" · 1 could not be reached")
    page.start_button.click()
    _ended(qtbot, page)
    assert page.summary.headline_label.text() == "No damage in the 3 files checked"
    assert "1 file could not be reached at the last scan." in page.outcome.message_label.text()
    assert page._results is not None and page._results.not_reached == 0
    assert page.outcome.property("outcome") != "ok"
    assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
    assert page.steps.fact(PAGE_REVIEW) == "1 not checked"
    if scope == NEVER:  # "Every track was checked." is not so
        _counted(qtbot, page)
        assert page.start_button.toolTip().endswith(" · 1 could not be reached")
    if scope != WHOLE:
        return
    first = page._results
    missing(MISSING_FROM_SCAN_REASON)
    assert "reached" not in page.coverage.text()
    page.start_button.click()
    qtbot.waitUntil(lambda: page._results not in (None, first), timeout=30_000)
    assert page.summary.headline_label.text() == "No damage found"
    assert page.outcome.property("outcome") == "ok"


def test_a_folder_whose_drive_was_away_is_not_called_empty(
    qtbot: Any, tmp_path: Path, service: AutomationService, audit: Audit
) -> None:
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET status = 'unavailable', error_message = :why"),
            {"why": UNREACHABLE_AT_SCAN_REASON},
        )
    recheck = IntegrityRecheck(lambda: service)
    page = IntegrityCheckPage(recheck, service.session_factory)
    qtbot.addWidget(page)
    page.folder.widgets["folder"].setText(str(tmp_path / "Music"))
    page.cards.set_value(PLACE)
    _counted(qtbot, page)
    assert not page.start_button.isEnabled()
    assert page.start_button.toolTip() == f"{len(SONGS)} could not be reached"


def test_the_tools_list_is_green_only_when_every_file_was_checked(
    service: AutomationService, tmp_path: Path, audit: Audit
) -> None:
    def badge() -> tuple[str, str]:
        state = read_tool_states(service.session_factory)["integrity"]
        return state.state, state.text.partition(" · ")[0]

    assert badge() == ("not_started", "Never run")
    paths = [song(tmp_path, name) for name in SONGS]
    service.recheck_outdated_integrity(paths=paths[:3], which="all")
    assert badge() == ("not_started", "1 never checked")
    # The scan could not read it: it stays in the count.
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET status = 'error' WHERE filename = :name"),
            {"name": f"{LAST}.mp3"},
        )
    assert badge() == ("not_started", "1 never checked")
    service.recheck_outdated_integrity(which="never_checked")
    assert badge() == ("applied", "OK")


@pytest.mark.parametrize("scope", SCOPES)
def test_a_check_of_every_file_may_say_that_all_is_well(
    qtbot: Any, tmp_path: Path, service: AutomationService, audit: Audit, scope: str
) -> None:
    page = _open(qtbot, service, tmp_path, scope)
    page.start_button.click()
    _ended(qtbot, page)
    assert page.summary.headline_label.text() == "No damage found"
    assert page.steps.current == PAGE_REVIEW and not page.steps.stopped
    assert page.steps.fact(PAGE_REVIEW) == "Nothing found"
    assert page.steps.fact(PAGE_CHECK).startswith("Finished ")
    assert page.outcome.property("outcome") == "ok"


def test_a_kind_whose_files_found_no_room_in_the_list_does_not_say_that_there_are_none(
    qtbot: Any, tmp_path: Path, service: AutomationService, audit: Audit
) -> None:
    """The list ends at 10,000 files, the worst first: the files that pass can be past its end."""

    audit.says["Song 1"] = "truncated_final_frame"
    page = _open(qtbot, service, tmp_path, WHOLE)
    page.start_button.click()
    _ended(qtbot, page)
    assert page._results is not None
    worst = tuple(row for row in page._results.rows if row.kind != PASSED)
    page._results = replace(page._results, rows=worst)
    page.chips.set_value(PASSED)
    page._fill()
    assert (len(worst), page.chips.count(PASSED), page.model.rowCount()) == (1, 3, 0)
    assert page.list_note.text().startswith("Lists 0 of 3 results.")
    page.chips.set_value(SKIPPED)
    page._fill()
    assert page.list_note.text().startswith("Nothing listed here.")


def test_a_selected_file_that_the_library_does_not_list_is_named(
    qtbot: Any, tmp_path: Path, service: AutomationService, audit: Audit
) -> None:
    page = _open(qtbot, service, tmp_path, NEVER)
    page.set_scope("", (song(tmp_path, "Song 1"), song(tmp_path, "Never Scanned")))
    assert page.start_button.text() == "Check 2 files"
    page.start_button.click()
    _ended(qtbot, page)
    assert page.summary.headline_label.text() == "No damage in the 1 file checked"
    page.chips.set_value(SKIPPED)
    assert [row.name for row in page.model.rows] == ["Never Scanned.mp3"]
    assert page.why.text.text().startswith("The library doesn't list this file now.")
    # Only that one: nothing was checked at all.
    page.set_scope("", (song(tmp_path, "Never Scanned"),))
    page.start_button.click()
    qtbot.waitUntil(lambda: not page._busy and page._results is not None, timeout=20_000)
    assert page.summary.headline_label.text() == "No file was checked"
    assert page.outcome.property("outcome") == "neutral"


def test_an_answer_is_not_shown_for_another_scope(
    qtbot: Any, tmp_path: Path, service: AutomationService, audit: Audit
) -> None:
    page = _open(qtbot, service, tmp_path, NEVER)
    page.start_button.click()
    _ended(qtbot, page)
    _counted(qtbot, page)
    assert page.summary.headline_label.text() == "No damage found"
    page.cards.set_value(PLACE)
    _counted(qtbot, page)
    assert page.summary.headline_label.text() == "4 files to check"
    assert page.summary.stale_label.isVisible() and page.steps.current != PAGE_REVIEW
    # Back at the card of the check, its answer is back.
    page.cards.set_value(NEVER)
    assert page.summary.headline_label.text() == "No damage found"
    assert not page.summary.stale_label.isVisible()


def test_a_folder_is_counted_before_it_can_be_checked(
    qtbot: Any, tmp_path: Path, service: AutomationService, audit: Audit
) -> None:
    page = _open(qtbot, service, tmp_path, WHOLE)
    box = page.folder.widgets["folder"]
    box.setText("Music")
    assert not page.start_button.isEnabled()
    assert page.start_button.toolTip().startswith("Enter the whole path of the folder")
    page.press_check()
    assert page.outcome.message_label.text().startswith("Enter the whole path of the folder")
    box.setText(str(tmp_path / "Elsewhere"))
    assert not page.start_button.isEnabled()
    _counted(qtbot, page)
    assert page.start_button.toolTip() == f"{tmp_path / 'Elsewhere'} isn't there."
    (tmp_path / "Empty").mkdir()
    box.setText(str(tmp_path / "Empty"))
    _counted(qtbot, page)
    assert page.start_button.toolTip() == "No track of the library is in this folder."
    # Enter right after the last letter: it counts first, then it starts.
    box.setText(str(tmp_path / "Music"))
    page.press_check()
    assert not page._busy
    _ended(qtbot, page)
    assert sorted(audit.read) == sorted(SONGS)


class _Lost(Exception):
    pass


def test_a_check_whose_server_stops_answering_says_so_and_is_found_again(
    qtbot: Any,
    tmp_path: Path,
    service: AutomationService,
    audit: Audit,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.ui.test_v0910p_integrity_check import _ReadOnly, _SlowServer

    monkeypatch.setattr(integrity_recheck, "LOOK_AGAIN_MS", 300)

    class Server(_SlowServer):
        silent = False

        def get(self, run_id: str, **more: Any) -> dict[str, Any]:
            if self.silent:
                raise _Lost("The local automation server did not answer.")
            return super().get(run_id, **more)

    server = Server(service)
    recheck = IntegrityRecheck(lambda: _ReadOnly(service), server_factory=lambda: server)
    page = IntegrityCheckPage(recheck, service.session_factory)
    qtbot.addWidget(page)
    page.resize(1100, 800)
    page.show()
    page.cards.set_value(NEVER)
    _counted(qtbot, page)

    def silence() -> None:
        qtbot.waitUntil(lambda: server.polls > 0, timeout=10_000)
        server.silent = True
        qtbot.waitUntil(lambda: page.recheck.lost, timeout=20_000)
        said = page.outcome.message_label.text()
        assert said.startswith("The background server does not answer.")
        assert said.endswith("Look in Activity.") and page.outcome.isVisible()
        assert not page.start_button.isEnabled()
        assert "No damage" not in page.summary.headline_label.text()

    _hold(qtbot, page, audit, silence)
    server.silent = False
    _ended(qtbot, page)
    assert page.summary.headline_label.text() == "No damage found"
    assert page.outcome.message_label.text() == "Checked 4 files. No file changed."
    recheck.shutdown()
