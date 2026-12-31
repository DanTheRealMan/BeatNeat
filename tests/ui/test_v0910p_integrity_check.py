"""0.9.10: Integrity check on the redesigned page. It took in Check files again.

Its cards choose Library's selection, the files an older version of the check looked at, those
never checked, or a folder. The check is an operation run that the window follows, here or on the
background server. Synthetic files only; no test starts a server.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from tests.ui.test_v0863_stale_verdicts_ui import CURRENT_DAMAGE, OLD_DAMAGE, _audit
from tests.unit.automation.cover_facts_support import track

from beatneat.application.audio_integrity import AudioIntegrityFinding
from beatneat.automation import integrity_recheck_runs as engine
from beatneat.automation.desktop_server import DesktopServer
from beatneat.automation.integrity_recheck_runs import count_outdated
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.ui import integrity_check_page as module
from beatneat.ui import job_choices
from beatneat.ui.design_system import STATE_KEY_ROLE
from beatneat.ui.integrity_check_page import (
    NEVER,
    OUTDATED,
    PLACE,
    SELECTED,
    CheckRow,
    IntegrityCheckPage,
    ResultsModel,
)
from beatneat.ui.integrity_recheck import IntegrityRecheck
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE

SONGS = {
    "Old Damage": "One",
    "Old Two": "One",
    "Checked": "One",
    "New Damage": "One",
    "New": "Two",
    "New Header": "Two",
}


def _library(tmp_path: Path) -> AutomationService:
    """The synthetic songs, two of them checked by an older version and one by today's."""

    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    for name, album in SONGS.items():
        track(music / "Synthetic Act" / album / f"{name}.mp3", title=name)
    opened.add_root(music)
    opened.update_settings({"cover_facts_at_scan": "off"})
    opened.scan(roots=[music])
    for name in ("Old Damage", "Old Two"):
        _audit(opened.session_factory, song(tmp_path, name), OLD_DAMAGE, version=OLD)
    _audit(opened.session_factory, song(tmp_path, "Checked"), CURRENT_DAMAGE, version=AUDIT_VERSION)
    return opened


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    with closing(_library(tmp_path)) as opened:
        yield opened


def checked_page(qtbot: Any, tmp_path: Path) -> tuple[IntegrityCheckPage, Callable[[], None]]:
    """The page after a check that found damage, and what ends it (for the keyboard's test)."""

    opened = _library(tmp_path)
    page = _page(qtbot, opened)
    page.cards.set_value(OUTDATED)
    _counted(qtbot, page)
    _check(qtbot, page)

    def end() -> None:
        page._kept.shutdown()  # type: ignore[attr-defined]
        opened.close()

    return page, end


OLD = "media-structural-v6"


def song(folder: Path, name: str) -> Path:
    return folder / "Music" / "Synthetic Act" / SONGS[name] / f"{name}.mp3"


@pytest.fixture
def verdicts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Today's check, with a damaged file and one whose repair is known. The names it read."""

    read: list[str] = []
    real = engine.inspect_audio_integrity
    found = {
        "New Damage": AudioIntegrityFinding("parser_failed", "fail", "The parser failed."),
        "New Header": AudioIntegrityFinding("duration_header_wrong", "fail", "Wrong length."),
    }

    def checked(record: Any, **arguments: Any) -> Any:
        read.append(record.path.stem)
        result = real(record, **arguments)
        finding = found.get(record.path.stem)
        if finding is None:  # the fixture's tiny songs would each be worth a look
            tiny = result.state == "attention"
            return replace(result, state="pass", findings=()) if tiny else result
        return replace(result, state="fail", findings=(finding,))

    # Match the invented structural verdict with the corresponding read-only repair check.
    from beatneat.automation.repair_files import RepairFiles

    monkeypatch.setattr(
        RepairFiles,
        "fitting_repairs",
        lambda self, path: ("duration_header",) if path.stem == "New Header" else (),
    )
    monkeypatch.setattr(engine, "inspect_audio_integrity", checked)
    return read


def _page(
    qtbot: Any,
    service: AutomationService,
    *,
    server: DesktopServer | None = None,
    local: Callable[[], Any] | None = None,
) -> IntegrityCheckPage:
    recheck = IntegrityRecheck(local or (lambda: service), server_factory=lambda: server)
    page = IntegrityCheckPage(recheck, service.session_factory)
    qtbot.addWidget(page)
    page._kept = recheck  # type: ignore[attr-defined]  # the window keeps it in the app
    page.resize(1100, 800)
    page.show()
    _counted(qtbot, page)
    return page


def _counted(qtbot: Any, page: IntegrityCheckPage) -> None:
    qtbot.waitUntil(
        lambda: (
            page._coverage is not None and not page._counter.busy and not page._typing.isActive()
        ),
        timeout=20_000,
    )


def _check(qtbot: Any, page: IntegrityCheckPage) -> None:
    page.start_button.click()
    qtbot.waitUntil(lambda: page._results is not None and not page._busy, timeout=30_000)
    _counted(qtbot, page)


def _listed(page: IntegrityCheckPage) -> dict[str, tuple[str, str]]:
    model = page.model
    return {
        Path(model.data(model.index(row, 0))).stem: (
            model.data(model.index(row, 1)),
            model.data(model.index(row, 2)),
        )
        for row in range(model.rowCount())
    }


def _counts(page: IntegrityCheckPage) -> dict[str, int | None]:
    return {value: page.chips.count(value) for value in ("look", "pass", "damaged", "skipped", "")}


# ---- what is checked -----------------------------------------------------------------------------


def test_it_says_how_much_was_checked_and_starts_with_the_files_that_need_it(
    qtbot: Any, service: AutomationService
) -> None:
    page = _page(qtbot, service)
    assert page.coverage.text() == "3 of 6 tracks were checked · 2 by an older version"
    # Without a selection it proposes the files an older version checked.
    assert page.cards.value() == OUTDATED
    assert page.start_button.text() == "Check 2 files" and page.start_button.isEnabled()
    assert page.summary.headline_label.text() == "2 files to check"
    assert page.steps.names == ("Scope", "Check", "Review")
    assert page.steps.current == PAGE_SCOPE
    assert not page.table.isVisible() and not page.bar.isVisible()
    page.cards.set_value(NEVER)
    assert page.start_button.text() == "Check 3 files"
    page.cards.set_value(SELECTED)
    assert not page.start_button.isEnabled()
    assert page.summary.headline_label.text() == (
        "Select tracks in Library first, or choose another card."
    )


def test_a_folder_is_counted_before_the_check(
    qtbot: Any, tmp_path: Path, service: AutomationService
) -> None:
    page = _page(qtbot, service)
    assert not page.folder.isVisible()
    page.cards.set_value(PLACE)
    assert page.folder.isVisible()
    box = page.folder.widgets["folder"]
    box.setText(str(tmp_path / "Music" / "Synthetic Act" / "Two"))
    _counted(qtbot, page)
    assert page.start_button.text() == "Check 2 files"
    elsewhere = tmp_path / "Elsewhere"
    box.setText(str(elsewhere))
    _counted(qtbot, page)
    assert not page.start_button.isEnabled()
    assert page.start_button.toolTip() == f"{elsewhere} isn't there."
    elsewhere.mkdir()
    page.refresh_counts()
    _counted(qtbot, page)
    assert page.start_button.toolTip() == "No track of the library is in this folder."
    # Half a path is no folder; an empty box is the whole library.
    box.setText("Music")
    _counted(qtbot, page)
    assert not page.start_button.isEnabled()
    box.setText("")
    _counted(qtbot, page)
    assert page.start_button.text() == "Check 6 files"


def test_the_selection_is_checked_and_nothing_else(
    qtbot: Any, tmp_path: Path, service: AutomationService, verdicts: list[str]
) -> None:
    page = _page(qtbot, service)
    chosen = (song(tmp_path, "Checked"), song(tmp_path, "New Damage"))
    page.set_scope("", chosen, 2)
    assert page.cards.value() == SELECTED
    _check(qtbot, page)
    assert sorted(verdicts) == ["Checked", "New Damage"]
    # Its last verdict beside today's, the damaged file first.
    page.chips.set_value("")
    assert _listed(page) == {
        "New Damage": ("Never checked", "Damaged"),
        "Checked": ("Damaged", "Passes"),
    }
    # Another selection: the list says that it is about other files.
    page.set_scope("", (song(tmp_path, "New"),), 1)
    assert page.summary.stale_label.isVisible() and page.steps.current == PAGE_SCOPE
    # No file is left for this card: it says so beside the button that is off.
    page.cards.set_value(OUTDATED)
    _check(qtbot, page)
    page.cards.set_value(NEVER)
    assert page.summary.stale_label.isVisible() and page.start_button.isEnabled()
    page.cards.set_value(OUTDATED)
    assert not page.start_button.isEnabled() and not page.summary.stale_label.isVisible()
    assert page.summary.note_label.text() == page.start_button.toolTip()
    page.cards.set_value(SELECTED)
    # Missing names must not quietly narrow the check.
    page.set_scope("", (song(tmp_path, "New"),), 20_000)
    assert not page.start_button.isEnabled()
    assert "Select tracks in Library first" in page.start_button.toolTip()


# ---- the check and its results -------------------------------------------------------------------


def test_every_verdict_fits_its_column_in_a_large_text_size(
    qtbot: Any, service: AutomationService, verdicts: list[str]
) -> None:
    page = _page(qtbot, service)
    page.setStyleSheet("QTableView { font-size: 26px; }")
    page.cards.set_value(NEVER)
    _check(qtbot, page)
    font = page.table.font()
    font.setBold(True)
    room = QFontMetrics(font).horizontalAdvance("Can be repaired") + 24  # the badge's own edge
    assert page.table.columnWidth(1) >= room and page.table.columnWidth(2) >= room
    # A width the person set stays.
    page.table.horizontalHeader().resizeSection(1, 90)
    page.cards.set_value(OUTDATED)
    _check(qtbot, page)
    assert page.table.columnWidth(1) == 90


def test_files_never_checked_get_a_verdict_and_the_worst_are_listed_first(
    qtbot: Any, tmp_path: Path, service: AutomationService, verdicts: list[str]
) -> None:
    before = {name: song(tmp_path, name).read_bytes() for name in SONGS}
    page = _page(qtbot, service)
    page.cards.set_value(NEVER)
    _check(qtbot, page)
    assert sorted(verdicts) == ["New", "New Damage", "New Header"]
    assert _counts(page) == {"look": 2, "pass": 1, "damaged": 1, "skipped": 0, "": 3}
    assert page.chips.value() == "look"
    assert list(_listed(page).items()) == [
        ("New Damage", ("Never checked", "Damaged")),
        ("New Header", ("Never checked", "Can be repaired")),
    ]
    assert page.summary.headline_label.text() == "2 files need a look"
    assert page.outcome.message_label.text() == "Checked 3 files. No file changed."
    assert page.steps.current == PAGE_REVIEW
    # Today's damage is red; what is known from before never is.
    model = page.model
    assert model.data(model.index(0, 2), STATE_KEY_ROLE) == "failed"
    assert model.data(model.index(0, 1), STATE_KEY_ROLE) == "not_started"
    # The pane says why, and both places lead to the repair.
    assert "Replace this file with a good copy" in page.why.note.text()
    opened: list[bool] = []
    page.repair_requested.connect(lambda: opened.append(True))
    page.outcome.buttons[0].click()
    page.table.selectRow(1)
    assert page.why.note.text() == "Repair files can correct the playing time."
    page.why.buttons[0].click()
    assert opened == [True, True]
    assert page.coverage.text() == "6 of 6 tracks were checked · 2 by an older version"
    # Nothing is left to check there, and no file was written.
    assert not page.start_button.isEnabled()
    assert page.start_button.toolTip() == "Every track was checked."
    assert {name: song(tmp_path, name).read_bytes() for name in SONGS} == before


def test_a_file_an_older_version_called_damaged_says_so_beside_todays_verdict(
    qtbot: Any, tmp_path: Path, service: AutomationService, verdicts: list[str]
) -> None:
    page = _page(qtbot, service)
    _check(qtbot, page)
    assert sorted(verdicts) == ["Old Damage", "Old Two"]
    assert page.summary.headline_label.text() == "No damage found"
    # A clean check lists the files that pass: an empty list would say nothing.
    assert page.chips.value() == "pass"
    assert _listed(page)["Old Damage"] == ("Damaged", "Passes")
    assert "Nothing wrong was found" in page.why.text.text()
    assert "Found by an older version:" in page.why.text.text()
    assert count_outdated(service.session_factory) == 0
    assert not page.start_button.isEnabled()
    page.chips.set_value("damaged")
    assert page.model.rowCount() == 0
    assert page.list_note.text() == "Nothing listed here. Choose another filter above."


def test_a_file_that_could_not_be_checked_is_listed_with_the_reason(
    qtbot: Any, tmp_path: Path, service: AutomationService, verdicts: list[str]
) -> None:
    changed = song(tmp_path, "Old Two")
    changed.write_bytes(changed.read_bytes() + b"\0")
    page = _page(qtbot, service)
    _check(qtbot, page)
    assert page.outcome.message_label.text() == (
        "Checked 1 file. No file changed. 1 file could not be checked."
    )
    page.chips.set_value("skipped")
    assert _listed(page) == {"Old Two": ("Damaged", "Not checked")}
    assert page.why.text.text().startswith("The file changed since the last scan.")
    # It still waits for its check.
    assert page.start_button.text() == "Check 1 file"


def test_a_long_list_is_cut_and_says_so(
    qtbot: Any, service: AutomationService, verdicts: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = module.checked_files
    monkeypatch.setattr(
        module, "checked_files", lambda *args, **more: real(*args, **{**more, "limit": 2})
    )
    page = _page(qtbot, service)
    page.cards.set_value(NEVER)
    _check(qtbot, page)
    page.chips.set_value("")
    assert (page.model.rowCount(), page.chips.count("")) == (2, 3)
    assert page.list_note.text() == (
        "Lists 2 of 3 results. Check a smaller scope to list the rest."
    )


# ---- Pause, Continue and Cancel ------------------------------------------------------------------


class _Held:
    """Holds the check at its second file."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reached, self.release = threading.Event(), threading.Event()
        self.pause_asked = threading.Event()
        self.read: list[str] = []
        monkeypatch.setattr(engine, "CHUNK", 1)
        real = engine.inspect_audio_integrity

        def held(record: Any, **arguments: Any) -> Any:
            self.read.append(record.path.stem)
            if len(self.read) == 2:
                self.reached.set()
                assert self.release.wait(20)
            return real(record, **arguments)

        monkeypatch.setattr(engine, "inspect_audio_integrity", held)
        pause = AutomationService.pause_operation_run

        def asked(service: AutomationService, run_id: str) -> dict[str, Any]:
            answer = pause(service, run_id)
            self.pause_asked.set()
            return answer

        monkeypatch.setattr(AutomationService, "pause_operation_run", asked)


def _pause(qtbot: Any, page: IntegrityCheckPage, held: _Held) -> None:
    page.start_button.click()
    assert _waited(qtbot, held.reached)
    qtbot.waitUntil(page.pause_button.isEnabled, timeout=10_000)
    assert page.steps.current == PAGE_CHECK and not page.summary.isVisible()
    _press_pause(qtbot, page, held)
    qtbot.waitUntil(lambda: page.paused and page._results is not None, timeout=20_000)


def _press_pause(qtbot: Any, page: IntegrityCheckPage, held: _Held) -> None:
    """Pause reaches the run before the held file goes on."""

    page.pause_button.click()
    assert _waited(qtbot, held.pause_asked)
    held.release.set()


def _waited(qtbot: Any, event: threading.Event) -> bool:
    qtbot.waitUntil(event.is_set, timeout=20_000)
    return True


def test_a_paused_check_shows_what_it_found_and_offers_only_continue(
    qtbot: Any, tmp_path: Path, service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = _Held(monkeypatch)
    page = _page(qtbot, service)
    page.cards.set_value(PLACE)
    _counted(qtbot, page)
    _pause(qtbot, page, held)
    assert page.run_line.title_label.text() == "Paused"
    assert page.continue_button.isVisible() and not page.pause_button.isVisible()
    # One way to go on (0.9.8): Check is gone, and pressing it says why.
    assert not page.start_button.isVisible() and page.start() is False
    assert not page.cards.isEnabled()
    assert page.chips.count("") == 2
    # Opening the tool again keeps the paused check's card.
    page.set_scope(OUTDATED)
    assert page.cards.value() == PLACE
    page.continue_button.click()
    qtbot.waitUntil(lambda: page._job.run.get("status") == "completed", timeout=20_000)
    qtbot.waitUntil(lambda: page.chips.count("") == 6, timeout=20_000)
    # Continue of a whole folder reads no file twice.
    assert sorted(held.read) == sorted(SONGS)
    page.chips.set_value("")
    assert _listed(page)["Checked"][0] == "Damaged" and _listed(page)["New"][0] == "Never checked"


def test_cancel_asks_first_and_keeps_the_verdicts(
    qtbot: Any, service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = _Held(monkeypatch)
    answers = [False, True]
    asked: list[str] = []

    def confirm(_parent: Any, name: str, _run: Any, **_more: Any) -> bool:
        asked.append(name)
        return answers.pop(0)

    monkeypatch.setattr(job_choices, "confirm_run_cancel", confirm)
    page = _page(qtbot, service)
    page.cards.set_value(NEVER)
    _pause(qtbot, page, held)
    page.cancel_button.click()
    assert page.paused
    page.cancel_button.click()
    qtbot.waitUntil(lambda: page.outcome.isVisible(), timeout=20_000)
    assert asked == ["Checking files for damage"] * 2
    assert page.outcome.message_label.text().startswith("Cancelled after 2 files.")
    _counted(qtbot, page)
    assert page.start_button.text() == "Check 1 file"


def test_another_window_finds_the_paused_check_with_its_card(
    qtbot: Any, tmp_path: Path, service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = _Held(monkeypatch)
    page = _page(qtbot, service)
    folder = str(tmp_path / "Music" / "Synthetic Act" / "One")
    page.cards.set_value(PLACE)
    page.folder.widgets["folder"].setText(folder)
    _counted(qtbot, page)
    _pause(qtbot, page, held)

    later = _page(qtbot, service)
    later.recheck.follow_paused(service.session_factory)
    qtbot.waitUntil(lambda: later.paused and later._results is not None, timeout=20_000)
    assert later.cards.value() == PLACE
    assert later.folder.widgets["folder"].text() == folder
    assert later.continue_button.isVisible() and later.chips.count("") == 2
    # What was known before the check is gone with that window; it says so.
    later.chips.set_value("")
    assert {earlier for earlier, _today in _listed(later).values()} == {"Not known"}
    later.continue_button.click()
    qtbot.waitUntil(lambda: later.chips.count("") == 4, timeout=20_000)
    assert later._job.run["status"] == "completed"


# ---- the background server and a read-only window ------------------------------------------------


class _ReadOnly:
    """A window's service while another process writes."""

    def __init__(self, service: AutomationService) -> None:
        self.session_factory = service.session_factory

    def derived_writes_allowed(self) -> bool:
        return False


class _SlowServer(DesktopServer):
    """A background server whose single request ends after its limit. The check takes longer than
    that; only a run reaches its end."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self.submitted: list[tuple[str, dict[str, Any]]] = []
        self.controls: list[str] = []
        self.polls = 0

    def call(self, operation: str, arguments: Mapping[str, Any], **_more: Any) -> dict[str, Any]:
        raise AssertionError(f"{operation} was asked for as one request")

    def submit(self, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        self.submitted.append((operation, dict(arguments)))
        self._service.operation_runs.background = True
        return self._service.submit_operation_run(operation, dict(arguments))

    def get(self, run_id: str, **_more: Any) -> dict[str, Any]:
        self.polls += 1
        time.sleep(0.05)
        return self._service.get_operation_run(run_id)

    def control(self, run_id: str, action: str) -> dict[str, Any]:
        self.controls.append(action)
        return self._service.pause_operation_run(run_id)

    def resume(self, run_id: str, _confirmation: str | None) -> dict[str, Any]:
        self.controls.append("resume")
        return self._service.resume_operation_run(run_id)


def test_the_background_server_does_the_check_as_a_run(
    qtbot: Any, service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = _Held(monkeypatch)
    server = _SlowServer(service)
    page = _page(qtbot, service, server=server, local=lambda: _ReadOnly(service))
    page.cards.set_value(NEVER)
    page.start_button.click()
    assert _waited(qtbot, held.reached)
    qtbot.waitUntil(lambda: server.polls > 2, timeout=20_000)
    assert "background server" in page.run_line.note_label.text()
    qtbot.waitUntil(page.pause_button.isEnabled, timeout=10_000)
    _press_pause(qtbot, page, held)
    qtbot.waitUntil(lambda: page.paused and page._results is not None, timeout=20_000)
    page.continue_button.click()
    qtbot.waitUntil(
        lambda: page._job.run["status"] == "completed" and page.chips.count("") == 3,
        timeout=20_000,
    )
    ((operation, arguments),) = server.submitted
    assert operation == "library.integrity_recheck.run"
    assert arguments["which"] == "never_checked" and server.controls == ["pause", "resume"]
    assert page.outcome.message_label.text().startswith("Checked")


def test_a_read_only_window_turns_check_off_until_writing_is_available(
    qtbot: Any, service: AutomationService, verdicts: list[str]
) -> None:
    page = _page(qtbot, service)
    page.write_blocker = lambda *_: "This window only reads."
    page.refresh_write_access()
    assert page.notice.isVisible() and not page.start_button.isEnabled()
    page.start_button.click()
    assert verdicts == []
    page.write_blocker = None
    page.refresh_write_access()
    assert page.start_button.isEnabled()


def test_a_window_that_lost_writing_since_display_checks_access_at_the_click(
    qtbot: Any, service: AutomationService, verdicts: list[str]
) -> None:
    page = _page(qtbot, service)
    asked: list[str] = []

    def blocker(action: str, _retry: Callable[[], None]) -> str | None:
        asked.append(action)
        return "This window only reads."

    page.write_blocker = blocker
    assert page.start_button.isEnabled()
    asked.clear()
    page.start_button.click()
    assert asked == ["check files for damage"] and verdicts == []
    assert page.outcome.message_label.text() == "This window only reads."
    page.write_blocker = None
    _check(qtbot, page)
    assert sorted(verdicts) == ["Old Damage", "Old Two"]


def test_a_refused_check_says_so_and_leaves_the_page_ready(
    qtbot: Any, service: AutomationService
) -> None:
    page = _page(qtbot, service, local=lambda: _ReadOnly(service))
    page.start_button.click()
    qtbot.waitUntil(lambda: page.outcome.isVisible() and not page._busy, timeout=20_000)
    assert page.outcome.property("outcome") == "danger"
    assert page.start_button.isEnabled() and page.steps.current == PAGE_SCOPE


def test_the_table_paints_only_what_it_is_asked_for() -> None:
    model = module.ResultsModel()
    model.show_rows([module.CheckRow("C:/Music/a.mp3", "a.mp3", "pass", "never")])
    index = model.index(0, 0)
    assert model.data(index, Qt.ItemDataRole.ToolTipRole) == "C:/Music/a.mp3"
    assert model.data(index, STATE_KEY_ROLE) is None
    assert model.rowCount(index) == 0


def test_a_page_that_is_not_open_does_not_measure_the_whole_list(
    qtbot: Any, service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The results arrive when the person is on another page: the columns are fitted to a part of
    the list, at least to as many rows as a window shows."""

    page = _page(qtbot, service)
    page.hide()
    page.model.show_rows([CheckRow(f"{n}.mp3", f"{n}.mp3", "pass", "pass") for n in range(3_000)])
    measured: set[int] = set()
    data = ResultsModel.data

    def counted(model: ResultsModel, index: Any, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        measured.add(index.row())
        return data(model, index, role)

    monkeypatch.setattr(ResultsModel, "data", counted)
    page._fit_verdicts()
    assert 60 <= len(measured) <= 100
    page._kept.shutdown()  # type: ignore[attr-defined]
