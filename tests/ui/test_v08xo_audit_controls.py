"""0.8.20: Pause, Continue and Cancel for the Credits audits (0.8.61: no Stop).

The Credits tool had no way to pause, stop or restart an audit. The Tools workspace's tools now
pause, continue and cancel an audit; a paused audit keeps what it found and says so, and
Continue goes on where it ended; Cancel asks first and forgets the place; a fresh Audit of a
paused audit asks Continue or Start over (0.8.61). Fake
automation services stand in for the operations; the gates hold an audit between two chunks of
files. 0.8.37 (part RD2, 6A stage 2): the Credits window and the windows built on it retired onto
the page, so a Plex artist audit (which cannot stop between files) is driven on the page too.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0762_plex_artists_dialog import FakePlexArtistsService

from beatneat.automation.credits_operations import read_page
from beatneat.ui.audit_controls import AuditInterrupted, AuditRun
from beatneat.ui.job_choices import answer_with
from beatneat.ui.plex_artists_tool import PlexArtistsTool
from beatneat.ui.tool_catalog import CreditsTool
from beatneat.ui.tool_run import AuditOutcome, ToolRunPage

_WAIT_MS = 15_000


class GatedCreditsService:
    """``audit_credits`` over six written files, two per chunk; the first page waits before its
    second chunk until the test lets it go (it honours ``is_cancelled`` like the operation)."""

    def __init__(self, files: int = 6, chunk: int = 2) -> None:
        self.files = [f"C:/Music/{index:02d} Lost.mp3" for index in range(files)]
        self.chunk = chunk
        self.offsets: list[int] = []
        self.waiting = threading.Event()
        self.go = threading.Event()

    def audit_credits(
        self,
        *,
        statuses: Sequence[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        progress: Callable[[int, int | None, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        **_unused: Any,
    ) -> dict[str, Any]:
        self.offsets.append(offset)
        page = self.files[offset : offset + limit]
        read: list[str] = []
        cancelled = False
        for start in range(0, len(page), self.chunk):
            if start == self.chunk and len(self.offsets) == 1:
                self.waiting.set()
                assert self.go.wait(_WAIT_MS / 1000)
            if is_cancelled is not None and is_cancelled():
                cancelled = True
                break
            read.extend(page[start : start + self.chunk])
            if progress is not None:
                # 0.9.9: a check of the whole scope counts from its first file.
                progress(offset + len(read), len(self.files), "Credits compared.")
        items = [{"path": path, "status": "lost", "repairable": True} for path in read]
        following = offset + len(read)
        return {
            "items": items,
            "count": len(items),
            "matching": len(items),
            "written_files_total": len(self.files),
            "scanned": len(read),
            "offset": offset,
            "limit": limit,
            "next_offset": None if following >= len(self.files) else following,
            "statuses": list(statuses or ["lost"]),
            "summary": {"by_status": {"lost": len(items)}, "repairable": len(items)},
            "read_only": True,
            **({"cancelled": True} if cancelled else {}),
        }


class GatedPlexArtistsService(FakePlexArtistsService):
    """The Plex artists audit, held at its first progress report until let go."""

    def __init__(self) -> None:
        super().__init__()
        self.waiting = threading.Event()
        self.go = threading.Event()
        self.audits = 0

    def audit_plex_artists(self, **arguments: Any) -> dict[str, Any]:
        self.audits += 1
        progress = arguments.get("progress")
        if self.audits == 1 and progress is not None:
            self.waiting.set()
            assert self.go.wait(_WAIT_MS / 1000)
            progress(1, None, "reading the artist catalog")  # raises once paused
        return super().audit_plex_artists(**arguments)


class _KeepsItsPlace(PlexArtistsTool):
    """0.9.9: the tool itself has Cancel only (a stopped read of Plex keeps nothing). This one
    stands for a tool that says where a stopped check goes on."""

    key = "keeps_its_place"
    resumable = True

    def audit(self, *args: Any, **kwargs: Any) -> AuditOutcome:
        outcome = super().audit(*args, **kwargs)
        return replace(outcome, next_offset=0) if outcome.cancelled else outcome


def test_a_tool_that_cannot_stop_between_files_sets_the_page_aside(qtbot: Any) -> None:
    service = GatedPlexArtistsService()
    page = ToolRunPage(lambda: service, confirm=lambda *_args: True)
    qtbot.addWidget(page)
    page.show()
    page.open_tool(_KeepsItsPlace(), last_audit=None)
    page.audit_button.click()
    assert service.waiting.wait(_WAIT_MS / 1000)
    assert page.pause_button.isVisible() and page.cancel_button.isVisible()

    page.pause_button.click()
    service.go.set()
    qtbot.waitUntil(lambda: not page.busy, timeout=_WAIT_MS)

    assert page.audit_run.state == "paused"
    assert page.rows == ()
    # 0.9.10: this tool was still counting, so there is no item to name.
    assert "Continue resumes the check" in page.note_label.text()
    page.continue_button.click()
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 3, timeout=_WAIT_MS)
    assert page.audit_run.state == "finished"


# -- the Tools workspace's Credits tool ----------------------------------------------------------


def _page(qtbot: Any, service: Any, ask: Callable[..., bool] = lambda *_args: True) -> ToolRunPage:
    page = ToolRunPage(lambda: service, ask=ask)
    qtbot.addWidget(page)
    page.show()
    page.open_tool(CreditsTool(), last_audit=None)
    return page


def test_the_credits_tool_pauses_and_continues(qtbot: Any) -> None:
    service = GatedCreditsService()
    asked: list[str] = []
    page = _page(qtbot, service, ask=lambda _parent, title, _text: asked.append(title) or True)
    page.audit_button.click()
    assert service.waiting.wait(_WAIT_MS / 1000)
    assert page.pause_button.isVisible() and page.cancel_button.isVisible()
    assert page.cancel_button.text() == "Cancel…"

    page.pause_button.click()
    service.go.set()
    qtbot.waitUntil(lambda: not page.busy, timeout=_WAIT_MS)

    assert page.audit_run.state == "paused"
    assert len(page.rows) == 2
    assert "Paused after 2 of 6" in page.note_label.text()
    assert "the 2 results listed so far stay" in page.note_label.text()
    assert page.continue_button.isVisible() and page.audit_button.text() == "Check again"
    assert page.continue_button.objectName() == "toolPageContinueButton"

    page.continue_button.click()
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 6, timeout=_WAIT_MS)
    assert service.offsets == [0, 2]
    assert page.audit_run.state == "finished"
    assert page.audit_button.text() == "Check again"
    assert not page.continue_button.isVisible()
    assert asked == []


def test_the_activity_strip_follows_a_non_artwork_tool_across_continue(qtbot: Any) -> None:
    from beatneat.ui.job_controls import JobControlBar

    service = GatedCreditsService()
    page = _page(qtbot, service)
    bar = JobControlBar("toolsTestStrip", lambda: [page.job], parent=page)
    page.audit()
    try:
        qtbot.waitUntil(lambda: page.progress_bar.value() == 2, timeout=_WAIT_MS)
        bar.refresh()
        assert "Credits" in bar.text() and "2 of 6 files done · 33%" in bar.text()
        assert bar.pause()
        assert not bar.continue_button.isEnabled()
    finally:
        service.go.set()
    qtbot.waitUntil(lambda: not page.busy, timeout=_WAIT_MS)

    bar.refresh()
    assert "Paused · 2 of 6 files done · 33%" in bar.text()
    assert page.continue_button.parentWidget() is page.progress_box
    assert bar.continue_()
    assert page.progress_bar.value() == 2
    assert page.progress_bar.maximum() == 6
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 6, timeout=_WAIT_MS)
    assert service.offsets == [0, 2]
    assert page.job.progress.done == 6


def test_the_credits_tool_cancels_at_once_and_forgets_its_place(qtbot: Any) -> None:
    """0.8.61: Cancel ends the audit at its next safe point and forgets the place: nothing is left
    to continue, and the next Audit starts from the first file. 0.9.10: it asks nothing, because a
    check only reads and there is no change to discard."""

    service = GatedCreditsService()
    asked: list[str] = []
    page = _page(qtbot, service, ask=lambda _parent, title, _text: asked.append(title) or True)
    page.audit_button.click()
    assert service.waiting.wait(_WAIT_MS / 1000)

    with answer_with(cancel=False) as questions:
        page.cancel_button.click()
    assert not questions and not asked
    assert page.audit_run.state == "cancelling"
    service.go.set()
    qtbot.waitUntil(lambda: not page.busy, timeout=_WAIT_MS)

    assert page.audit_run.state == "idle" and not page.audit_run.can_continue
    assert len(page.rows) == 2
    assert "Cancelled after 2 of 6" in page.note_label.text()
    assert "Check starts over from the first item" in page.note_label.text()
    assert not page.continue_button.isVisible()
    page.audit_button.click()
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 6, timeout=_WAIT_MS)
    assert service.offsets == [0, 0]


def test_a_fresh_audit_of_a_paused_audit_asks_continue_or_start_over(qtbot: Any) -> None:
    """0.8.61: Start (the audit button) asks first while a paused audit can continue:
    "Continue from 2 of 6" goes on from item 3 (nothing repeated or skipped); Start over
    reads every file again."""

    service = GatedCreditsService()
    page = _page(qtbot, service)
    page.audit_button.click()
    assert service.waiting.wait(_WAIT_MS / 1000)
    page.pause_button.click()
    service.go.set()
    qtbot.waitUntil(lambda: not page.busy, timeout=_WAIT_MS)
    assert page.audit_run.state == "paused"

    with answer_with(start=None) as questions:
        page.audit_button.click()
    assert questions[-1].continue_label == "Continue from 2 of 6 files"
    assert not page.busy and page.audit_run.state == "paused"
    with answer_with(start="continue"):
        page.audit_button.click()
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 6, timeout=_WAIT_MS)
    assert service.offsets == [0, 2]

    second = GatedCreditsService()
    other = _page(qtbot, second)
    other.audit_button.click()
    assert second.waiting.wait(_WAIT_MS / 1000)
    other.pause_button.click()
    second.go.set()
    qtbot.waitUntil(lambda: not other.busy, timeout=_WAIT_MS)
    with answer_with(start="start_over"):
        other.audit_button.click()
    qtbot.waitUntil(lambda: not other.busy and len(other.rows) == 6, timeout=_WAIT_MS)
    assert second.offsets == [0, 0]


# -- the bookkeeping and the operation's chunks --------------------------------------------------


def test_the_audit_run_states() -> None:
    run = AuditRun()
    assert not run.pause() and not run.stop() and not run.cancel()
    cancelled = run.begin()
    assert run.pause() and cancelled() and run.state == "pausing"
    assert run.interrupted(40) == "paused" and run.resume_offset == 40
    # 0.8.61: Stop is Pause's alias: a paused audit stays paused, with its place.
    assert run.stop() and run.state == "paused" and run.resume_offset == 40
    assert run.can_continue and run.can_cancel
    # Cancel forgets the place: the next audit starts over.
    assert run.cancel() and run.state == "idle" and run.resume_offset is None
    assert not run.can_continue
    cancelled = run.begin()
    assert run.cancel() and cancelled() and run.state == "cancelling"
    assert run.interrupted(12) == "idle" and run.resume_offset is None
    cancelled = run.begin()
    assert not cancelled()
    run.completed()
    assert run.state == "finished"
    guarded = run.guard(lambda *_args: None, lambda: True)
    with pytest.raises(AuditInterrupted):
        guarded(1, 2, "x")


def test_a_page_stops_between_two_chunks_with_what_it_read() -> None:
    files = [Path(f"{index}.mp3") for index in range(40)]
    seen: list[int] = []
    stop_after = 2

    def audit(chunk: Sequence[Path]) -> list[str]:
        seen.append(len(chunk))
        return [path.name for path in chunk]

    read, results, cancelled = read_page(
        files,
        audit,
        progress=None,
        is_cancelled=lambda: len(seen) >= stop_after,
        text="x",
    )

    assert cancelled and len(read) == 32 and results[-1] == "31.mp3"
    whole, everything, stopped = read_page(files, audit, progress=None, is_cancelled=None, text="x")
    assert not stopped and len(whole) == 40 and len(everything) == 40
