"""0.9.10: the states of the redesigned page Files that changed by themselves."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox
from sqlalchemy import text
from tests.unit.automation.test_changed_files import replace, song
from tests.unit.automation.test_v0910_comparison_undo import rows, scan

from beatneat.automation.service import AutomationService
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.platform_paths import AppPaths
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.changed_files_page import ChangedFilesPage, _check_end
from beatneat.ui.changed_files_results import headline
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE

_WAIT = 15_000


@pytest.fixture
def opened(qtbot: Any, tmp_path: Path) -> Iterator[tuple[ChangedFilesPage, list[Path]]]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        service.paths.data_dir.joinpath("Music").mkdir()
        songs = [song(service, f"song{number}.mp3") for number in range(4)]
        page = ChangedFilesPage(lambda: service)
        page.service = service  # type: ignore[attr-defined]
        qtbot.addWidget(page)
        page.resize(1100, 760)
        page.show()
        qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
        try:
            yield page, songs
        finally:
            page.shutdown()


def page_with_findings(qtbot: Any) -> tuple[ChangedFilesPage, tuple[Callable[[], None], ...]]:
    """The page after a check that found one changed file, and what ends it. For the keyboard
    test of every page (``test_v099_keyboard.py``)."""

    folder = TemporaryDirectory(ignore_cleanup_errors=True)
    service = AutomationService.open(AppPaths.from_base(Path(folder.name)))
    service.paths.data_dir.joinpath("Music").mkdir()
    songs = [song(service, f"song{number}.mp3") for number in range(3)]
    service.invoke("library.changed_files.run", {"remember": True})
    replace(songs[0], b"other")
    service.invoke("library.changed_files.run", {})
    page = ChangedFilesPage(lambda: service)
    qtbot.addWidget(page)
    page.show()
    qtbot.waitUntil(lambda: page.check_button.isEnabled() and bool(page.table.rows), timeout=_WAIT)
    page.table.selectRow(0)
    return page, (page.shutdown, service.close, folder.cleanup)


def _said(page: ChangedFilesPage) -> str:
    return page.outcome.message_label.text()


def _check(qtbot: Any, page: ChangedFilesPage) -> None:
    before = page._preview.get("checked_at")
    page.check_button.click()
    qtbot.waitUntil(
        lambda: page.check_button.isEnabled() and page._preview.get("checked_at") != before,
        timeout=_WAIT,
    )


def _chip(qtbot: Any, page: ChangedFilesPage, name: str) -> None:
    page.chips.buttons[name].click()
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)


def test_the_first_check_records_and_the_next_one_answers(qtbot: Any, opened: Any) -> None:
    page, songs = opened
    # The check only reads the music, but it saves records: the chip never says "Reads only".
    (chip,) = page.header.touches.chips
    assert chip.text() == "Changes BeatNeat's records only"
    assert page.steps.current == PAGE_SCOPE and page.tiles.isVisible()
    assert page.check_button.text() == "Check 4 files"
    assert not page.table.isVisible() and not page.filters.isVisible()
    _check(qtbot, page)
    assert page.steps.current == PAGE_REVIEW and page.chips.value() == "remembered"
    # A record is no answer yet: nothing was compared.
    assert "No file changed" not in page.summary.headline_label.text()
    _check(qtbot, page)
    assert page.summary.headline_label.text() == "No file changed by itself. All 4 were compared."
    assert page.chips.value() == "needs_look" and not page.table.isVisible()
    assert page.list_note.isVisible()
    replace(songs[0], b"other")
    _check(qtbot, page)
    assert page.summary.headline_label.text().startswith("1 file")
    assert page.model.rowCount() == 1 and page.table.rows[0]["path"] == str(songs[0])


def test_every_step_that_saves_asks_in_a_window_that_only_reads(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    page, songs = opened
    monkeypatch.setattr(page, "_ask", lambda *_args, **_options: True)
    _check(qtbot, page)
    songs[0].write_bytes(b"musicTAG" + bytes(125))
    _check(qtbot, page)
    _chip(qtbot, page, "saved_since")
    asked: list[str] = []

    def blocked(action: str, _retry: Any) -> str:
        reason = ReadOnlyReason("Another window writes to the Library.", action)
        reason.ask = lambda: asked.append(action)
        return reason

    page.write_blocker = blocked
    page.refresh_write_access()
    before = rows(page.service)
    for button in (page.check_button, page.accept, page.use_present):
        assert button.isVisible() and button.isEnabled(), button.text()
        button.click()
        assert "Another window writes" in _said(page) and page.outcome.tone == "danger"
    assert len(asked) == 3 and not page.job.active and rows(page.service) == before
    # What only reads goes on.
    _chip(qtbot, page, "unchanged")
    assert page.model.rowCount() == 3 and page.export.isEnabled()

    page.write_blocker = lambda _action, _retry: None
    _chip(qtbot, page, "saved_since")
    page.use_present.click()
    qtbot.waitUntil(lambda: page.undo_latest.isVisible(), timeout=_WAIT)
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    page.write_blocker = blocked
    before = rows(page.service)
    page.undo_latest.click()
    assert len(asked) == 4 and not page._planner.busy and rows(page.service) == before


def test_a_file_that_changed_since_the_page_showed_it_keeps_its_record(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    page, songs = opened
    monkeypatch.setattr(page, "_ask", lambda *_args, **_options: True)
    _check(qtbot, page)
    for path in songs[:2]:
        path.write_bytes(b"musicTAG" + bytes(125))
    _check(qtbot, page)
    _chip(qtbot, page, "saved_since")
    songs[1].write_bytes(b"saved again, and longer than before")
    page.use_present.click()
    qtbot.waitUntil(lambda: bool(_said(page)), timeout=_WAIT)
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    assert _said(page).startswith("BeatNeat uses 1 present file from now on.")
    assert "keeps its earlier record" in _said(page)
    assert page.outcome.tone == "neutral"
    # The page stays where the person works.
    assert page.chips.value() == "saved_since"


def test_a_cancelled_check_is_no_answer(qtbot: Any, opened: Any, monkeypatch: Any) -> None:
    page, _songs = opened
    _check(qtbot, page)
    _check(qtbot, page)
    values = page._preview
    assert headline(values, completed=True) == "No file changed by itself. All 4 were compared."
    assert "No file changed by itself" not in headline(values, completed=False)
    words, tone = _check_end(
        {
            "status": "cancelled",
            "arguments": {"remember": True},
            "progress": {"done": 2, "total": 4},
        }
    )
    assert words == "Cancelled after 2 of 4 files. The results so far are kept."
    assert tone == "neutral"
    # A decision that was cancelled says what it did, then where it stopped.
    words, tone = _check_end(
        {
            "status": "cancelled",
            "arguments": {"accept": "token"},
            "progress": {"done": 2, "total": 4},
            "result": {"processed": 2, "counts": {"accepted": 2}},
        }
    )
    assert words.startswith("BeatNeat uses 2 present files from now on.") and tone == "neutral"


def test_a_decision_never_turns_an_unfinished_check_into_an_answer(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    page, songs = opened
    monkeypatch.setattr(page, "_ask", lambda *_args, **_options: True)
    _check(qtbot, page)
    songs[0].write_bytes(b"musicTAG" + bytes(125))
    _check(qtbot, page)
    # As after a check that was cancelled: its run is the latest one, and it did not complete.
    _cancel_the_latest_run(page)
    page._follow = True
    page.refresh()
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    assert "No file changed" not in page.summary.headline_label.text()
    _chip(qtbot, page, "saved_since")
    page.use_present.click()
    qtbot.waitUntil(page.undo_latest.isVisible, timeout=_WAIT)
    for follow in (False, True):  # at once, and when the page opens again
        page._follow = follow
        page.refresh()
        qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
        assert "No file changed" not in page.summary.headline_label.text()


def test_a_running_and_a_paused_check_show_where_they_are(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    page, _songs = opened
    _check(qtbot, page)
    monkeypatch.setattr(
        type(page.job), "active", property(lambda job: job.run.get("status") == "running")
    )
    page.job.run = {
        "run_id": "0" * 32,
        "status": "running",
        "arguments": {"remember": True},
        "controls": {"pause": True, "cancel": True},
        "progress": {
            "done": 1,
            "total": 4,
            "position": {
                "bytes_read": 10**9,
                "bytes_total": 4 * 10**9,
                "bytes_per_second": 30 * 10**6,
                "eta_seconds": 100,
            },
        },
    }
    page._update()
    line = page.run_line
    # Home and the activity strip find the page by the bar that holds a job's controls.
    assert page.job.job.bar is line and page.undo_job.job.bar is line
    assert page.steps.current == PAGE_CHECK and line.isVisible() and not page.summary.isVisible()
    assert line.progress_bar.maximum() == 4 and line.progress_bar.value() == 1
    assert "30.0 MB/s" in line.progress_label.text()
    assert line.pause_button.isEnabled() and not line.continue_button.isVisible()
    # The saved results stay on view; nothing can be decided meanwhile.
    assert page.table.isVisible() and page.list_note.isVisible()
    assert not page.export.isEnabled() and not page.folder.isEnabled()

    page.job.run = {
        **page.job.run,
        "status": "paused",
        "stop_reason": "share_unavailable",
        "controls": {"resume": True, "cancel": True},
    }
    page._update()
    assert page.steps.stopped and line.continue_button.isEnabled()
    assert "1 of 4" in line.title_label.text()
    assert line.progress_label.text()
    page.job.run = {}


def test_an_undo_that_was_cancelled_says_how_many_files_are_left(qtbot: Any, opened: Any) -> None:
    page, _songs = opened
    page.undo_job.run = {"status": "cancelled"}
    page._undone(
        {"status": "cancelled", "result": {"undone_count": 1, "remaining_count": 2, "refused": {}}}
    )
    first, second = _said(page).splitlines()[:2]
    assert first == "The earlier record of 1 file is back."
    assert "2 files" in second and page.outcome.tone == "neutral"
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)


def test_files_the_question_left_out_are_named_after_the_undo_too(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    page, songs = opened
    asked: list[str] = []
    monkeypatch.setattr(page, "_ask", lambda _q, message, *_a, **_o: asked.append(message) or True)
    _check(qtbot, page)
    later = 10**9
    for path in songs[:2]:
        path.write_bytes(b"musicTAG" + bytes(125))
        os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + later))
    scan(page.service, songs[0])  # the Library has not seen the save of the other one
    _check(qtbot, page)
    _chip(qtbot, page, "saved_since")
    page.use_present.click()
    qtbot.waitUntil(page.undo_latest.isVisible, timeout=_WAIT)
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    page.undo_latest.click()
    qtbot.waitUntil(lambda: "is back" in _said(page), timeout=_WAIT)
    reason = "The Library still has the file from before it was saved. Scan it, then undo again."
    left = [f"1 file keeps its record: {reason}", f"{songs[1].name}: {reason}"]
    assert all(line in asked[-1] for line in left)
    assert _said(page).splitlines() == ["The earlier record of 1 file is back.", *left]
    assert page.outcome.tone == "neutral"
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)


def test_results_that_cannot_be_read_say_so_and_can_be_read_again(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    page, _songs = opened
    _check(qtbot, page)
    invoke = page.service.invoke

    def broken(*_args: Any, **_options: Any) -> Any:
        raise RuntimeError("The database is locked.")

    monkeypatch.setattr(page.service, "invoke", broken)
    page.refresh()
    qtbot.waitUntil(lambda: page.outcome.tone == "danger", timeout=_WAIT)
    assert "The database is locked." in _said(page)
    # No old number and no answer stays on view beside the failure.
    assert not page.summary.isVisible() and not page.table.isVisible()
    monkeypatch.setattr(page.service, "invoke", invoke)
    page.outcome.buttons[0].click()
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    assert page.table.isVisible() and not _said(page)


def test_the_page_leads_to_the_backup_copies_and_asks_before_a_decision(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    page, songs = opened
    _check(qtbot, page)
    replace(songs[2], b"other")
    _check(qtbot, page)
    assert page.why.decide.isVisible()
    with qtbot.waitSignal(page.backups_requested):
        page.why.decide.button.click()
    boxes: list[QMessageBox] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: boxes.append(box) or 0)
    before = rows(page.service)
    page.accept.click()
    # The safe answer is the default; closing the question changes nothing.
    assert "The earlier record is given up." in boxes[0].informativeText()
    assert boxes[0].defaultButton().text() == "Cancel"
    assert not page.job.active and rows(page.service) == before


# The answer holds for what was checked ------------------------------------------------------------


@pytest.fixture
def two_folders(qtbot: Any, tmp_path: Path) -> Iterator[tuple[ChangedFilesPage, Path, Path]]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        for name in ("Music", "Other"):
            (service.paths.data_dir / name).mkdir()
            service.add_root(service.paths.data_dir / name)
        first, second = song(service, "one.mp3"), song(service, "two.mp3", folder="Other")
        page = ChangedFilesPage(lambda: service)
        page.service = service  # type: ignore[attr-defined]
        qtbot.addWidget(page)
        page.resize(1100, 760)
        page.show()
        qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
        try:
            yield page, first, second
        finally:
            page.shutdown()


def _choose(qtbot: Any, page: ChangedFilesPage, folder: Path | None) -> str:
    """The heading for one saved folder, or for the entire Library."""

    page.folder.setCurrentIndex(page.folder.findData(None if folder is None else str(folder)))
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    qtbot.waitUntil(
        lambda: page._preview.get("folder") == (None if folder is None else str(folder)),
        timeout=_WAIT,
    )
    return str(page.summary.headline_label.text())


def _nothing_to_check(qtbot: Any, page: ChangedFilesPage, folder: Path) -> str:
    page.folder.setCurrentIndex(page.folder.findData(str(folder)))
    qtbot.waitUntil(lambda: page._preview.get("folder") == str(folder), timeout=_WAIT)
    assert not page.check_button.isEnabled() and not page.add_folder.isVisible()
    return str(page.summary.headline_label.text())


def _cancel_the_latest_run(page: ChangedFilesPage) -> None:
    with page.service.session_factory.begin() as session:
        for (name,) in session.execute(
            text(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='operation_runs'"
            )
        ).all():
            session.execute(text(f'DROP TRIGGER "{name}"'))
        session.execute(
            text(
                "UPDATE operation_runs SET status='cancelled' WHERE run_id="
                "(SELECT run_id FROM operation_runs ORDER BY submitted_at DESC, rowid DESC LIMIT 1)"
            )
        )


def test_a_check_of_one_folder_is_no_answer_for_the_library(qtbot: Any, two_folders: Any) -> None:
    page, first, second = two_folders
    _check(qtbot, page)
    _check(qtbot, page)
    assert _choose(qtbot, page, None).startswith("No file changed by itself.")
    # The whole Library is checked again, and the person cancels.
    _check(qtbot, page)
    _cancel_the_latest_run(page)
    _choose(qtbot, page, first.parent)
    _check(qtbot, page)

    assert _choose(qtbot, page, first.parent).startswith("No file changed by itself.")
    assert page.summary.note_label.text().startswith(f"Only {first.parent} · Checked ")
    assert not page.steps.partial
    assert _choose(qtbot, page, second.parent).startswith("The latest check did not end")
    assert page.steps.facts[PAGE_REVIEW].text() == "Not finished"
    assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
    assert "No file changed" not in _choose(qtbot, page, None)
    # Each folder checked to its end is an answer for the Library too.
    _choose(qtbot, page, second.parent)
    _check(qtbot, page)
    assert _choose(qtbot, page, None).startswith("No file changed by itself.")
    assert not page.summary.note_label.text().startswith("Only")


def test_files_out_of_reach_stand_against_the_all_clear(qtbot: Any, two_folders: Any) -> None:
    """No check reads what the last scan did not find. The page names it before and after one."""

    page, first, second = two_folders

    def lose(path: Path, reason: str) -> None:
        with page.service.session_factory.begin() as session:
            session.execute(
                text(
                    "UPDATE inventory_records SET status='unavailable', error_message=:why "
                    "WHERE path=:path"
                ),
                {"why": reason, "path": str(path)},
            )

    def note() -> str:
        return str(page.summary.note_label.text()).split("\n")[-1]

    deleted = song(page.service, "deleted.mp3")
    lose(second, UNREACHABLE_AT_SCAN_REASON)
    lose(deleted, MISSING_FROM_SCAN_REASON)
    # Only a folder whose drive is away: nothing to check, but no empty Library either.
    assert _nothing_to_check(qtbot, page, second.parent) == "0 files"
    assert note() == "1 file could not be reached at the last scan."
    assert _choose(qtbot, page, None) == "1 file"
    assert note() == "1 file could not be reached at the last scan. 1 file is no longer there."
    _check(qtbot, page)
    _check(qtbot, page)
    assert page.summary.headline_label.text() == "1 could not be reached · 1 unchanged"
    assert note() == "1 file is no longer there."
    assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
    assert page.steps.facts[PAGE_REVIEW].text() == "1 could not be reached"
    # The other folder has its answer.
    assert _choose(qtbot, page, first.parent).startswith("No file changed by itself.")
    assert note() == "1 file is no longer there." and not page.steps.partial


def test_files_checked_on_different_days_say_both(qtbot: Any, two_folders: Any) -> None:
    page, first, second = two_folders
    _check(qtbot, page)
    _check(qtbot, page)
    with page.service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE file_comparisons SET checked_at_ns=checked_at_ns-864000000000000 "
                "WHERE inventory_record_id=(SELECT MIN(inventory_record_id) FROM file_comparisons)"
            )
        )
    _choose(qtbot, page, first.parent)
    _choose(qtbot, page, None)
    assert page.summary.note_label.text().startswith("Checked between ")
    _choose(qtbot, page, second.parent)
    assert " · Checked " in page.summary.note_label.text()
    assert "between" not in page.summary.note_label.text()


# Missing files and a sound nobody compared --------------------------------------------------------


def test_missing_files_stand_in_the_heading(qtbot: Any, opened: Any) -> None:
    page, songs = opened
    _check(qtbot, page)
    _check(qtbot, page)
    for path in songs[:3]:
        path.unlink()
    _check(qtbot, page)
    assert page.summary.headline_label.text() == "3 files are missing · 1 unchanged"
    assert page.chips.value() == "needs_look" and page.model.rowCount() == 3
    assert page.steps.facts[PAGE_REVIEW].text() == "3 files need a look"
    assert page.why.decide.button.text() == "Open Compare with backup copies"
    assert "can come back" in page.why.decide.text.text() and page.why.trust.isHidden()


def test_a_song_that_was_saved_and_is_gone_now_is_missing(qtbot: Any, opened: Any) -> None:
    page, songs = opened
    _check(qtbot, page)
    songs[0].write_bytes(b"musicTAG" + bytes(125))
    _check(qtbot, page)
    songs[0].unlink()
    _check(qtbot, page)
    assert page.summary.headline_label.text().startswith("1 file is missing")


@pytest.fixture
def unheard(qtbot: Any, opened: Any) -> tuple[ChangedFilesPage, Path]:
    """One song was cut short by a save, and its record never had a sound to compare with."""

    page, songs = opened
    _check(qtbot, page)
    with page.service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE file_comparisons SET audio_sha256=NULL, audio_version=NULL, "
                "audio_at_ns=NULL"
            )
        )
    songs[0].write_bytes(b"mu")
    songs[1].write_bytes(b"musicTAG" + bytes(125))
    _check(qtbot, page)
    return page, songs[0]


def test_a_sound_that_was_not_compared_is_said_and_never_part_of_the_bulk(
    qtbot: Any, unheard: Any, monkeypatch: Any
) -> None:
    page, song_path = unheard
    asked: list[tuple[str, str]] = []

    def ask(question: str, message: str, *_rest: Any, **_options: Any) -> bool:
        asked.append((question, message))
        return True

    monkeypatch.setattr(page, "_ask", ask)
    assert page.summary.headline_label.text() == (
        "The sound of 2 saved files was not compared · 2 unchanged"
    )
    assert page.steps.facts[PAGE_REVIEW].text() == "2 not checked"
    assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
    assert page.chips.value() == "sound_not_compared" and page.model.rowCount() == 2
    assert page.model.item(0, 0).text() == "Saved, sound not compared"
    # Nothing is offered for all of them, here or among all files.
    assert not page.use_present.isVisible() and page._preview["use_present"] is None
    _chip(qtbot, page, "everything")
    assert not page.use_present.isVisible()
    page.table.selectAll()
    assert page.why.trust.isHidden()

    _chip(qtbot, page, "sound_not_compared")
    page.table.selectRow(0)
    assert "did not compare its sound" in page.why.trust.text.text()
    page.accept.click()
    qtbot.waitUntil(lambda: bool(_said(page)), timeout=_WAIT)
    ((question, message),) = asked
    assert question == "Use this file although its sound was not compared?"
    assert "cut short" in message and str(song_path) in message and "5 B, now 2 B" in message
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    assert page.summary.headline_label.text().startswith(
        "The sound of 1 saved file was not compared"
    )


def test_the_service_refuses_a_bulk_approval_of_unheard_files(unheard: Any) -> None:
    page, _song_path = unheard
    with pytest.raises(ValueError, match="one at a time"):
        page.service.invoke("library.changed_files.preview", {"use_filter": "saved"})
    for name in ("saved_since", "everything"):
        plan = page.service.invoke("library.changed_files.preview", {"use_filter": name})
        assert plan["use_count"] == 0 and plan["use_present"] is None


def test_a_stopped_selection_cannot_claim_an_earlier_result(qtbot, two_folders):
    page, first, second = two_folders
    _check(qtbot, page)
    _check(qtbot, page)
    page.open_selection((first,))
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    _check(qtbot, page)
    _cancel_the_latest_run(page)
    page.open_selection((first, second))
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    assert not page._completed
    assert "No file changed" not in page.summary.headline_label.text()
    page.open_selection((second,))
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    assert page._completed
    page.open_selection((first,))
    qtbot.waitUntil(page.check_button.isEnabled, timeout=_WAIT)
    _check(qtbot, page)
    assert page._completed
