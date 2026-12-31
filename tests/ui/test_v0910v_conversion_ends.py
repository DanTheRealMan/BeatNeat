"""0.9.10: however a conversion ends, the page says what became of each file, with its Undo. The
journal knows it; a run that failed or was interrupted has no result of its own."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from sqlalchemy.exc import OperationalError
from tests.ui.test_format_conversion_page import (
    EXECUTE,
    PLAN,
    RUN,
    UNDO,
    _cells,
    _choose,
    _converted,
    _idle,
    _item,
    _page,
    _plan,
    _run,
    _Service,
)
from tests.unit.automation.test_v0910v_conversion_goes_on import _interrupted, _tapes

from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.desktop_server import (
    DesktopServerDisconnected,
    DesktopServerUnavailable,
)
from beatneat.automation.format_conversion_operations import FormatConversionOperations
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.ui import format_conversion_page as module
from beatneat.ui.format_conversion_files import (
    FileRow,
    plan_row,
    quieter_lines,
    result_text,
    why,
)
from beatneat.ui.format_conversion_page import FormatConversionPage
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.tool_steps import PAGE_APPLY

INTERRUPTED = "The conversion was interrupted."


def _known(*states: tuple[Path, str]) -> dict[str, Any]:
    """What the journal has of these files."""

    return {
        "run_id": RUN,
        "files": [
            {
                "id": f"{number:032x}",
                "scope": str(song),
                "state": state,
                "message": INTERRUPTED if state == "FAILED" else "",
                "again": state == "FAILED",
            }
            for number, (song, state) in enumerate(states, start=1)
        ],
    }


def _songs(folder: Path, count: int = 4) -> list[Path]:
    return [folder / f"{number} Tape.wav" for number in range(1, count + 1)]


def _said(page: FormatConversionPage) -> str:
    return page.outcome.message_label.text() if page.outcome.isVisible() else ""


def _converting(
    qtbot: Any,
    service: _Service,
    songs: list[Path],
    *,
    confirm: Callable[[QWidget, Any], bool] = lambda *_: True,
) -> tuple[FormatConversionPage, list[bool]]:
    page = _page(qtbot, service, *songs, confirm=confirm)
    wrote: list[bool] = []
    page.wrote.connect(lambda: wrote.append(True))
    _plan(qtbot, page)
    page.write_button.click()
    _idle(qtbot, page)
    return page, wrote


# How it ends --------------------------------------------------------------------------------------


def test_an_interrupted_conversion_shows_every_file_and_goes_on(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path)
    service = _Service([_item(song, retire_source=True) for song in songs])
    service.runs = [_run("interrupted", progress={"done": 0, "total": 4})]
    # The third was taken back at the start, and the fourth was never reached.
    service.known = _known((songs[0], "COMMITTED"), (songs[1], "COMMITTED"), (songs[2], "FAILED"))
    asked: list[Any] = []
    page, wrote = _converting(
        qtbot, service, songs, confirm=lambda _page, spec: not asked.append(spec)
    )

    assert _cells(page, 3) == ["Converted", "Converted", "Waits for its turn", "Waits for its turn"]
    assert _said(page) == (
        "The conversion was interrupted. Converted 2 files to FLAC, level 8. "
        "Continue converts the 2 files that are left."
    )
    assert "2 of 4 files" in page.run_line.progress_label.text()
    assert wrote == [True]
    # What is converted can be undone at once.
    assert page.undo_button.isVisible() and page.undo_button.isEnabled()
    assert page.undo_button.text() == "Undo 2 conversions…"
    page.files.selectRow(1)
    page._undo_one()
    _idle(qtbot, page)
    assert service.asked(UNDO) == [{"operation_id": f"{2:032x}"}]
    assert _cells(page, 3)[1] == "Undone"

    # The rest is converted by another run, and the song that was undone stays as it is.
    service.known = _known(
        (songs[0], "COMMITTED"),
        (songs[1], "UNDONE"),
        (songs[2], "COMMITTED"),
        (songs[3], "COMMITTED"),
    )
    again = {**_run("completed"), "run_id": "c" * 32}
    service.resume_operation_run = lambda _run_id: again  # type: ignore[attr-defined]
    assert page.continue_button.isVisible() and page.continue_button.isEnabled()
    page.continue_button.click()
    qtbot.waitUntil(lambda: page._run.get("status") == "completed" and not page._work.busy)
    assert _cells(page, 3) == ["Converted", "Undone", "Converted", "Converted"]
    assert _said(page) == "Converted 3 files to FLAC, level 8. 1 was undone."
    page.shutdown()


@pytest.mark.parametrize("status", ["failed", "cancelled", "refused"])
def test_a_conversion_without_a_result_is_told_from_the_journal(
    qtbot: Any, tmp_path: Path, status: str
) -> None:
    """Before, the page said "Nothing was converted" here, and offered no Undo."""

    songs = _songs(tmp_path)
    service = _Service([_item(song, retire_source=True) for song in songs])
    service.runs = [_run(status, error={"message": "The disk is full"})]
    service.known = _known(
        (songs[0], "COMMITTED"), (songs[1], "STAGED"), (songs[2], "RECOVERY_REQUIRED")
    )
    page, wrote = _converting(qtbot, service, songs)

    assert _cells(page, 3) == [
        "Converted",
        "Stopped part-way. The next start of BeatNeat puts it right.",
        "Not finished: Activity says what to do",
        "Not converted",
    ]
    said = _said(page)
    assert "Converted 1 file to FLAC" in said
    assert "Nothing was converted" not in said
    assert "1 stopped part-way" in said and "1 file was not reached" in said
    assert said.endswith("The disk is full.")
    assert wrote == [True]
    # Undo also puts back a song that stopped in the middle.
    assert page.undo_button.text() == "Undo 3 conversions…" and page.undo_button.isEnabled()
    # The step did not end, and what it did not reach can be planned again.
    assert page.steps.fact(PAGE_APPLY) == "Not finished"
    assert page.plan_button.text() == "Plan the other 1 file" and page.plan_button.isEnabled()
    page.plan_button.click()
    _idle(qtbot, page)
    assert service.asked(PLAN)[-1]["request"]["scope"] == {"paths": [str(songs[3])]}
    page.shutdown()


def test_nothing_is_claimed_when_the_journal_cannot_be_read(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path, 2)
    service = _Service([_item(song) for song in songs])
    service.runs = [_run("failed", error={"message": "The database is locked"})]
    page, wrote = _converting(qtbot, service, songs)

    assert _cells(page, 3) == ["Look in Activity", "Look in Activity"]
    assert _said(page).startswith("Some files may be converted")
    assert "Nothing was converted" not in _said(page)
    assert wrote == [True]
    page.shutdown()


def test_nothing_was_converted_is_said_only_when_the_journal_says_so(
    qtbot: Any, tmp_path: Path
) -> None:
    songs = _songs(tmp_path, 2)
    service = _Service([_item(song) for song in songs])
    service.runs = [_run("failed", error={"message": "The drive is away"})]
    service.known = _known()
    page, wrote = _converting(qtbot, service, songs)
    assert _said(page) == "Nothing was converted. 2 files were not reached. The drive is away."
    assert wrote == []
    page.shutdown()


# The rest of a first part -------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["completed", "cancelled", "failed"])
def test_what_a_first_part_did_not_do_is_planned_with_the_others(
    qtbot: Any, tmp_path: Path, status: str
) -> None:
    songs = _songs(tmp_path)
    service = _Service([_item(song) for song in songs[:3]])
    service.plan_values = {"pilot": {"remaining_paths": [str(songs[3])]}}
    whole = status == "completed"
    service.runs = [_run(status)]
    service.known = _known(*((song, "COMMITTED") for song in songs[: 3 if whole else 1]))
    page, _wrote = _converting(qtbot, service, songs)

    count = 1 if whole else 3
    left = "1 file is left to convert" if whole else "3 files are left to convert"
    assert page.summary.headline_label.text() == left
    note = page.summary.note_label.text()
    assert note.startswith("The first files are converted") is whole
    assert whole or note.startswith("These files are not converted")
    assert page.plan_button.text() == f"Plan the other {count} file{'' if whole else 's'}"
    page.plan_button.click()
    _idle(qtbot, page)
    request = service.asked(PLAN)[-1]["request"]
    assert request["scope"] == {"paths": [str(song) for song in songs[-count:]]}
    assert not request["pilot_first"]
    page.shutdown()


# A server that went away --------------------------------------------------------------------------


class _Server:
    """A server's connection that can be cut; the window's own database goes on answering."""

    def __init__(self, service: _Service) -> None:
        self.service = service
        self.away = False

    def _through(self) -> _Service:
        if self.away:
            raise DesktopServerUnavailable("The server doesn't answer")
        return self.service

    def run_operation(self, operation: str, arguments: Any, **_values: Any) -> dict[str, Any]:
        return self._through().invoke(operation, dict(arguments))

    call = run_operation

    def submit(self, operation: str, arguments: Any) -> dict[str, Any]:
        return self._through().submit_operation_run(operation, arguments, transport="api")

    def get(self, run_id: str, **_values: Any) -> dict[str, Any]:
        return self._through().get_operation_run(run_id)

    def list(self, *, operation: str, limit: int) -> dict[str, Any]:
        return self._through().list_operation_runs(operation=operation, limit=limit)

    def resume(self, run_id: str, _arguments: Any) -> dict[str, Any]:
        return self._through().resume_operation_run(run_id)  # type: ignore[attr-defined]


def _server_page(
    qtbot: Any, service: _Service, local: Any, songs: list[Path]
) -> tuple[FormatConversionPage, list[_Server]]:
    servers: list[_Server] = []

    def factory() -> ToolServerService:
        servers.append(_Server(service))
        return ToolServerService(local, servers[-1])  # type: ignore[arg-type]

    page = FormatConversionPage(factory, confirm=lambda *_: True, journal=service.journal)
    qtbot.addWidget(page)
    page.open_selection(songs, UserSettings())
    page.resize(1040, 760)
    page.show()
    _idle(qtbot, page)
    return page, servers


def test_a_server_that_ends_is_noticed_and_continue_goes_to_the_next_one(
    qtbot: Any, tmp_path: Path
) -> None:
    songs = _songs(tmp_path, 2)
    service = _Service([_item(song) for song in songs])
    service.runs = [_run("running", progress={"done": 0, "total": 2})]
    # The window reads the same database, which says that the run's program ended.
    local = SimpleNamespace(get_operation_run=lambda _run_id: _run("interrupted"))
    page, servers = _server_page(qtbot, service, local, songs)
    page.plan_button.click()
    _idle(qtbot, page)
    page.write_button.click()
    qtbot.waitUntil(lambda: page._run.get("status") == "running")
    service.known = _known((songs[0], "COMMITTED"))
    servers[-1].away = True
    qtbot.waitUntil(lambda: page.continue_button.isVisible() and not page._work.busy)
    assert _cells(page, 3) == ["Converted", "Waits for its turn"]
    assert "The conversion was interrupted. Converted 1 file" in _said(page)

    before = len(servers)
    service.known = _known((songs[0], "COMMITTED"), (songs[1], "COMMITTED"))
    service.resume_operation_run = lambda _run_id: _run("completed")  # type: ignore[attr-defined]
    page.continue_button.click()
    qtbot.waitUntil(lambda: _cells(page, 3) == ["Converted", "Converted"])
    assert len(servers) == before + 1
    page.shutdown()


def test_a_start_without_an_answer_is_found_in_the_database(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path, 2)
    service = _Service([_item(song) for song in songs])

    def lost(*_arguments: Any, **_values: Any) -> dict[str, Any]:
        raise DesktopServerDisconnected("No answer")

    service.submit_operation_run = lost  # type: ignore[method-assign]
    asked = {"arguments": {"confirmation_id": "a" * 64}, "submitted_at": "9999-01-01T00:00:00Z"}
    service.runs = [_run("completed", **asked, result=_converted(*songs))]
    service.known = _known((songs[0], "COMMITTED"), (songs[1], "COMMITTED"))
    page = _page(qtbot, service, *songs)
    service.earlier = [_run("completed")]
    _plan(qtbot, page)
    page.write_button.click()
    _idle(qtbot, page)
    assert _cells(page, 3) == ["Converted", "Converted"]
    assert _said(page) == "Converted 2 files to FLAC, level 8."
    page.shutdown()


def test_an_undo_without_an_answer_is_told_from_the_journal(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path, 3)
    service = _Service([_item(song) for song in songs])
    service.runs = [_run("completed", result=_converted(*songs))]
    page, _wrote = _converting(qtbot, service, songs)
    service.known = _known(
        (songs[0], "COMMITTED"), (songs[1], "UNDO_STARTED"), (songs[2], "UNDONE")
    )

    def lost(_operation: str) -> dict[str, Any]:
        raise DesktopServerDisconnected("No answer")

    service.undo = lost
    page.undo_button.click()
    _idle(qtbot, page)
    assert _cells(page, 3) == [
        "Converted",
        "Stopped part-way. The next start of BeatNeat puts it right.",
        "Undone",
    ]
    assert "1 conversion undone." in _said(page)
    assert page.undo_button.text() == "Undo 2 conversions…"
    page.shutdown()


@pytest.mark.parametrize("reached", ["UNDONE", "COMMITTED", "UNDO_STARTED"])
def test_an_undo_that_the_database_ends_is_told_from_the_journal(
    qtbot: Any, tmp_path: Path, reached: str
) -> None:
    """The database can break off before, in or after an Undo. Before, the page said an SQL
    sentence, forgot what was undone already, and went on showing those files as converted."""

    songs = _songs(tmp_path, 3)
    service = _Service([_item(song) for song in songs])
    service.runs = [_run("completed", result=_converted(*songs))]
    page, _wrote = _converting(qtbot, service, songs)
    service.known = _known((songs[0], "COMMITTED"), (songs[1], reached), (songs[2], "UNDONE"))
    asked: list[str] = []

    def undo(operation: str) -> dict[str, Any]:
        asked.append(operation)
        if len(asked) == 2:
            raise OperationalError("INSERT INTO x VALUES (?)", {}, Exception("database is locked"))
        return {"state": "UNDONE"}

    service.undo = undo
    page.undo_button.click()
    _idle(qtbot, page)
    assert len(asked) == 2
    second = {
        "UNDONE": "Undone",
        "COMMITTED": "Converted",
        "UNDO_STARTED": "Stopped part-way. The next start of BeatNeat puts it right.",
    }
    assert _cells(page, 3) == ["Converted", second[reached], "Undone"]
    undone = "2 conversions" if reached == "UNDONE" else "1 conversion"
    assert _said(page).startswith(f"{undone} undone. The Undo stopped: The database did not answer")
    assert "SQL" not in _said(page) and "INSERT" not in _said(page)
    page.shutdown()


def test_an_undo_that_went_wrong_shows_what_the_journal_knows(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path, 2)
    service = _Service([_item(song, retire_source=True) for song in songs])
    service.runs = [_run("completed", result=_converted(*songs))]
    page, _wrote = _converting(qtbot, service, songs)
    service.known = _known((songs[0], "UNDO_FAILED"), (songs[1], "UNDONE"))

    def undo(operation: str) -> dict[str, Any]:
        if operation == f"{1:032x}":
            raise ValueError("The recovery copy is gone")
        return {"state": "UNDONE"}

    service.undo = undo
    page.undo_button.click()
    _idle(qtbot, page)
    assert _cells(page, 3) == ["Not finished: Activity says what to do", "Undone"]
    assert "The recovery copy is gone." in _said(page)
    assert page.undo_button.text() == "Undo 1 conversion…"
    page.shutdown()


def test_a_song_that_an_undo_left_at_its_place_is_still_a_converted_one(
    qtbot: Any, tmp_path: Path
) -> None:
    (song,) = _songs(tmp_path, 1)
    service = _Service([_item(song, retire_source=True)])
    service.runs = [_run("completed", result=_converted(song))]
    page, _wrote = _converting(qtbot, service, [song])
    kept = "Undo changed nothing. The song was changed since the conversion, so it stays."
    service.known = _known((song, "UNDO_FAILED"))
    service.known["files"][0] |= {"message": kept, "stays": True}
    service.undo = lambda _operation: {"state": "UNDO_FAILED", "message": kept}
    page.undo_button.click()
    _idle(qtbot, page)
    assert _cells(page, 3) == ["Converted"] and kept in _said(page)
    (row,) = page._rows
    assert why(row).text == f"Converted. {kept}"
    page.shutdown()


# After BeatNeat was started again -----------------------------------------------------------------


def test_a_refused_continue_can_be_asked_again(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path, 2)
    service = _Service([_item(song) for song in songs])
    service.runs = [_run("interrupted")]
    service.known = _known((songs[0], "COMMITTED"))
    page, _wrote = _converting(qtbot, service, songs)

    def away(_run_id: str) -> dict[str, Any]:
        raise ValueError("A drive doesn't answer. Connect it, then try again.")

    service.resume_operation_run = away  # type: ignore[attr-defined]
    page.continue_button.click()
    _idle(qtbot, page)
    assert "A drive doesn't answer. Connect it, then try again." in _said(page)
    assert _cells(page, 3) == ["Converted", "Waits for its turn"]
    assert page.continue_button.isVisible() and page.continue_button.isEnabled()

    service.known = _known((songs[0], "COMMITTED"), (songs[1], "COMMITTED"))
    service.resume_operation_run = lambda _run_id: _run("completed")  # type: ignore[attr-defined]
    page.continue_button.click()
    _idle(qtbot, page)
    assert _cells(page, 3) == ["Converted", "Converted"]
    page.shutdown()


@pytest.mark.parametrize("state", ["paused", "interrupted"])
@pytest.mark.parametrize("what", ["no answer", "continued elsewhere"])
def test_a_continue_that_went_on_all_the_same_shows_its_conversion(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str, state: str
) -> None:
    """The answer got lost, or another window continued it: the rows say what is true."""

    tapes = _tapes(tmp_path)
    if state == "interrupted":
        _interrupted(tapes, "the original is away")
    with closing(AutomationService.open(tapes.paths)) as service:
        recover_media_transactions(service.session_factory)
        page = _page(qtbot, service, *tapes.songs, settings=service._settings())

        def settled() -> bool:
            return not (page._work.busy or page._timer.isActive() or page._runs_now())

        if state == "interrupted":
            page.outcome.buttons[0].click()
        else:
            _choose(page.location, "replace")
            page.plan_button.click()
            qtbot.waitUntil(settled, timeout=60_000)
            _pause_after_the_first(service, monkeypatch)
            page.write_button.click()
        qtbot.waitUntil(settled, timeout=60_000)
        run_id = page._run["run_id"]
        assert page._run["status"] == state and page.continue_button.isEnabled()

        go_on = service.resume_operation_run
        if what == "no answer":

            def lost(run_id: str) -> dict[str, Any]:
                go_on(run_id)
                raise DesktopServerDisconnected("The background server stopped answering.")

            monkeypatch.setattr(service, "resume_operation_run", lost)
        else:
            assert go_on(run_id)["status"] in {"queued", "running", "completed"}
        page.continue_button.click()
        qtbot.waitUntil(settled, timeout=60_000)

        assert _cells(page, 3) == ["Converted"] * 3
        assert _said(page).startswith("Converted 3 files to FLAC")
        assert run_id not in _said(page)
        assert page.undo_button.isVisible() and page.undo_button.isEnabled()
        assert page.undo_button.text() == "Undo 3 conversions…"
        assert tapes.files() == ["1 Tape.flac", "2 Tape.flac", "3 Tape.flac"]
        page.shutdown()


def _pause_after_the_first(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> None:
    real, seen = FormatConversionOperations._project, list[bool]()

    def pausing(self: FormatConversionOperations, *arguments: Any, **values: Any) -> Any:
        if not seen:
            seen.append(True)
            (run,) = service.list_operation_runs(operation=EXECUTE, limit=1)["runs"]
            service.pause_operation_run(run["run_id"])
        return real(self, *arguments, **values)

    monkeypatch.setattr(FormatConversionOperations, "_project", pausing)


_ASKED: dict[str, Any] = {"target": "flac", "quality": 5, "location": "replace"}


@pytest.mark.parametrize("status", ["interrupted", "failed", "refused", "cancelled"])
def test_a_new_window_plans_the_files_that_an_earlier_conversion_left(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """The plan says what was asked for, so the rest is planned in the same way, whatever the
    cards of the new window say."""

    songs = _songs(tmp_path, 3)
    service = _Service([_item(song) for song in songs[1:]])
    service.earlier = [_run(status)]
    service.runs = [_run(status, arguments={"confirmation_id": "e" * 64})]
    service.known = _known((songs[0], "COMMITTED"), (songs[1], "FAILED"))
    items = [_item(song) for song in songs]
    plan = {"items": items, "target": "flac", "request": _ASKED}
    monkeypatch.setattr(module, "confirmed_files", lambda *_arguments: plan)
    page = _page(qtbot, service, tmp_path / "Another.wav")
    if status == "cancelled":
        # Somebody ended it on purpose.
        assert _said(page) == ""
        page.shutdown()
        return
    assert _said(page) == "An earlier conversion did not finish."
    page.outcome.buttons[0].click()
    _idle(qtbot, page)
    if status == "interrupted":
        # Continue does the rest, or Cancel and a new plan.
        assert page.continue_button.isVisible()
        ended = _run("cancelled", arguments={"confirmation_id": "e" * 64})
        service.cancel_operation_run = lambda _run_id: ended  # type: ignore[attr-defined]
        page._send_cancel()
        _idle(qtbot, page)
    assert not page.continue_button.isVisible()
    assert page.plan_button.text() == "Plan the other 2 files" and page.plan_button.isEnabled()
    page.plan_button.click()
    _idle(qtbot, page)
    assert service.asked(PLAN)[-1]["request"] == {
        **_ASKED,
        "scope": {"paths": [str(song) for song in songs[1:]]},
        "pilot_first": False,
    }
    # The cards are asked again as soon as they say something else.
    _choose(page.location, "replace")
    _choose(page.target, "alac")
    page.plan_button.click()
    _idle(qtbot, page)
    scope = service.asked(PLAN)[-1]["request"]["scope"]
    assert scope["paths"] == [str(tmp_path / "Another.wav")]
    page.shutdown()


def test_a_conversion_that_broke_off_without_a_file_is_not_offered(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = _songs(tmp_path, 2)
    plan = {"items": [_item(song) for song in songs], "target": "flac", "request": _ASKED}
    monkeypatch.setattr(module, "confirmed_files", lambda *_arguments: plan)
    everything = _known((songs[0], "COMMITTED"), (songs[1], "COMMITTED"))
    put_back = _known((songs[0], "UNDONE"))
    for known in (_known(), everything, put_back):
        service = _Service([])
        service.earlier = service.runs = [_run("failed", arguments={"confirmation_id": "e" * 64})]
        service.known = known
        page = _page(qtbot, service, tmp_path / "Another.wav")
        assert _said(page) == ""
        page.shutdown()


def test_a_new_window_finishes_a_real_conversion_that_was_given_up(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recovery folder changed for good: Continue says so, and the rest gets a new plan."""

    tapes = _tapes(tmp_path)
    _interrupted(tapes, "the original is away")
    with closing(AutomationService.open(tapes.paths)) as service:
        recover_media_transactions(service.session_factory)
        elsewhere = tapes.root / "another recovery folder"
        elsewhere.mkdir()
        service.update_settings({"backup_directory": str(elsewhere)})
        page = _page(qtbot, service, *tapes.songs, settings=service._settings())

        def settled() -> bool:
            return not (page._work.busy or page._timer.isActive() or page._runs_now())

        page.outcome.buttons[0].click()
        qtbot.waitUntil(settled, timeout=60_000)
        page.continue_button.click()
        qtbot.waitUntil(settled, timeout=60_000)
        assert "recovery folder changed. Change it back, or choose Cancel" in _said(page)
        assert page.continue_button.isEnabled()

        page._send_cancel()
        qtbot.waitUntil(settled, timeout=60_000)
        assert page.plan_button.text() == "Plan the other 2 files"
        page.plan_button.click()
        qtbot.waitUntil(settled, timeout=60_000)
        page.write_button.click()
        qtbot.waitUntil(settled, timeout=60_000)
        assert _cells(page, 3) == ["Converted", "Converted"]
        assert tapes.files() == ["1 Tape.flac", "2 Tape.flac", "3 Tape.flac"]
        page.shutdown()


@pytest.mark.parametrize("status", ["interrupted", "paused", "running", "completed"])
def test_the_page_offers_the_conversion_that_an_earlier_window_left(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    songs = _songs(tmp_path, 2)
    service = _Service([])
    service.earlier = [_run(status)]
    service.runs = [_run(status, arguments={"confirmation_id": "e" * 64})]
    service.known = _known((songs[0], "COMMITTED"))
    asked: list[str] = []

    def plan(_service: Any, confirmation: str) -> dict[str, Any]:
        asked.append(confirmation)
        return {"items": [_item(song) for song in songs], "target": "flac"}

    monkeypatch.setattr(module, "confirmed_files", plan)
    page = _page(qtbot, service, tmp_path / "Another.wav")
    if status == "completed":
        assert _said(page) == ""
        page.shutdown()
        return
    running = status == "running"
    said = "A conversion is running now." if running else "An earlier conversion did not finish."
    assert _said(page) == said
    # It takes nothing over: the recipe and Plan are for the songs that were chosen now.
    assert page.recipe.isEnabled() and page.plan_button.isEnabled()

    page.outcome.buttons[0].click()
    _idle(qtbot, page)
    assert asked == ["e" * 64]
    waiting = "Waits for its turn"
    assert _cells(page, 3) == [waiting if running else "Converted", waiting]
    assert page.pause_button.isVisible() is running
    assert page.continue_button.isVisible() is not running
    if status == "interrupted":
        assert "Converted 1 file to FLAC." in _said(page)
    page.shutdown()


# What the page says about the sound ---------------------------------------------------------------


_SOUND = {"verification": "duration_and_fingerprint"}


@pytest.mark.parametrize("replaces", [False, True])
@pytest.mark.parametrize(
    ("loss", "audio", "text"),
    [
        ("", {"verification": "identical_pcm"}, "Same samples"),
        ("", {**_SOUND, "warning": "Same audio, bigger file."}, "Same audio, bigger file"),
        ("lossy", _SOUND, "Quality is lost for good"),
        ("lossy_again", {**_SOUND, "warning": "Again"}, "More quality is lost for good"),
        (
            "reduced",
            {
                "verification": "identical_transformed_pcm",
                "pcm_sample_bits": 16,
                "sample_rate_hz": 44_100,
            },
            "Reduced to 16 bit, 44.1 kHz for good",
        ),
    ],
)
def test_the_row_says_what_is_lost_for_good(
    loss: str, audio: dict[str, Any], text: str, replaces: bool
) -> None:
    row: FileRow = plan_row(
        _item("One.wav", audio=audio, quality_loss=loss, retire_source=replaces)
    )
    if not replaces and loss in {"lossy", "lossy_again"}:
        text = "Lossy copy"
    leaves = ". The original leaves this folder." if loss and replaces else ""
    assert result_text(row) == f"{text}{leaves}"
    checked = dict(why(row).facts)["Checked after"]
    assert ("not every sample" in checked) is (audio["verification"] == _SOUND["verification"])


def test_the_plan_and_the_result_say_how_much_quieter_a_loud_song_gets() -> None:
    audio = {"verification": "identical_transformed_pcm", "headroom_db": -1.3}
    row: FileRow = plan_row(_item("One.mp3", audio=audio))
    assert result_text(row).endswith("1.3 dB quieter, so it doesn't clip.")
    assert result_text(replace(row, state="done")) == "Converted, 1.3 dB quieter"
    calm: FileRow = plan_row(_item("Two.mp3", audio={**audio, "headroom_db": 0.0}))
    assert "quieter" not in result_text(calm)
    assert quieter_lines([calm]) == []
    assert quieter_lines([row, calm]) == [
        "1 loud song is made quieter, so that its new file doesn't clip: One.mp3 (1.3 dB)."
    ]
    (many,) = quieter_lines([row] * 5)
    assert many.startswith("5 loud songs are made quieter")
    assert many.endswith("One.mp3 (1.3 dB) and 2 more.")


def test_the_question_says_first_that_quality_is_lost_for_good(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path, 3)
    lossy = {"audio": _SOUND, "quality_loss": "lossy"}
    service = _Service([_item(songs[0], **lossy), _item(songs[1], **lossy), _item(songs[2])])
    asked: list[Any] = []
    page = _page(
        qtbot, service, *songs, confirm=lambda _page, spec: bool(asked.append(spec)) or False
    )
    _plan(qtbot, page)
    page.write_button.click()
    assert not asked[-1].problems
    assert "The copies are smaller and lossy. Your originals stay as they are." in asked[-1].summary

    for item in service.items:
        item["retire_source"] = True
        item["named_in"] = [f"{name}.cue" for name in "ABCDE"]
    _choose(page.location, "replace")
    _plan(qtbot, page)
    page.write_button.click()
    assert asked[-1].problems[0] == "2 lossless files become lossy. Quality is lost for good."
    assert asked[-1].problems[1:] == (
        "2 better originals leave their folders. Their copies in the recovery folder keep the "
        "full quality.",
        "These cue and checksum files will still name the old files: A.cue, B.cue, C.cue and 2 "
        "more. BeatNeat doesn't change them.",
    )
    assert not service.asked(EXECUTE)
    page.shutdown()


# The keyboard alone -------------------------------------------------------------------------------


def test_the_keyboard_alone_plans_converts_goes_on_and_undoes(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path, 2)
    service = _Service([_item(song) for song in songs])
    service.runs = [_run("interrupted")]
    service.known = _known((songs[0], "COMMITTED"))
    page = _page(qtbot, service, *songs)
    page.activateWindow()

    def press(button: QWidget) -> None:
        for _ in range(120):
            if QApplication.focusWidget() is button:
                break
            QTest.keyClick(QApplication.focusWidget() or page, Qt.Key.Key_Tab)
        assert QApplication.focusWidget() is button, button.objectName()
        QTest.keyClick(button, Qt.Key.Key_Space)
        _idle(qtbot, page)
        focus = QApplication.focusWidget()
        assert focus is not None and focus.isVisible() and page.isAncestorOf(focus)

    press(page.plan_button)
    assert len(service.asked(PLAN)) == 1
    press(page.write_button)
    assert page.continue_button.isVisible() and "interrupted" in _said(page)
    service.known = _known((songs[0], "COMMITTED"), (songs[1], "COMMITTED"))
    service.resume_operation_run = lambda _run_id: _run("completed")  # type: ignore[attr-defined]
    press(page.continue_button)
    assert _cells(page, 3) == ["Converted", "Converted"]
    press(page.undo_button)
    assert _cells(page, 3) == ["Undone", "Undone"]
    page.shutdown()
