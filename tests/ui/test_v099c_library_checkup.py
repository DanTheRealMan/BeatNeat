"""0.9.9: the Library check-up is a page of its own, with its findings as a ranked list."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from beatneat.application.deep_check_facts import DeepCheckFacts
from beatneat.application.library_checkup import WHOLE_CHECKUP_TOOLS, CheckupRunOverview
from beatneat.application.tool_states import BadgeFacts, ToolState
from beatneat.automation.checkup_operations import DeepCheckPlan
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tools_checkup import (
    MANY_TRACKS,
    MAX_ROWS,
    DeepCheckDialog,
    LibraryCheckup,
    deep_check_time,
    schedule_clock,
)

NOW = datetime.now(UTC)
# The checks of these tests, by how many each found.
FOUND = {
    "credits": 12,
    "genres": 9,
    "comment_frames": 5,
    "plex_artists": 40,
    "artist_names": 3,
    "release_ids": 7,
    "decode_verify": 1,
    "look_alikes": 6,
    "album_duplicates": 2,
}


def _state(found: int, *, days: float = 1, stale: bool = False) -> ToolState:
    audit = ToolAuditRecord(NOW - timedelta(days=days), found, f"{found} example findings.")
    return ToolState("ready" if found else "applied", "saved", audit=audit, audit_stale=stale)


class _Job(CheckupJob):
    """A check-up job without a service: it records what the page asks for."""

    def __init__(self, owner: QObject) -> None:
        super().__init__(owner, lambda: None)  # type: ignore[arg-type, return-value]
        self.asked: list[str] = []
        self.plan: DeepCheckPlan | Exception = DeepCheckPlan()

    def deep_plan(self) -> DeepCheckPlan:
        if isinstance(self.plan, Exception):
            raise self.plan
        return self.plan

    def start_or_continue(self, parent: QWidget | None) -> None:
        self.asked.append("check")

    def start(self, *args: Any, **options: Any) -> None:
        self.asked.append("deep" if options.get("deep") else "due")


class _Page:
    def __init__(self, qtbot: Any, **options: Any) -> None:
        self.owner = QObject()
        self.job = _Job(self.owner)
        self.opened: list[str] = []
        self.blocker: Any = lambda _action, _retry: None
        self.server = False
        self.page = LibraryCheckup(
            lambda: self.opened.append("read"),
            self.opened.append,
            job=self.job,
            open_missing_covers=lambda: self.opened.append("covers"),
            open_deep_settings=lambda: self.opened.append("settings"),
            open_refit=lambda: self.opened.append("refit"),
            write_blocker=lambda action, retry: self.blocker(action, retry),
            server_writes=lambda: self.server,
            **options,
        )
        qtbot.addWidget(self.page)
        self.page.resize(1040, 900)
        self.page.show()

    def show(self, overview: CheckupRunOverview | None = None, **states: ToolState) -> None:
        self.page.show_results(states, plex_enabled=True, overview=overview)

    def rows(self) -> list[str]:
        return [
            row.objectName().removeprefix("toolsFinding_")
            for row in self.page._visible_rows()
            if not row.isHidden()
        ]

    def seen(self, name: str) -> bool:
        widget = self.page.findChild(QWidget, name)
        return widget is not None and widget.isVisibleTo(self.page)


def test_the_findings_are_ranked_and_name_what_they_count(qtbot: Any) -> None:
    view = _Page(qtbot)
    view.show(credits=_state(12), plex_artists=_state(40), decode_verify=_state(1))
    assert view.rows() == ["plex_artists", "credits", "decode_verify"]
    first, _second, last = view.page._visible_rows()
    assert first.count.text() == "40" and first.name.text().startswith("Plex artist items")
    assert (last.count.text(), last.what.text()) == ("1", "file damaged inside the audio")
    assert view.page.needs == 3
    first.button.click()
    assert first.button.text() == "Review 40" and view.opened == ["plex_artists"]


def test_a_long_list_shows_the_largest_and_the_rest_on_request(qtbot: Any) -> None:
    view = _Page(qtbot)
    view.show(**{key: _state(found) for key, found in FOUND.items()})
    assert len(view.rows()) == MAX_ROWS < len(FOUND)
    # One damaged file is the smallest number, and never behind "Show 1 more".
    assert view.rows()[-1] == "decode_verify" and "album_duplicates" not in view.rows()
    more = view.page.findChild(QPushButton, "toolsFindingsMore")
    assert more is not None and more.isVisibleTo(view.page)
    more.click()
    assert view.rows() == sorted(FOUND, key=lambda key: -FOUND[key])
    assert not more.isVisibleTo(view.page)


def test_damage_shows_first_however_many_there_is_to_do(qtbot: Any) -> None:
    view = _Page(qtbot)
    damaged = ToolState("blocked", "2 damaged", "2 of 1,200 files", audit=_state(2).audit)
    view.show(**{key: _state(found + 9) for key, found in FOUND.items()}, integrity=damaged)
    assert len(view.rows()) == MAX_ROWS
    assert {"integrity", "decode_verify"} <= set(view.rows())
    more = view.page.findChild(QPushButton, "toolsFindingsMore")
    assert more is not None and more.text() == "Show 2 more"


def test_an_old_finding_says_so_and_offers_to_check_again(qtbot: Any) -> None:
    view = _Page(qtbot)
    overview = CheckupRunOverview(1200, 20, NOW - timedelta(hours=2), 125, 14)
    view.show(overview, credits=_state(12, days=20, stale=True), genres=_state(0, stale=True))
    row = view.page._visible_rows()[0]
    assert row.when.text().endswith("out of date")
    assert row.button.text() == "Check this again"
    assert view.seen("toolsCheckupChanged") and view.seen("toolsOldClear")
    # Nothing found then is no promise now.
    assert not view.seen("toolsClear")


def test_nothing_to_do_says_nothing_needs_you(qtbot: Any) -> None:
    view = _Page(qtbot)
    every = {key: _state(0) for key in WHOLE_CHECKUP_TOOLS if key != "backup_compare"}
    done = CheckupRunOverview(1200, 20, NOW, 60, 0)
    cover_facts = replace(every["cover_facts"], scope_tracks=1200)
    every["cover_facts"] = cover_facts
    view.show(done, **every)
    assert not view.rows() and view.seen("toolsCheckupAllGood")
    assert not view.seen("toolsCheckupSoFar")
    assert "Credits, " in view.page._clear_row.words.text()
    # A check that is missing, old, or that never looked at some tracks ends that promise.
    total = len(every)
    unread = ToolAuditRecord(NOW, 0, "None damaged.", never=2)
    for part in (
        {key: state for key, state in every.items() if key != "release_ids"},
        every | {"credits": _state(0, stale=True)},
        every | {"integrity": ToolState("not_started", "2 never checked", audit=unread)},
    ):
        view.show(done, **part)
        assert not view.rows() and not view.seen("toolsCheckupAllGood")
        said = view.page._so_far.text
        assert said == (
            f"Nothing found so far. {total - 1} of {total} tools checked the whole library as it "
            "is now."
        )
        assert view.page.coverage == (total - 1, total) and not view.page.all_good
    line = view.page._first_waits_row
    assert view.seen("toolsNeverChecked") and line.badge is not None
    assert line.badge.text() == "Not every track checked · 1"
    assert [button.text() for button in line.buttons] == ["Integrity audit · 2 never checked"]
    assert "Integrity audit" not in view.page._clear_row.words.text()
    # So does a file that changed since, and an empty library.
    view.show(CheckupRunOverview(1200, 20, NOW, 60, 3), **every)
    assert not view.seen("toolsCheckupAllGood") and view.seen("toolsCheckupSoFar")
    view.show(
        CheckupRunOverview(0, 0, NOW, 60, 0),
        cover_facts=ToolState("not_started", "Never run", scope_tracks=0),
    )
    assert not view.seen("toolsCheckupAllGood") and not view.seen("toolsCheckupSoFar")
    assert view.seen("toolsCheckupFirst")
    covers = ToolState("not_started", "", missing_covers=4)
    view.show(done, credits=_state(0), cover_only=covers)
    assert not view.seen("toolsCheckupSoFar")
    assert not view.seen("toolsCheckupAllGood") and view.seen("toolsMissingCovers")
    button = view.page.findChild(QPushButton, "toolsShowMissingCovers")
    assert button is not None
    button.click()
    assert view.opened == ["covers"]


def test_results_that_cannot_be_read_keep_the_last_list(qtbot: Any) -> None:
    view = _Page(qtbot)
    view.show(credits=_state(12))
    view.page.read_failed()
    assert view.page.unreadable and view.seen("toolsCheckupTrouble")
    assert view.rows() == ["credits"]
    view.show(credits=_state(12))
    assert not view.page.unreadable and not view.seen("toolsCheckupTrouble")


def test_the_first_visit_offers_one_button(qtbot: Any) -> None:
    view = _Page(qtbot)
    view.show(CheckupRunOverview(1200))
    assert view.seen("toolsCheckupFirst") and not view.seen("toolsRefreshResults")
    button = view.page.findChild(QPushButton, "toolsCheckupFirstRun")
    assert button is not None
    button.click()
    assert view.job.asked == ["check"]


def test_the_deep_check_asks_first_and_starts_only_after_yes(qtbot: Any) -> None:
    view = _Page(qtbot)
    view.show(credits=_state(12))
    answers = [False, True]
    view.page.ask_deep_check = lambda _parent: answers.pop(0)
    button = view.page.findChild(QPushButton, "toolsDeepCheck")
    assert button is not None and button.text() == "Deep check…"
    button.click()
    assert view.job.asked == []
    button.click()
    assert view.job.asked == ["deep"]


def test_the_deep_check_shows_its_weekly_time_and_its_last_run(qtbot: Any) -> None:
    view = _Page(qtbot)
    assert view.page._deep_title.text() == "Deep check"
    assert "Last run" not in view.page._deep_text.text()
    view.page.set_deep_facts(DeepCheckFacts("03:00", NOW - timedelta(days=9)))
    assert view.page._deep_title.text() == f"Deep check: Sundays at {schedule_clock('03:00')}"
    assert "Last run" in view.page._deep_text.text()
    assert not view.seen("toolsDeepCheckNow")
    view.page.set_deep_due(NOW)
    button = view.page.findChild(QPushButton, "toolsDeepCheckNow")
    assert button is not None and button.isVisibleTo(view.page)
    button.click()
    assert view.job.asked == ["due"]
    settings = view.page.findChild(QPushButton, "toolsDeepSettings")
    assert settings is not None
    settings.click()
    assert view.opened == ["settings"]


def test_a_window_that_cannot_write_asks_at_the_click(qtbot: Any) -> None:
    view = _Page(qtbot)
    asked: list[bool] = []
    view.show(credits=_state(12))
    view.blocker = lambda _action, _retry: ReadOnlyReason(
        "Another window writes.", "run", lambda: asked.append(True)
    )
    view.page.refresh_write_access()
    assert view.page.notice.isVisibleTo(view.page) and not asked
    view.page.check_again()
    view.page._ask_deep()
    assert asked == [True, True] and view.job.asked == []
    # The reviews only read: they still open.
    view.page._visible_rows()[0].button.click()
    assert view.opened == ["credits"]


def test_while_the_server_writes_the_check_up_is_asked_of_it(qtbot: Any) -> None:
    view = _Page(qtbot)
    view.show(credits=_state(12))
    view.server = True
    view.page.refresh_write_access()
    assert view.page.notice.isVisibleTo(view.page)
    assert not view.page.notice.switch_button.isVisibleTo(view.page)
    assert view.page._refresh.text() == "Ask the server to check now"
    view.page.check_again()
    assert view.job.asked == ["check"]
    view.server = False
    view.page.refresh_write_access()
    assert not view.page.notice.isVisibleTo(view.page)
    assert view.page._refresh.text() == "Check again"


def test_the_progress_shows_while_it_runs_and_after_a_pause(qtbot: Any) -> None:
    view = _Page(qtbot)
    view.show(credits=_state(12))
    assert view.page.progress_words() == "" and not view.seen("toolsCheckupProgress")
    view.job.run = {
        "run_id": "c" * 32,
        "status": "running",
        "arguments": {},
        "progress": {"done": 4, "total": 20},
        "controls": {"pause": True, "cancel": True, "resume": False},
    }
    view.page._show_job()
    assert view.seen("toolsCheckupProgress") and view.rows() == ["credits"]
    assert "4" in view.page.progress_words() and "20" in view.page.progress_words()
    view.job.run = {**view.job.run, "arguments": {"deep": True}}
    view.page._show_job()
    assert "deep check" in view.page.progress_words().lower()


@pytest.mark.parametrize("width", [560, 800, 1040, 1600])
def test_the_list_fits_every_width(qtbot: Any, width: int) -> None:
    register_bundled_fonts()
    view = _Page(qtbot)
    view.page.setStyleSheet(stylesheet_for_theme("light", "large"))
    view.show(
        CheckupRunOverview(1200, 20, NOW, 60, 14),
        credits=_state(12),
        album_duplicates=_state(2, days=20, stale=True),
        release_ids=_state(0, stale=True),
        genres=_state(0),
    )
    view.page.resize(width, 900)
    for _ in range(4):
        QApplication.processEvents()
        qtbot.wait(20)
    content = view.page.findChild(QWidget, "toolsCheckupContent")
    assert content is not None and content.parentWidget() is not None
    assert content.width() <= content.parentWidget().width()
    for row in view.page._visible_rows():
        for part in (row.button, row.count, row.what, row.name):
            right = part.mapTo(row, part.rect().topRight()).x()
            assert right <= row.width(), (row.objectName(), part.objectName())
        assert row.button.width() >= row.button.sizeHint().width()
        assert row.what.height() >= row.what.heightForWidth(row.what.width())


def test_a_page_made_later_shows_what_it_already_knows(qtbot: Any) -> None:
    view = _Page(qtbot, later=True)
    changes: list[bool] = []
    view.page.changed.connect(lambda: changes.append(True))
    overview = CheckupRunOverview(1200, 20, NOW - timedelta(hours=2), 125, 14)
    view.show(overview, credits=_state(12), plex_artists=_state(40))
    view.page.show_refit({"reason": "Example.", "created_at": NOW.isoformat()})
    view.page.set_deep_facts(DeepCheckFacts("03:00"))
    view.page.set_reading(False)
    view.page.refresh_write_access()
    view.page.read_failed()
    # The panel on the Tools list needs no widget of this page.
    assert view.page.needs == 3 and view.page.files_changed == 14 and view.page.unreadable
    assert view.page.progress_words() == "" and changes
    assert view.page.findChild(QWidget) is None
    assert view.page.build() and not view.page.build()
    QApplication.processEvents()
    assert [row.objectName() for row in view.page._visible_rows()][1:] == [
        "toolsFinding_plex_artists",
        "toolsFinding_credits",
    ]
    assert view.seen("toolsCheckupTrouble") and view.seen("toolsCheckupChanged")
    assert "Sundays" in view.page._deep_title.text()


def test_an_old_finding_offers_only_what_its_tool_can_do(qtbot: Any) -> None:
    view = _Page(qtbot, checks_on_opening=lambda key: key == "credits")
    old = {"days": 20, "stale": True}
    view.show(credits=_state(12, **old), genres=_state(9, **old), album_duplicates=_state(0, **old))
    checks, opens = view.page._visible_rows()
    assert checks.button.text() == "Check this again"
    assert (opens.button.text(), opens.button.accessibleName()) == ("Open", "Open Genres")
    again = view.page.findChild(QPushButton, "toolsAgain_album_duplicates")
    assert again is not None and again.accessibleName().startswith("Open ")


def test_a_newer_live_state_makes_a_saved_check_old(qtbot: Any) -> None:
    view = _Page(qtbot)
    audit = _state(4, days=3).audit
    synced = ToolState(
        "applied", "Synced", badge=BadgeFacts("sync", NOW - timedelta(hours=1), NOW), audit=audit
    )
    view.show(plex_sync=synced, credits=_state(12))
    row = next(row for row in view.page._visible_rows() if row.key == "plex_sync")
    assert row.when.text().endswith("out of date")
    # A later audio check brings its own number, and damage it found is a finding at once.
    clean = _state(0, days=3).audit
    later = BadgeFacts("integrity", NOW - timedelta(hours=1), NOW, 2, 1200)
    broken = ToolState("blocked", "2 damaged", "2 of 1,200 files", badge=later, audit=clean)
    view.show(integrity=broken)
    (damage,) = view.page._visible_rows()
    assert (damage.key, damage.count.text(), damage.button.text()) == ("integrity", "2", "Review 2")


def _question(view: _Page, qtbot: Any, answer: str) -> tuple[list[str], bool]:
    """Press "Deep check…", read the question when it has its numbers, and answer it."""

    seen: list[str] = []

    def answer_it() -> None:
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, DeepCheckDialog) or not dialog.start.isEnabled():
            QTimer.singleShot(20, answer_it)
            return
        seen.extend(
            label.text() for label in dialog.findChildren(QLabel) if label.isVisibleTo(dialog)
        )
        dialog.accept() if answer == "yes" else dialog.reject()

    QTimer.singleShot(0, answer_it)
    view.job.asked.clear()
    view.page._ask_deep()
    qtbot.waitUntil(lambda: not view.page._planner.busy)
    return seen, view.job.asked == ["deep"]


def test_the_deep_check_says_what_it_reads_before_the_yes(qtbot: Any) -> None:
    view = _Page(qtbot)
    view.show(credits=_state(12))
    view.job.plan = DeepCheckPlan(1500, 40, 2, True, 6.2 * 3600)
    words, started = _question(view, qtbot, "no")
    said = " ".join(words)
    assert not started
    for part in (
        "Reads 1,500 tracks from start to end",
        "covers of 40 tracks",
        "2 backup folders",
        "the tags BeatNeat wrote, the file types and the folder artwork",
        "Asks Plex",
        "about 6 hours at the speed of the last deep check",
        "runs in this window; closing the window pauses it",
    ):
        assert part in said, part
    view.server, view.job.plan = True, DeepCheckPlan(MANY_TRACKS)
    words, started = _question(view, qtbot, "yes")
    said = " ".join(words)
    assert started and "runs on the background server" in said
    assert "can take a day or more on a network drive" in said
    assert "Asks Plex" not in said
    assert "backup folder" not in said and "covers" not in said
    # Numbers that can't be read say so; the person decides without them.
    view.job.plan = RuntimeError("synthetic")
    words, started = _question(view, qtbot, "yes")
    assert started and "could not count" in " ".join(words)


@pytest.mark.parametrize("size", ["small", "large"])
def test_the_deep_check_question_shows_all_its_words(qtbot: Any, size: str) -> None:
    register_bundled_fonts()
    dialog = DeepCheckDialog(None)
    qtbot.addWidget(dialog)
    dialog.setStyleSheet(stylesheet_for_theme("light", size))

    def whole() -> bool:
        QApplication.processEvents()
        labels = [one for one in dialog.findChildren(QLabel) if one.isVisibleTo(dialog)]
        return all(one.height() >= one.heightForWidth(one.width()) for one in labels)

    dialog.show()
    assert whole() and not dialog.start.isEnabled()
    dialog.show_plan(DeepCheckPlan(123_456, 420, 2, True, 6.2 * 3600))
    assert whole() and dialog.start.isEnabled()
    dialog.show_no_count()
    assert whole()


@pytest.mark.parametrize(
    ("tracks", "seconds", "words"),
    [
        (0, None, "It can take hours."),
        (MANY_TRACKS - 1, None, "It can take hours."),
        (200, 900.0, "less than an hour"),
        (900, 3700.0, "about 1 hour at"),
        (90_000, 3 * 86_400.0, "about 3 days"),
    ],
)
def test_the_time_a_deep_check_takes(tracks: int, seconds: float | None, words: str) -> None:
    assert words in deep_check_time(DeepCheckPlan(tracks, seconds=seconds))


def test_the_write_question_reads_as_a_sentence(qtbot: Any) -> None:
    view = _Page(qtbot)
    actions: list[str] = []
    view.blocker = lambda action, _retry: actions.append(action)
    view.page.refresh_write_access()
    assert set(actions) == {"save what the check-up finds"}
