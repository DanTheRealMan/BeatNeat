"""0.9.9: Full decode check on the redesigned frame: the cards for which files, a chip for each
verdict, the selected file in full, one button at a time, and Replace from backup with its Undo
on the page. The service is made up; ``test_v0864_decode_glitches_desktop.py`` checks real files
and ``test_desktop_server_live.py`` replaces and restores one through the server."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from beatneat.automation.desktop_server import DesktopServerDisconnected
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.decode_verify_dialog import DecodeVerifyPage, _undo_spec, coverage_text
from beatneat.ui.job_choices import answer_with
from beatneat.ui.tool_server_service import ToolWriteRoute, server_control
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_SUMMARY = {
    "in_scope": 1_200,
    "verified_current": 1_100,
    "current_results": 1_150,
    "damaged": 3,
    "undecodable": 1,
    "changed_since_verified": 30,
    "never_verified": 50,
}


def _item(name: str, status: str = "damaged", code: str = "md5_mismatch") -> dict[str, Any]:
    return {
        "path": f"M:\\Music\\Marla Voss\\Glass Harbor\\{name}",
        "status": status,
        "findings": [{"code": code, "text": f"finding of {name}"}],
        "verified_at": "2026-10-01T10:00:00+00:00",
    }


ITEMS = (
    _item("01 Low Tide.flac"),
    _item("02 Paper Moons.mp3", "attention", "glitches"),
    _item("03 Salt Road.mp3"),
    _item("04 Lantern.wv", "undecodable", "no_audio"),
    _item("05 Pale Fire.mp3", "attention", "dropouts"),
)


class _Service:
    """The findings, a check that waits to be let on, and the backup replacement."""

    def __init__(self, items: tuple[dict[str, Any], ...] = ITEMS, total: int = 0) -> None:
        self.items = items
        self.total = total or len(items)
        self.asked: list[list[str]] = []
        self.audits: list[dict[str, Any]] = []
        self.release = threading.Event()
        self.replaced: list[list[Path]] = []
        self.undone: list[list[str]] = []
        self.kept_back: set[str] = set()
        self.undone_elsewhere: set[str] = set()  # in Activity, say
        self.journal_asked: list[str] = []
        # A step waits here for the test, and what it may ask while it runs.
        self.gate: threading.Event | None = None
        self.began = threading.Event()
        self.stops: list[Callable[[], bool]] = []
        self.fails: Exception | None = None

    def _step(self, options: dict[str, Any], count: int) -> bool:
        """Report the first of ``count`` files, wait for the test; True: it was asked to stop."""

        options["progress"](0, count, "01 Low Tide.flac")
        self.stops.append(options["is_cancelled"])
        self.began.set()
        if self.gate is not None:
            assert self.gate.wait(10)
        if self.fails is not None:
            raise self.fails
        return options["is_cancelled"]()

    def decode_findings(
        self, *, statuses: list[str], limit: int, paths=None, include_summary=True
    ) -> dict[str, Any]:
        self.asked.append(statuses)
        found = [item for item in self.items if item["status"] in statuses]
        if paths:
            found = [item for item in found if Path(item["path"]) in paths]
        whole = len(statuses) == 3 and not paths
        return {
            "summary": _SUMMARY if include_summary else None,
            "items": found[:limit],
            "total": self.total if whole else len(found),
        }

    def audit_decodes(self, **options: Any) -> dict[str, Any]:
        if options.get("count_only"):
            return {"selected": len(options["paths"])}
        self.audits.append(options)
        if named := options.get("paths"):
            from datetime import UTC, datetime

            self.items = tuple(
                {**item, "verified_at": datetime.now(UTC).isoformat()}
                if Path(item["path"]) in named
                else item
                for item in self.items
            )
        options["progress"](1, 3, "")
        self.release.wait(10)
        stopped = options["is_cancelled"]()
        return {
            "status": "stopped" if stopped else "completed",
            "selected": 3,
            "stored": 1 if stopped else 3,
            "by_status": {},
        }

    def preview_backup_replacement(self, paths: list[Path], **options: Any) -> dict[str, Any]:
        if self._step(options, len(paths)):
            return {"items": [], "confirmation_id": None, "cancelled": True}
        items = [
            {"path": str(path), "status": "ready", "plan": {"backup": f"N:\\Mirror\\{path.name}"}}
            for path in map(PureWindowsPath, paths)
        ]
        return {"items": items, "confirmation_id": "synthetic"}

    def execute_backup_replacement(self, paths: list[Path], **options: Any) -> dict[str, Any]:
        assert options["confirmation_id"] == "synthetic"
        stopped = self._step(options, len(paths))
        paths = paths[:1] if stopped else paths
        self.replaced.append(list(paths))
        results = [
            {"path": str(path), "repair_id": f"repair-{path.stem}", "state": "REPAIRED"}
            for path in map(PureWindowsPath, paths)
        ]
        return {"results": results, "repaired_count": len(results), "failed_count": 0}

    def lossless_repairs_journal(self, *, run_id: str, limit: int) -> dict[str, Any]:
        assert limit == 256
        self.journal_asked.append(run_id)
        return {"entries": [{"id": one, "state": "UNDONE"} for one in self.undone_elsewhere]}

    def undo_lossless_repairs(self, *, repair_ids: list[str], **options: Any) -> dict[str, Any]:
        stopped = self._step(options, len(repair_ids))
        repair_ids = repair_ids[:1] if stopped else repair_ids
        self.undone.append(repair_ids)
        return {
            "results": [
                {
                    "repair_id": name,
                    "state": "UNDO_FAILED",
                    "error": "The file changed since.",
                }
                if name in self.kept_back
                else {"repair_id": name, "state": "UNDONE"}
                for name in repair_ids
            ],
            **({"cancelled": True} if stopped else {}),
        }


class _Asked:
    """Answers each confirmation, and keeps what it said."""

    def __init__(self) -> None:
        self.specs: list[WriteConfirmationSpec] = []
        self.answers: list[bool] = []
        self.meanwhile: Callable[[], None] = lambda: None

    def __call__(self, _page: DecodeVerifyPage, spec: WriteConfirmationSpec) -> bool:
        self.specs.append(spec)
        self.meanwhile()
        return self.answers.pop(0)


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> _Asked:
    answers = _Asked()
    monkeypatch.setattr(DecodeVerifyPage, "_confirm", lambda page, spec: answers(page, spec))
    return answers


def _page(qtbot: Any, service: _Service) -> DecodeVerifyPage:
    owner = QWidget()
    qtbot.addWidget(owner)
    owner._create_ui_automation_service = lambda: service  # type: ignore[attr-defined]
    page = DecodeVerifyPage(owner)
    qtbot.addWidget(page)
    page.resize(1040, 720)
    page.show()
    qtbot.waitUntil(lambda: not page._reader.busy and bool(service.asked), timeout=8_000)
    page._owner_for_test = owner  # type: ignore[attr-defined]
    return page


def _idle(qtbot: Any, page: DecodeVerifyPage) -> None:
    qtbot.waitUntil(lambda: not page._runner.busy and not page._reader.busy, timeout=10_000)


def _names(page: DecodeVerifyPage) -> list[str]:
    return [page.table.item(row, 0).text() for row in range(page.table.rowCount())]


def _chips(page: DecodeVerifyPage) -> list[str]:
    return [" ".join(button.text().split()) for button in page.chips.buttons.values()]


def _choose(page: DecodeVerifyPage, *rows: int) -> None:
    page.table.clearSelection()
    page.table.setSelectionMode(page.table.SelectionMode.MultiSelection)
    for row in rows:
        page.table.selectRow(row)
    page.table.setSelectionMode(page.table.SelectionMode.ExtendedSelection)


def test_each_card_says_what_it_takes_and_only_the_whole_library_has_a_number(qtbot: Any) -> None:
    page = _page(qtbot, _Service())
    assert page.coverage.text() == (
        "Verified 1,100 of 1,200 files · 30 changed since verified · 50 never checked"
    )
    assert page.mode.value() == "missing" and page.steps.current == PAGE_SCOPE
    assert page.summary.headline_label.text() == "Not verified yet"
    # What the other cards take is known only when the check selects its files.
    assert page.start_button.text() == "Check"
    assert not page.since.isVisible() and not page.workers.isVisible()
    page.mode.set_value("not_verified_since")
    assert page.since.isVisible() and not page.workers.isVisible()
    page.mode.set_value("all")
    assert page.start_button.text() == "Check 1,200 files"
    assert not page._mode_options.isVisible()
    page.mode.set_value("stream_only")
    assert page.workers.isVisible() and not page.since.isVisible()
    assert page.summary.note_label.text() == (
        "Files are only read, 2 at a time. Pause keeps every result."
    )
    assert "decodes nothing" not in page.start_button.toolTip()
    page.shutdown()


def test_the_line_about_the_library_names_what_is_left() -> None:
    assert coverage_text(None) == "Reading how far the Library is verified…"
    text = coverage_text(
        {
            "in_scope": 10,
            "verified_current": 4,
            "not_fully_checked": 2,
            "glitch_check": {"mp3": 6, "checked": 5},
            "newest_verified_at": "not a time",
        }
    )
    assert text == (
        "Verified 4 of 10 files · 2 decoded, not fully checked for glitches · checked for "
        "glitches: 5 of 6 MP3 files · last check not a time"
    )


def test_the_chips_count_each_verdict_and_keep_the_selection(qtbot: Any) -> None:
    page = _page(qtbot, _Service())
    assert _chips(page) == [
        "All findings 5",
        "Damaged 2",
        "Can't be decoded 1",
        "Plays with glitches 1",
        "Worth a look 1",
    ]
    # Names, not paths; the header says Checked. The saved widths keep their key.
    assert _names(page)[0] == "01 Low Tide.flac"
    assert page.table.horizontalHeaderItem(3).text() == "Checked"
    _choose(page, 0, 2)
    page.chips.buttons["damaged"].click()
    assert _names(page) == ["01 Low Tide.flac", "03 Salt Road.mp3"]
    assert [item["path"][-5:] for item in page.selected_items()] == [".flac", "d.mp3"]
    page.chips.buttons["glitch"].click()
    assert _names(page) == ["02 Paper Moons.mp3"] and page.selected_items() == []
    assert not page.replace_button.isEnabled()
    page.shutdown()


def test_a_long_list_shows_every_damaged_file_first(qtbot: Any) -> None:
    look = tuple(_item(f"{n:04} Song.mp3", "attention", "glitches") for n in range(1_000))
    hidden = (*look, _item("9998 Last.mp3"), _item("9999 Last.wv", "undecodable"))
    service = _Service(hidden, total=1_002)
    page = _page(qtbot, service)
    assert service.asked[0] == ["damaged", "undecodable", "attention"]
    assert service.asked[1] == ["damaged", "undecodable"]
    assert _names(page)[:3] == ["9998 Last.mp3", "9999 Last.wv", "0000 Song.mp3"]
    assert _chips(page)[0] == "All findings 1,002" and _chips(page)[3].endswith(" 1,000")
    assert not page.list_note.isVisible()  # all 1,002 are listed after the second read
    service.total = 5_000
    page.refresh()
    _idle(qtbot, page)
    # The counts of a part are not the whole: those not known are left out.
    assert _chips(page) == [
        "All findings 5,000",
        "Damaged 2",
        "Can't be decoded 1",
        "Plays with glitches",
        "Worth a look",
    ]
    assert page.list_note.text() == (
        "1,002 of 5,000 files with findings are listed, damaged files first."
    )
    page.shutdown()


def test_the_pane_shows_the_selected_file_and_what_can_be_done(qtbot: Any) -> None:
    page = _page(qtbot, _Service())
    page.table.selectRow(0)
    why = page.why.why
    assert why is not None and why.title == "01 Low Tide.flac"
    assert why.path == ITEMS[0]["path"] and why.text == "finding of 01 Low Tide.flac"
    assert why.facts[0] == ("Verdict", "Damaged")
    assert "decodes clean" in why.note
    page.table.selectRow(3)
    assert page.why.why is not None and "Only MP3 and FLAC" in page.why.why.note
    assert not page.replace_button.isEnabled()
    page.table.selectRow(1)
    assert page.why.why is not None and "No song is held or removed" in page.why.why.note
    assert page.bar.selection_label.text() == "No damaged file selected"
    page.shutdown()


def test_an_empty_list_says_why(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    page = _page(qtbot, _Service(()))
    assert not page.table.isVisible() and not page.chips.isVisible() and not page.why.isVisible()
    assert page.list_note.text() == "Nothing found in the files checked so far."
    assert not page.bar.isVisible()
    monkeypatch.setitem(_SUMMARY, "current_results", 0)
    monkeypatch.setitem(_SUMMARY, "verified_current", 0)
    page.refresh()
    _idle(qtbot, page)
    assert page.list_note.text() == "No file was checked yet."
    page.shutdown()


def test_running_check_labels_earlier_results_and_does_not_warn_for_short_clips(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key, value in dict(
        in_scope=147,
        duration_seconds=2205,
        current_results=0,
        verified_current=0,
        never_verified=147,
    ).items():
        monkeypatch.setitem(_SUMMARY, key, value)
    service = _Service(())
    page = _page(qtbot, service)
    note = page.mode.cards["all"].note
    assert "days" not in note.text()
    page._show_summary({**_SUMMARY, "in_scope": 200000, "duration_seconds": 42000000})
    assert "days" in note.text()
    page._show_summary(_SUMMARY)
    page.start_button.click()
    try:
        qtbot.waitUntil(lambda: bool(service.audits))
        page._on_progress("verify", 144, 147, "")
        assert "144" in page.run_line.progress_label.text()
        assert "before" in page.coverage.text().lower()
        assert not page.list_note.isVisible()
    finally:
        service.release.set()
        _idle(qtbot, page)
    assert "before" not in page.coverage.text().lower()
    page.shutdown()


def test_short_decodes_offer_proven_repairs_and_explain_partial_checks(qtbot: Any) -> None:
    items = tuple(_item(f"{i}.mp3", code="decoded_short") for i in range(3))
    partial = _item("partial.mp3", "attention", "stream_unchecked")
    partial["findings"][0]["text"] = "checked for glitches only in part: no MP3 frames"
    page = _page(qtbot, _Service((*items, partial)))

    class Repairs:
        def fitting_repairs(self, paths: list[Path]) -> dict[str, tuple[str, ...]]:
            return {
                str(path): kinds
                for path, kinds in zip(
                    paths,
                    [("duration_header",), ("final_frames", "duration_header"), ()],
                    strict=True,
                )
            }

    page._owner_for_test.integrity_recheck = Repairs
    page.refresh()
    _idle(qtbot, page)
    for index in (0, 1):
        page.table.selectRow(index)
        assert "Repair files" in page.why.why.note
        assert not page.replace_button.isEnabled()
        assert page._row_actions(page.selected_items()[0])
    page.table.selectRow(2)
    assert page.replace_button.isEnabled()
    page.table.selectRow(3)
    assert "glitches" in page.why.why.text and "frames" not in page.why.why.text
    page.shutdown()


def test_one_step_at_a_time_and_a_closed_result_stays_closed(qtbot: Any) -> None:
    service = _Service()
    page = _page(qtbot, service)
    page.start_button.click()
    qtbot.waitUntil(lambda: bool(service.audits), timeout=8_000)
    assert page.steps.current == PAGE_CHECK
    assert page.run_line.isVisible() and not page.summary.isVisible()
    assert page.run_line.title_label.text() == "Decoding files"
    assert page.pause_button.isVisible() and not page.continue_button.isVisible()
    page.table.selectRow(0)
    assert not page.replace_button.isEnabled()
    assert page.bar.why_label.text() == (
        "Available when the decode check or backup comparison finishes."
    )
    # Escape never leaves a check that runs; Back does, and the check goes on.
    left: list[bool] = []
    page.back_requested.connect(lambda: left.append(True))
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    qtbot.keyClick(page, Qt.Key.Key_Escape)
    assert not left
    page.pause_button.click()
    assert page.continue_button.isVisible() and not page.pause_button.isVisible()
    assert page.run_line.title_label.text() == "Paused"
    page.continue_button.click()
    service.release.set()
    _idle(qtbot, page)
    assert page.steps.current == PAGE_REVIEW
    assert page.outcome.message_label.text().startswith("Verified 3 files")
    assert page.outcome.tone == "ok" and not page.run_line.isVisible()
    page.outcome.close_button.click()
    page.table.selectRow(1)
    page.refresh()
    _idle(qtbot, page)
    assert not page.outcome.isVisible()
    # Another card is about other files: the page is at its first step again.
    page.mode.cards["all"].button.click()
    assert page.steps.current == PAGE_SCOPE and page.status_text == ""
    qtbot.keyClick(page, Qt.Key.Key_Escape)
    assert left == [True]
    page.shutdown()


def test_a_window_that_only_reads_asks_at_each_click_that_writes(qtbot: Any, asked: _Asked) -> None:
    service = _Service()
    page = _page(qtbot, service)
    questions: list[str] = []

    def blocker(action: str, _retry: Callable[[], None]) -> str:
        return ReadOnlyReason("This window only reads.", action, lambda: questions.append(action))

    page.write_blocker = blocker
    page.refresh_write_access()
    assert page.notice.isVisible() and not questions
    page._receipts = ()
    page.start_button.click()
    page.table.selectRow(0)
    page.replace_button.click()
    from beatneat.ui.decode_verify_dialog import _Receipt

    page._receipts = (_Receipt("repair-1", "M:\\Music\\a.mp3"),)
    page._update()
    page.undo_button.click()
    assert questions == [
        "check files for damage",
        "replace audio from a backup copy",
        "undo a replacement",
    ]
    assert page.outcome.message_label.text() == "This window only reads."
    assert not (service.audits or service.replaced or service.undone or asked.specs)
    page.shutdown()


def test_replace_asks_then_offers_its_undo_here(qtbot: Any, asked: _Asked) -> None:
    service = _Service()
    page = _page(qtbot, service)
    _choose(page, 0, 1, 2)  # a file with glitches has nothing to replace
    assert page.bar.selection_label.text() == "2 damaged files selected"
    assert page.replace_button.text() == "Replace 2 from backup…"
    assert page.bar.why_label.text() == (
        "The audio comes from a cleaner backup copy. The file keeps its own tags."
    )
    asked.answers = [False]
    page.replace_button.click()
    _idle(qtbot, page)
    assert page.status_text == "Replacement cancelled · nothing changed" and not service.replaced
    assert not page.bar.done.isVisible()

    asked.answers = [True]
    page.replace_button.click()
    _idle(qtbot, page)
    chosen = [Path(str(ITEMS[row]["path"])) for row in (0, 2)]
    assert service.replaced == [chosen]
    assert page.outcome.tone == "ok" and "Undo" in page.outcome.message_label.text()
    seen: list[bool] = []
    page.activity_requested.connect(lambda: seen.append(True))
    page.outcome.buttons[0].click()
    assert seen == [True]
    assert page.undo_button.isVisible() and page.undo_button.text() == "Undo 2 replacements…"

    # Undo asks too, and puts back exactly these; one that could not be stays on offer.
    service.kept_back = {"repair-03 Salt Road"}
    asked.answers = [False, True, True]
    page.undo_button.click()
    assert page.status_text == "Undo cancelled. Nothing changed." and not service.undone
    page.undo_button.click()
    _idle(qtbot, page)
    assert service.undone == [["repair-01 Low Tide", "repair-03 Salt Road"]]
    assert page.outcome.tone == "danger"
    assert page.status_text.splitlines() == [
        "Put back the original of 1 file.",
        "03 Salt Road.mp3: The file changed since.",
    ]
    assert page.undo_button.text() == "Undo 1 replacement…"
    service.kept_back = set()
    page.undo_button.click()
    _idle(qtbot, page)
    assert service.undone[1] == ["repair-03 Salt Road"]
    assert not page.bar.done.isVisible() and page.outcome.tone == "ok"
    assert [spec.title for spec in asked.specs[2:]] == [
        "Undo 2 replacements",
        "Undo 2 replacements",
        "Undo 1 replacement",
    ]
    page.shutdown()


def test_the_window_stays_open_while_files_are_replaced_or_restored(
    qtbot: Any, asked: _Asked, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _Service()
    page = _page(qtbot, service)
    page.table.selectRow(0)
    began, release = threading.Event(), threading.Event()

    def held(method: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        def run(*args: Any, **options: Any) -> dict[str, Any]:
            began.set()
            assert release.wait(10)
            return method(*args, **options)

        return run

    for name in ("execute_backup_replacement", "undo_lossless_repairs"):
        monkeypatch.setattr(service, name, held(getattr(service, name)))
    left: list[bool] = []
    page.back_requested.connect(lambda: left.append(True))
    asked.answers = [True, True]
    for button in (page.replace_button, page.undo_button):
        began.clear()
        release.clear()
        assert not page.writing
        button.click()
        qtbot.waitUntil(began.is_set, timeout=8_000)
        assert page.writing and page.run_line.property("writes") is True
        assert page.cancel_button.isVisible() and not page.pause_button.isVisible()
        assert not page.start_button.isEnabled() and not page.undo_button.isEnabled()
        page.activateWindow()
        qtbot.waitUntil(page.isActiveWindow)
        qtbot.keyClick(page, Qt.Key.Key_Escape)
        assert not left
        release.set()
        _idle(qtbot, page)
    assert not page.writing and service.undone == [["repair-01 Low Tide"]]
    page.shutdown()


def _cancel(qtbot: Any, page: DecodeVerifyPage, service: _Service, *, asks: bool = True) -> None:
    """Cancel the running step (a write asks first), then let its worker go on."""

    qtbot.waitUntil(service.began.is_set, timeout=8_000)
    assert page.cancel_button.isVisible() and page.cancel_button.isEnabled()
    # The dots promise a question, and the tip names the step that ends.
    assert page.cancel_button.text() == ("Cancel…" if asks else "Cancel")
    assert page.cancel_button.toolTip() == (
        "Ends after the current file. It asks first. Files already done stay as they are."
        if asks
        else "Ends the comparison. Nothing is written."
    )
    if asks:
        with answer_with(cancel=False):
            page.cancel_button.click()
        assert not service.stops[-1]()
    with answer_with(cancel=True) as questions:
        page.cancel_button.click()
        assert len(questions) == asks
    # The run on the automation server ends too; it is not left paused.
    assert server_control(service.stops[-1]) == "cancel"
    assert not page.cancel_button.isEnabled()
    assert service.gate is not None
    service.gate.set()
    _idle(qtbot, page)
    service.began.clear()
    service.gate.clear()


def test_each_step_can_be_cancelled_between_two_files(qtbot: Any, asked: _Asked) -> None:
    service = _Service()
    service.gate = threading.Event()
    page = _page(qtbot, service)
    _choose(page, 0, 2)
    # Comparing the copies: nothing is written, so nothing is asked.
    page.replace_button.click()
    qtbot.waitUntil(lambda: page.progress_bar.maximum() == 2, timeout=8_000)
    _cancel(qtbot, page, service, asks=False)
    assert page.status_text == "Replacement cancelled · nothing changed"
    assert not asked.specs and not service.replaced

    # Replacing: the file already done keeps its Undo.
    asked.answers = [True]
    # The comparison goes through; the replacement waits.
    asked.meanwhile = lambda: (service.began.clear(), service.gate.clear())  # type: ignore
    service.gate.set()
    page.replace_button.click()
    qtbot.waitUntil(lambda: page._runner.phase == "replace", timeout=8_000)
    _cancel(qtbot, page, service)
    assert [len(paths) for paths in service.replaced] == [1]
    assert page.undo_button.text() == "Undo 1 replacement…"
    page.shutdown()


def test_a_cancelled_undo_keeps_the_rest_on_offer(qtbot: Any, asked: _Asked) -> None:
    service = _Service()
    page = _page(qtbot, service)
    _choose(page, 0, 2)
    asked.answers = [True, True, True]
    page.replace_button.click()
    _idle(qtbot, page)
    service.gate = threading.Event()
    service.began.clear()
    page.undo_button.click()
    _cancel(qtbot, page, service)
    assert service.undone == [["repair-01 Low Tide"]]
    assert page.status_text == (
        "Put back the original of 1 file.\nCancelled. Undo can put back the rest."
    )
    assert page.outcome.tone == "neutral" and page.undo_button.text() == "Undo 1 replacement…"
    service.gate.set()
    page.undo_button.click()
    _idle(qtbot, page)
    assert service.undone[1] == ["repair-03 Salt Road"] and not page._receipts
    page.shutdown()


def test_a_closing_window_leaves_a_replacement_to_continue(qtbot: Any, asked: _Asked) -> None:
    service = _Service()
    service.gate = threading.Event()
    page = _page(qtbot, service)
    page.table.selectRow(0)
    asked.answers = [True]
    asked.meanwhile = lambda: (service.began.clear(), service.gate.clear())  # type: ignore
    service.gate.set()
    page.replace_button.click()
    qtbot.waitUntil(lambda: len(service.stops) == 2, timeout=8_000)
    page.shutdown()
    # Writing pauses on the server, as the closing window's other jobs do.
    assert server_control(service.stops[-1]) == "pause"
    service.gate.set()
    qtbot.waitUntil(lambda: not page._runner.busy, timeout=8_000)

    # A comparison has nothing to go on with: its run ends.
    again = _page(qtbot, service)
    again.table.selectRow(0)
    service.gate.clear()
    again.replace_button.click()
    qtbot.waitUntil(lambda: len(service.stops) == 3, timeout=8_000)
    again.shutdown()
    assert server_control(service.stops[-1]) == "cancel"
    service.gate.set()
    qtbot.waitUntil(lambda: not again._runner.busy, timeout=8_000)


def test_a_server_that_stops_answering_is_not_called_a_failure(
    qtbot: Any, asked: _Asked, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _Service()
    page = _page(qtbot, service)
    page.table.selectRow(0)
    asked.answers = [True, True, True]
    page.replace_button.click()
    _idle(qtbot, page)
    lost = DesktopServerDisconnected("The background server did not return a usable response.")
    seen: list[bool] = []
    page.activity_requested.connect(lambda: seen.append(True))
    for button, said in (
        (page.undo_button, "put the originals back. Some may be back."),
        (page.replace_button, "replaced the files. Some may be replaced."),
    ):
        if button is page.replace_button:
            # The comparison still answers; the replacement does not.
            monkeypatch.setattr(service, "preview_backup_replacement", _ready)
        service.fails = lost
        button.click()
        _idle(qtbot, page)
        assert page.status_text == (
            f"The background server stopped answering while it {said} "
            "Look in Activity before you try again."
        )
        assert page.outcome.tone == "danger"
        page.outcome.buttons[0].click()
    assert seen == [True, True]
    # What the page knows it replaced can still be undone.
    assert page.undo_button.text() == "Undo 1 replacement…"

    # A server that could not be reached was asked nothing: nothing may have changed.
    def unreachable(_route: ToolWriteRoute, _local: Any) -> Any:
        raise lost

    monkeypatch.setattr(ToolWriteRoute, "service", unreachable)
    asked.answers = [True]
    page.undo_button.click()
    _idle(qtbot, page)
    assert page.status_text == f"The Undo ended: {lost}"
    page.shutdown()


def _ready(paths: list[Path], **_options: Any) -> dict[str, Any]:
    items = [{"path": str(path), "status": "ready", "plan": {}} for path in paths]
    return {"items": items, "confirmation_id": "synthetic"}


def test_library_review_and_activity_follow_each_write(qtbot: Any, asked: _Asked) -> None:
    """The files are written by the server or by this page: the window's lists don't know."""

    service = _Service()
    page = _page(qtbot, service)
    told: list[str] = []
    page._window.tools_wiring = SimpleNamespace(after_tool_write=told.append)
    page.table.selectRow(0)
    asked.answers = [False, True, True]
    page.replace_button.click()
    _idle(qtbot, page)
    assert not told
    page.replace_button.click()
    _idle(qtbot, page)
    page.undo_button.click()
    _idle(qtbot, page)
    assert told == ["decode_verify", "decode_verify"]
    page.shutdown()


def test_nothing_is_written_when_the_writer_or_the_page_went_away(
    qtbot: Any, asked: _Asked, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _Service()
    page = _page(qtbot, service)
    page.table.selectRow(0)

    def lose(_route: ToolWriteRoute, show: Callable[[str], None]) -> bool:
        show("The write access changed meanwhile. Preview again.")
        return False

    with monkeypatch.context() as lost:
        lost.setattr(ToolWriteRoute, "allows_apply", lose)
        asked.answers = [True]
        page.replace_button.click()
        _idle(qtbot, page)
        assert page.status_text == "The write access changed meanwhile. Preview again."
        assert page.outcome.tone == "danger"
    # The person left while the copies were compared: no question opens over another page.
    page.replace_button.click()
    page.hide()
    _idle(qtbot, page)
    assert len(asked.specs) == 1 and not service.replaced
    assert page.status_text.startswith("Return to Full decode check")
    page.shutdown()


def test_a_large_selection_replaces_what_one_step_takes(qtbot: Any, asked: _Asked) -> None:
    service = _Service(tuple(_item(f"{n:03} Song.mp3") for n in range(300)))
    page = _page(qtbot, service)
    page.table.selectAll()
    assert page.bar.selection_label.text() == (
        "300 damaged files selected; one step takes the first 256"
    )
    assert page.replace_button.text() == "Replace 256 from backup…"
    asked.answers = [True]
    page.replace_button.click()
    _idle(qtbot, page)
    assert [len(paths) for paths in service.replaced] == [256]
    page.shutdown()


def test_the_undo_lists_each_file_it_puts_back() -> None:
    from beatneat.ui.decode_verify_dialog import _Receipt

    spec = _undo_spec([_Receipt("one", "M:\\Music\\01 Low Tide.flac")])
    row = spec.rows[0]
    assert (row.track, row.before, row.after) == (
        "01 Low Tide.flac",
        "From the backup copy",
        "The original",
    )
    assert row.tooltip == "M:\\Music\\01 Low Tide.flac" and spec.confirm_label == spec.title


def test_selected_decode_rechecks_exact_tracks_and_limits_findings(qtbot: Any) -> None:
    service = _Service()
    service.release.set()
    page = _page(qtbot, service)
    paths = tuple(Path(item["path"]) for item in (ITEMS[0], ITEMS[3]))
    page.open_selection(paths, 2)
    assert page.mode.value() == "selected"
    assert page.mode.cards["selected"].button.text() == "Selected in Library (2)"
    assert page.start_button.text() == "Check 2 files"
    _idle(qtbot, page)
    assert not service.audits
    assert page.start()
    _idle(qtbot, page)
    assert service.audits[0]["mode"] == "all"
    assert tuple(service.audits[0]["paths"]) == paths
    assert _names(page) == [PureWindowsPath(path).name for path in paths]
    page.open_selection((paths[1],), 1)
    _idle(qtbot, page)
    assert page.start_button.text() == "Check 1 file"
    assert not page._finished
    assert _names(page) == []  # A new selection has no findings until the next check.
    page.open_selection((), 2)
    _idle(qtbot, page)
    assert not _names(page)
    assert not page.start_button.isEnabled()
    assert not page.start() and len(service.audits) == 1
    page.open_selection((), 0)
    assert page.mode.value() == "missing"
    assert "selected" not in page.mode.cards


def test_selected_decode_date_is_a_separate_scope(qtbot):
    service = _Service()
    service.release.set()
    page = _page(qtbot, service)
    page.open_selection((Path(ITEMS[0]["path"]),), 1)
    _idle(qtbot, page)
    assert set(page.mode.cards) == {
        "selected",
        "missing",
        "not_verified_since",
        "all",
        "stream_only",
    }
    page.mode.set_value("not_verified_since")
    _idle(qtbot, page)
    assert page.start()
    _idle(qtbot, page)
    assert service.audits[-1]["mode"] == "not_verified_since"
    assert "paths" not in service.audits[-1] and page._finished
    page.since.setDate(page.since.date().addDays(-1))
    assert page.steps.current == PAGE_SCOPE and page.status_text == ""


def test_selected_decode_pages_and_skips_never_offer_outside_files(qtbot: Any) -> None:
    calls = []

    class Paged(_Service):
        def decode_findings(self, *, statuses, limit, offset=0, paths=None, include_summary=True):
            self.asked.append(statuses)
            if self.audits:
                calls.append((paths, include_summary))
            items = [i for i in self.items if paths is None or Path(i["path"]) in paths]
            return {
                "summary": _SUMMARY,
                "items": items[offset : offset + limit],
                "total": len(items),
            }

    service = Paged(tuple(_item(f"Track {i}.mp3") for i in range(1002)))
    service.release.set()
    page = _page(qtbot, service)
    named = (Path(service.items[-1]["path"]), Path("Other/Absent.mp3"), Path("Other/Text.txt"))
    page.open_selection(named, 3)
    _idle(qtbot, page)
    assert page.start()
    _idle(qtbot, page)
    assert calls == [(named, True)]
    assert _names(page) == [PureWindowsPath(path).name for path in named]
    assert page.table.item(1, 1).text() == "Not checked"
    assert "not supported" in page.table.item(2, 2).text()
    assert page._ended == "part" and page._left == 2
    assert page._said[1] != "ok"
    page.open_selection((named[-1],), 1)
    assert not page.start_button.isEnabled()
    _idle(qtbot, page)
    assert not page.start_button.isEnabled()
    assert _names(page) == [named[-1].name]
    assert "not supported" in page.table.item(0, 2).text()


def test_selected_decode_does_not_run_when_every_song_is_unavailable(qtbot):
    class Missing(_Service):
        def audit_decodes(self, **options):
            assert options["count_only"] and options["mode"] == "all"
            assert options["paths"] == (Path("Absent.mp3"),)
            return {"selected": 0, "gone": 1}

    page = _page(qtbot, Missing())
    page.open_selection((Path("Absent.mp3"),), 1)
    _idle(qtbot, page)
    assert not page.start_button.isEnabled()
    assert not page.start()
    assert _names(page) == ["Absent.mp3"]
    assert page.table.item(0, 1).text() == "Not checked"


def test_selected_decode_counts_a_gone_file_as_unchecked(qtbot):
    class Reduced(_Service):
        def audit_decodes(self, **options):
            # One fresh result and one gone file, even if the first song had an old result.
            if not options.get("count_only"):
                self.release.set()
                super().audit_decodes(**options)
            return {"selected": 1, "gone": 1, "stored": 1, "status": "completed"}

    page = _page(qtbot, Reduced())
    page.open_selection((Path(ITEMS[0]["path"]), Path("Gone.mp3")), 2)
    _idle(qtbot, page)
    assert page.start()
    _idle(qtbot, page)
    assert page._ended == "part" and page._left == 1


def test_stopped_selected_decode_never_offers_old_damage_for_replacement(qtbot):
    class Interrupted(_Service):
        def audit_decodes(self, **options):
            if options.get("count_only"):
                return {"selected": 1}
            return {"status": "stopped", "selected": 1, "stored": 0}

    page = _page(qtbot, Interrupted(({**ITEMS[0], "verified_at": "2001-01-01T00:00:00+00:00"},)))
    page.open_selection((Path(ITEMS[0]["path"]),), 1)
    _idle(qtbot, page)
    assert page.start()
    _idle(qtbot, page)
    page.table.selectAll()
    assert page.table.item(0, 1).text() == "Not checked"
    assert not page._replaceable()


def test_selected_decode_lists_each_file_if_findings_cannot_be_read(qtbot):
    class LostRead(_Service):
        def decode_findings(self, **options):
            if self.audits:
                raise RuntimeError("Cannot read results")
            return super().decode_findings(**options)

    service = LostRead()
    service.release.set()
    page = _page(qtbot, service)
    paths = (Path("First/One.flac"), Path("Third/Two.mp3"))
    page.open_selection(paths, len(paths))
    _idle(qtbot, page)
    assert page.start()
    _idle(qtbot, page)
    assert _names(page) == [p.name for p in paths]
    assert all(page.table.item(row, 1).text() == "Not checked" for row in range(2))
    assert page._said[1] != "ok" and not page._replaceable()


def test_selected_decode_retries_the_snapshot_across_pages(qtbot):
    calls = []

    class Paused(_Service):
        def audit_decodes(self, **options):
            if options.get("count_only"):
                return {"selected": len(options["paths"])}
            if not self.audits:
                self.audits.append(options)
                return {"status": "paused", "paused": True, "selected": 1002, "processed": 1}
            return super().audit_decodes(**options)

        def decode_findings(self, *, statuses, limit, offset=0, paths=None, include_summary=True):
            self.asked.append(statuses)
            if len(self.audits) == 2:
                calls.append((paths, include_summary))
            items = [i for i in self.items if paths is None or Path(i["path"]) in paths]
            return {
                "summary": _SUMMARY if include_summary else None,
                "items": items[offset : offset + limit],
                "total": len(items),
            }

    tracks = tuple(
        {**_item("Song.flac"), "path": f"Album {i * 2}/Song {i}.flac"} for i in range(1002)
    )
    service = Paused(tracks)
    service.release.set()
    page = _page(qtbot, service)
    paths = tuple(Path(item["path"]) for item in tracks)
    page.open_selection(paths, len(paths))
    _idle(qtbot, page)
    assert page.start()
    _idle(qtbot, page)
    assert page.paused
    page.open_selection(paths[:1], 1)
    page.toggle_pause()
    _idle(qtbot, page)
    assert [call["paths"] for call in service.audits] == [paths, paths]
    assert calls == [(paths[:1000], True), (paths[1000:], False)]
    assert page._summary == _SUMMARY
    assert _names(page) == [p.name for p in paths]
    assert page.table.item(1001, 1).text() == page.table.item(0, 1).text() != "Not checked"
