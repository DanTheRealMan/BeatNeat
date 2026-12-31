"""0.9.9: Genres on the redesigned page: groups first, then the tracks of one group.

A check shows a card for each kind of fix. Repair takes the ticked groups, and only the picks in
them. A group's tracks are read in pages. The pane beside them holds a track's genres in order.
Every fixture here is synthetic."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QWidget
from tests.ui.test_v097_write_access_question import HELPER, _read_only

from beatneat.application import genre_repair
from beatneat.application.write_history_progress import history_row
from beatneat.config import UserSettings
from beatneat.ui.genre_groups import read_groups
from beatneat.ui.genres_page import FIX_ORDER, FIX_RULES, GenresPage
from beatneat.ui.job_choices import answer_with
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.window_jobs import WindowJob

PLAN_ID = "a" * 32
CONFIRMATION = "c" * 64


def row(
    record: int, reason: str, current: str, values: list[str], source: str = "value", **more: Any
) -> dict[str, Any]:
    held = more.pop("held", None)
    return {
        "record_id": record,
        "path": f"M:\\Music\\Album {record}\\Track {record}.mp3",
        "size_bytes": 100_000_000,
        "current": current,
        "current_genres": [current] if current else [],
        "reason": reason,
        "proposed": values[0] if values and held is None else None,
        "source": source,
        "values": values,
        "choices": [],
        "held": held,
        "evidence": {},
        **more,
    }


ROWS = [
    row(1, "junk", "BadMusic", ["Rock"], "musicbrainz", choices=["Soft Rock", "Pop"]),
    row(2, "junk", "BadMusic", ["Rock"], "musicbrainz"),
    row(3, "junk", "Other", ["Folk"], "backups"),
    row(4, "list", "Blues/Rock/Soul", ["Blues", "Rock", "Soul"]),
    row(5, "holiday", "Holiday", ["Holiday", "Pop"], "musicbrainz"),
    row(6, "refused", "80's", ["80's"], "none", held="refused"),
    row(7, "junk", "Glimble", [], "none"),
]


def plan_of(rows: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    return {
        "plan_id": PLAN_ID,
        "status": "planned",
        "settings": {"genre_values": "multiple", "genre_descriptors": "add_style"},
        "counts": {"files": len(rows), "fillable": 5, "several": 1},
        "rows": rows[:1],
        "rows_total": len(rows),
        "groups": genre_repair.groups(rows),
        "recovery": {
            "folder": "M:\\Backups",
            "folder_bytes_now": 0,
            "limit_bytes": 50_000_000_000,
            "volume_free_bytes": 900_000_000_000,
            "backup_bytes_needed": 500_000_000,
            "fits": True,
        },
        **more,
    }


class Service:
    """Answers as the service does; remembers what it was asked and by which thread."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, unread: int = 0) -> None:
        self.rows = ROWS if rows is None else rows
        self.unread = unread
        self.plans: list[dict[str, Any]] = []
        self.pages: list[tuple[str, int, int]] = []
        self.previews: list[dict[str, Any]] = []
        self.executed: list[str] = []
        self.undone: list[str] = []
        self.threads: set[int] = set()
        self.reading = threading.Event()
        self.go = threading.Event()
        self.go.set()
        self.result: dict[str, Any] = {}
        self.preview: dict[str, Any] = {}
        self.more: dict[str, Any] = {}
        self.kept = True
        self.left_out: dict[str, int] = {}

    def _settings(self) -> UserSettings:
        if self.kept:
            return UserSettings()
        return UserSettings(
            backup_strategy="database_history", frames_only_backup="backup_strategy"
        )

    def plan_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
        self.threads.add(threading.get_ident())
        if kwargs.get("plan_id"):
            group, limit, offset = kwargs["group"], kwargs["limit"], kwargs["offset"]
            self.pages.append((group, limit, offset))
            total, rows = genre_repair.page(
                self.rows, sources=kwargs.get("sources"), group=group, limit=limit, offset=offset
            )
            return {"plan_id": kwargs["plan_id"], "rows": rows, "rows_total": total}
        self.plans.append(kwargs)
        self.reading.set()
        self.go.wait(10)
        stopped = {"status": "stopped"} if kwargs["is_cancelled"]() else {}
        return plan_of(self.rows, **{**self.more, **stopped})

    def read_genres(self, **kwargs: Any) -> dict[str, Any]:
        if kwargs.get("count_only"):
            return {"remaining": self.unread, **self.left_out}
        read, self.unread = self.unread, 0
        return {"status": "completed", "read": read, "remaining": 0}

    def preview_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
        self.previews.append(kwargs)
        self.reading.set()
        self.go.wait(10)
        return self.preview or {
            "confirmation_id": CONFIRMATION,
            "file_count": 4,
            "by_source": {"musicbrainz": 2, "backups": 1, "value": 1},
            "samples": {"musicbrainz": [ROWS[0]]},
            "recovery": {"backup_bytes_needed": 5_000_000, "fits": True},
        }

    def execute_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
        self.executed.append(kwargs["confirmation_id"])
        kwargs["progress"](4, 4, "done")
        return {
            "status": "completed",
            "written": 4,
            "remaining": 0,
            "outcomes": {},
            "undo": {"available": True, "operation_ids": ["b" * 32]},
            **self.result,
        }

    def _create(self) -> Service:
        return self

    def undo_genre_repair(self, operation_id: str) -> dict[str, Any]:
        self.undone.append(operation_id)
        return {"restored_count": 4}


@pytest.fixture
def confirmed(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    """Every confirmation is accepted and kept."""

    seen: list[Any] = []

    def confirm(_parent: QWidget, spec: Any, **_options: object) -> bool:
        seen.append(spec)
        return True

    monkeypatch.setattr("beatneat.ui.genres_page.confirm_write", confirm)
    yield seen


def make(qtbot: Any, service: Service, **more: Any) -> GenresPage:
    page = GenresPage(lambda: service, **more)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(page)
    page.resize(1040, 820)
    page.show()
    return page


def idle(qtbot: Any, page: GenresPage) -> None:
    qtbot.waitUntil(lambda: not page.running and not page._pages.busy, timeout=10_000)


def checked(qtbot: Any, service: Service, **more: Any) -> GenresPage:
    page = make(qtbot, service, **more)
    page.check_button.click()
    idle(qtbot, page)
    return page


def repair(qtbot: Any, page: GenresPage, service: Service) -> None:
    """Repair what is ticked; the question is accepted."""

    done = len(service.executed)
    page.repair_button.click()
    qtbot.waitUntil(lambda: len(service.executed) > done and not page.running, timeout=10_000)


def undo(qtbot: Any, page: GenresPage) -> None:
    page.undo_button.click()
    idle(qtbot, page)


def choose_source(page: GenresPage, source: str) -> None:
    choice = page.cards.source_choice
    choice.setCurrentIndex(choice.findData(source))


def shows(card: QWidget, text: str) -> bool:
    return text in {label.text() for label in card.findChildren(QLabel)}


def opened(qtbot: Any, page: GenresPage, group: str) -> None:
    page.cards.cards[group].look_button.click()
    qtbot.waitUntil(lambda: bool(page.tracks.rows), timeout=10_000)


def cells(page: GenresPage, index: int) -> list[str]:
    return [page.tracks.table.item(index, column).text() for column in range(4)]


def test_genre_progress_distinguishes_waiting_for_plex_from_writing_files(qtbot: Any) -> None:
    from beatneat.ui.home_running import count_line, local_view

    page = make(qtbot, Service())
    now = [100.0]
    page.job.progress.clock = lambda: now[0]
    page.job.begin(4)
    now[0] += 1
    page._on_progress("execute", 4, 4, "updating Plex")
    assert "Plex" in page.run_line.title_label.text()
    assert "4 of 4" in page.run_line.progress_label.text()
    assert "99%" not in page.run_line.progress_label.text()
    now[0] += 20
    qtbot.waitUntil(
        lambda: "20 seconds waiting" in page.run_line.progress_label.text(), timeout=2500
    )
    assert page.run_line.progress_label.text() == page.job.line()
    assert "Plex" in page.job.line() and "No news" not in page.job.line()
    view = local_view(page.job)
    assert view.percent is None and "99%" not in count_line(view)
    assert "20 seconds waiting" in view.detail
    assert page.run_line.progress_bar.maximum() == 0
    page._on_progress("execute", 4, 5, "batch 2: reading 1 files")
    assert "Plex" not in page.run_line.title_label.text()
    assert "80%" in page.job.line() and not page.job.progress.snapshot().waiting


def test_the_check_says_how_much_history_it_read(qtbot: Any) -> None:
    class Reading(Service):
        def plan_genre_repair(self, **kwargs: Any) -> dict[str, Any]:
            for _record in range(6_000):
                history_row()
            return super().plan_genre_repair(**kwargs)

    service = Reading()
    service.go.clear()
    page = make(qtbot, service)
    page.check_button.click()
    label = page.run_line.progress_label
    try:
        qtbot.waitUntil(lambda: label.text() == "Checking earlier writes · 5,120 records read")
    finally:
        service.go.set()
    idle(qtbot, page)


def test_counts_during_a_check_reach_activity_too(qtbot: Any) -> None:
    page = make(qtbot, Service())
    page.job.begin(None)
    page._on_progress("plan", 11, 15, "")
    assert "73%" in page.job.line()
    assert "73%" in page.run_line.progress_label.text()
    page._on_progress("plan", 15, 15, "")
    assert "99%" in page.job.line() and "99%" in page.run_line.progress_label.text()
    page._on_progress("plan", 0, 0, "Reading history")
    assert "73%" not in page.job.line() and "Reading history" in page.job.line()


def test_the_time_left_is_measured_from_the_step_that_counts(qtbot: Any) -> None:
    page = make(qtbot, Service())
    now, label = [100.0], page.run_line.progress_label
    page._counting.clock = lambda: now[0]

    def say(at: float, done: int, total: int, text: str = "") -> str:
        now[0] = 100.0 + at
        page._on_progress("plan", done, total, text)
        return label.text()

    assert "Working out the time" in say(0, 0, 309_000)
    assert "about 1 min left" in say(10, 40_000, 309_000)
    say(12, 0, 0, "Checking earlier writes")
    # The first tracks of the next step come after 20 s of other work. That is not its pace.
    assert "Working out the time" in say(32, 256, 141_000)
    for second in range(1, 4):
        text = say(32 + second, 256 + 7_000 * second, 141_000)
    assert "less than a minute left" in text


def test_before_a_check_the_page_says_what_it_does_and_repairs_nothing(qtbot: Any) -> None:
    page = make(qtbot, Service())
    assert page.steps.current == PAGE_SCOPE
    assert page.check_button.text() == "Check" and page.check_button.isEnabled()
    assert page.summary.headline_label.text() == "Not checked yet"
    assert "No file changes." in page.summary.note_label.text()
    assert not page.repair_button.isEnabled() and not page.views.isVisible()
    assert not page.unread_card.isVisible()


def test_a_check_shows_a_card_for_each_kind_of_fix(qtbot: Any) -> None:
    service = Service()
    page = checked(qtbot, service)
    assert page.steps.current == PAGE_REVIEW
    assert threading.get_ident() not in service.threads
    assert service.plans[0]["groups"] is True and service.plans[0]["compare_hierarchy"] is False
    # The groups that hold a track, the ones left alone last.
    assert list(page.cards.cards) == ["junk", "list", "holiday", "left_alone"]
    junk = page.cards.cards["junk"]
    assert junk.name_label.text() == "Junk genre" and junk.count_label.text() == "3"
    assert "<b>BadMusic</b> → Rock" in junk.example_label.text()
    assert junk.note_label.text() == "From: MusicBrainz 2, Earliest backup 1"
    assert junk.look_button.text() == "Look at 3"
    left = page.cards.cards["left_alone"]
    assert left.tick is None and left.count_label.text() == "2"
    assert "1 whose letters the rules would change" in left.note_label.text()
    assert "1 without a source for a better genre" in left.note_label.text()
    assert page.summary.headline_label.text() == "5 tracks need a better genre · 3 groups"
    assert "Nothing was written." in page.summary.note_label.text()


def test_holiday_waits_for_a_tick_and_the_bar_counts_the_ticked_groups(qtbot: Any) -> None:
    page = checked(qtbot, Service())
    assert not page.cards.cards["holiday"].tick.isChecked()
    assert page.repair_button.text() == "Repair 4 tracks…" and page.repair_button.isEnabled()
    assert page.bar.selection_label.text() == "4 tracks in 2 groups"
    assert "Backups need 0.4 GB" in page.bar.why_label.text()
    assert "50.0 GB" in page.bar.why_label.text() and "limit" in page.bar.why_label.text()
    page.bar.all_button.click()
    assert page.repair_button.text() == "Repair 5 tracks…"
    page.bar.all_button.click()
    assert not page.cards.ticked() and not page.repair_button.isEnabled()
    assert page.bar.why_label.text() == "Tick a group first."


def test_small_backups_and_the_recovery_limit_are_named(qtbot: Any) -> None:
    from beatneat.ui.genre_repair_text import recovery_text

    page = checked(qtbot, Service())
    assert "5.0 MB" in page._space(5_000_000) and "limit" in page._space(5_000_000)
    assert "0.0 MB" not in page._space(1000)
    question = recovery_text({"backup_bytes_needed": 5_000_000, "folder_bytes_now": 2_000_000})
    assert "5.0 MB" in question and "2.0 MB" in question


def test_switching_genre_checks_clears_old_ticks(qtbot: Any) -> None:
    page = checked(qtbot, Service())
    page.fix_choice.setCurrentIndex(page.fix_choice.findData(FIX_ORDER))
    assert not page.cards.ticked() and not page.cards.isVisible()


def test_a_genre_check_names_what_ran_in_activity(qtbot: Any) -> None:
    page = checked(qtbot, Service())
    assert "Checking genres" in page.job.label


def test_written_genre_is_current_until_its_batch_is_undone(
    qtbot: Any, confirmed: list[Any]
) -> None:
    service = Service()
    service.result = {
        "batches": [{"undo_operation_id": "b" * 32, "files": 1, "written_genres": {"1": ["Pop"]}}]
    }
    page = checked(qtbot, service)
    repair(qtbot, page, service)
    opened(qtbot, page, "junk")
    assert page.tracks.table.item(0, 1).text() == "Pop"
    assert page.tracks.table.item(1, 1).text() == "BadMusic"
    undo(qtbot, page)
    qtbot.waitUntil(lambda: page.tracks.table.item(0, 1).text() == "BadMusic")


def test_an_individual_song_can_stay_out_of_the_genre_preview(
    qtbot: Any, confirmed: list[Any]
) -> None:
    from PySide6.QtCore import Qt

    service = Service()
    page = checked(qtbot, service)
    opened(qtbot, page, "junk")
    item = page.tracks.table.item(0, 0)
    assert item.checkState() == Qt.CheckState.Checked
    item.setCheckState(Qt.CheckState.Unchecked)
    page.show_groups()
    repair(qtbot, page, service)
    assert {str(p) for p in service.previews[-1]["paths"]} == {r["path"] for r in ROWS[1:4]}


def test_genre_undo_names_the_exact_batch(qtbot: Any, confirmed: list[Any]) -> None:
    service = Service()
    service.result = {
        "batches": [
            {
                "undo_operation_id": "b" * 32,
                "files": 2,
                "songs": ["Night Ferry", "Quiet Room"],
                "written_at": "2026-12-17T14:40:00+00:00",
            }
        ]
    }
    page = checked(qtbot, service)
    repair(qtbot, page, service)
    undo(qtbot, page)
    summary = confirmed[-1].summary
    assert "2 files" in summary and "Night Ferry" in summary and "Quiet Room" in summary
    assert "2026" in summary and ":" in summary


def test_repair_takes_the_ticked_groups_and_asks_once(qtbot: Any, confirmed: list[Any]) -> None:
    service = Service()
    page = checked(qtbot, service)
    page.cards.cards["list"].tick.setChecked(False)
    page.repair_button.click()
    idle(qtbot, page)
    qtbot.waitUntil(lambda: bool(service.executed), timeout=10_000)
    idle(qtbot, page)
    (preview,) = service.previews
    assert preview["plan_id"] == PLAN_ID and preview["reasons"] == ["junk"]
    assert "genre_choices" not in preview
    assert len(confirmed) == 1 and service.executed == [CONFIRMATION]
    # Two tracks are left alone, so not all is well.
    assert page.steps.current == PAGE_DONE and page.outcome.tone == "neutral"
    assert "Repaired the genres of 4 tracks" in page.outcome.message_label.text()
    assert not page.repair_button.isEnabled()
    assert page.bar.why_label.text() == "Tick another group, or check again to see what is left."


def test_undo_uses_the_receipt_of_the_last_batch(qtbot: Any, confirmed: list[Any]) -> None:
    service = Service()
    page = checked(qtbot, service)
    wrote: list[bool] = []
    page.wrote.connect(lambda: wrote.append(True))
    page.repair_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and not page.running, timeout=10_000)
    page.undo_button.click()
    idle(qtbot, page)
    assert service.undone == ["b" * 32] and len(confirmed) == 2 and len(wrote) == 2
    assert not page.undo_button.isVisible()


def test_a_groups_tracks_are_read_in_pages_without_a_new_check(qtbot: Any) -> None:
    rows = [row(number, "junk", "BadMusic", ["Rock"], "musicbrainz") for number in range(1, 61)]
    service = Service(rows)
    page = checked(qtbot, service)
    opened(qtbot, page, "junk")
    assert page.views.currentWidget() is page.tracks and page.pane.isVisible()
    assert page.tracks.title_label.text() == "Junk genre · 60"
    assert cells(page, 0) == ["Track 1.mp3", "BadMusic", "Rock", "MusicBrainz"]
    assert page.tracks.table.rowCount() == 25
    page.tracks.pager._next.click()
    qtbot.waitUntil(lambda: cells(page, 0)[0] == "Track 26.mp3", timeout=10_000)
    assert service.pages == [("junk", 25, 0), ("junk", 25, 25)]
    assert len(service.plans) == 1
    page.tracks.back_button.click()
    assert page.views.currentWidget() is page.cards and not page.pane.isVisible()
    assert page.inspector is None


def test_escape_goes_from_a_group_to_the_groups_then_to_tools(qtbot: Any) -> None:
    page = checked(qtbot, Service())
    back: list[bool] = []
    page.back_requested.connect(lambda: back.append(True))
    opened(qtbot, page, "junk")
    page._escape()
    assert page.views.currentWidget() is page.cards and not back
    page._escape()
    assert back == [True]


def test_the_pane_orders_removes_and_adds_genres(qtbot: Any) -> None:
    page = checked(qtbot, Service())
    opened(qtbot, page, "list")
    order = page.pane.order
    assert order.isVisible() and order.genres == ["Blues", "Rock", "Soul"]
    chips = [label.text() for label in order.findChildren(QLabel, "toolPageTouch")]
    assert chips == ["1. Blues", "2. Rock", "3. Soul"]
    assert order.buttons[("Rock", "earlier")].accessibleName() == "Move Rock forward"
    assert ("Blues", "earlier") not in order.buttons and ("Soul", "later") not in order.buttons
    order.buttons[("Rock", "earlier")].click()
    assert page._picks == {"4": ["Rock", "Blues", "Soul"]}
    assert cells(page, 0)[2] == "Rock · Blues · Soul (your choice)"
    order.buttons[("Blues", "remove")].click()
    assert order.genres == ["Rock", "Soul"]
    # What was left out can be added again, last.
    assert [action.text() for action in order.add_menu.actions()] == ["Blues"]
    order.add_menu.actions()[0].trigger()
    assert order.genres == ["Rock", "Soul", "Blues"]
    order.reset_button.click()
    assert page._picks == {} and order.genres == ["Blues", "Rock", "Soul"]
    assert cells(page, 0)[2] == "Blues · Rock · Soul" and not order.reset_button.isVisible()


def test_the_last_genre_stays_and_an_order_moved_back_is_no_choice(qtbot: Any) -> None:
    page = checked(qtbot, Service())
    opened(qtbot, page, "list")
    order = page.pane.order
    for genre in ("Blues", "Rock"):
        order.buttons[(genre, "remove")].click()
    assert order.genres == ["Soul"] and not order.buttons
    order.reset_button.click()
    order.buttons[("Blues", "later")].click()
    order.buttons[("Blues", "earlier")].click()
    assert page._picks == {}


def test_a_library_with_one_genre_replaces_it(qtbot: Any) -> None:
    service = Service()
    service.more = {"settings": {"genre_values": "single"}}
    page = checked(qtbot, service)
    assert "Keeps the genre that fits best" in page.cards.cards["list"].note_label.text()
    opened(qtbot, page, "junk")
    order = page.pane.order
    assert order.add_button.text() == "Use another"
    order.add_menu.actions()[0].trigger()
    assert page._picks == {"1": ["Soft Rock"]}
    assert order.note_label.text() == "This is your choice. Repair writes it."


def test_only_the_picks_of_ticked_groups_go_with_the_repair(
    qtbot: Any, confirmed: list[Any]
) -> None:
    service = Service()
    page = checked(qtbot, service)
    opened(qtbot, page, "list")
    page.set_choice("4", ["Soul", "Blues"])
    page.show_groups()
    opened(qtbot, page, "junk")
    page.set_choice("1", ["Rock", "Pop"])
    page.show_groups()
    page.cards.cards["list"].tick.setChecked(False)
    page.repair_button.click()
    qtbot.waitUntil(lambda: bool(service.previews), timeout=10_000)
    assert service.previews[0]["genre_choices"] == {"1": ["Rock", "Pop"]}
    idle(qtbot, page)
    assert confirmed


def test_a_track_left_alone_says_why_and_offers_no_genres(qtbot: Any) -> None:
    page = checked(qtbot, Service())
    opened(qtbot, page, "left_alone")
    assert cells(page, 0)[2] == "Left alone (the rules would change its letters)"
    assert not page.pane.order.isVisible()


def test_cancelling_the_check_shows_what_it_read(qtbot: Any) -> None:
    service = Service()
    service.go.clear()
    page = make(qtbot, service)
    page.check_button.click()
    qtbot.waitUntil(service.reading.is_set, timeout=10_000)
    assert page.steps.current == PAGE_CHECK and not page.summary.isVisible()
    assert page.run_line.isVisible() and page.cancel_button.text() == "Cancel"
    assert not page.run_line.pause_button.isVisible()
    page.cancel_button.click()
    assert page.run_line.progress_label.text() == "Ending the check. It shows what it read so far."
    service.go.set()
    idle(qtbot, page)
    assert "only a part" in page.summary.note_label.text()
    assert page.repair_button.isEnabled()


def test_cancelling_while_the_changes_are_planned_asks_and_writes_nothing(
    qtbot: Any, confirmed: list[Any]
) -> None:
    service = Service()
    page = checked(qtbot, service)
    service.reading.clear()
    service.go.clear()
    page.repair_button.click()
    qtbot.waitUntil(service.reading.is_set, timeout=10_000)
    assert page.steps.current == PAGE_APPLY and not page.writing
    page.cancel_button.click()
    service.go.set()
    idle(qtbot, page)
    assert not confirmed and not service.executed
    assert page.outcome.isVisible() and page.repair_button.isEnabled()


def test_leaving_the_page_while_the_changes_are_planned_opens_no_question(
    qtbot: Any, confirmed: list[Any]
) -> None:
    service = Service()
    page = checked(qtbot, service)
    service.reading.clear()
    service.go.clear()
    page.repair_button.click()
    qtbot.waitUntil(service.reading.is_set, timeout=10_000)
    page.hide()
    service.go.set()
    idle(qtbot, page)
    assert not confirmed and not service.executed


def test_a_group_can_be_read_while_the_repair_writes(qtbot: Any, confirmed: list[Any]) -> None:
    service = Service()
    release = threading.Event()
    started = threading.Event()
    original = service.execute_genre_repair

    def execute(**kwargs: Any) -> dict[str, Any]:
        kwargs["progress"](1, 4, "")
        started.set()
        release.wait(10)
        return original(**kwargs)

    service.execute_genre_repair = execute  # type: ignore[method-assign]
    page = checked(qtbot, service)
    page.repair_button.click()
    qtbot.waitUntil(started.is_set, timeout=10_000)
    assert page.writing and page.run_line.property("writes") is True
    assert page.pause_button.isVisible() and page.cancel_button.text() == "Cancel…"
    opened(qtbot, page, "junk")
    assert cells(page, 0)[1] == "BadMusic" and not page.pane.order.isEnabled()
    with answer_with(cancel=False) as asked:
        page.cancel_button.click()
    assert asked and page.job.state == "running"
    release.set()
    idle(qtbot, page)
    assert not page.writing and confirmed


def test_tracks_left_out_lead_to_activity(qtbot: Any, confirmed: list[Any]) -> None:
    service = Service()
    service.result = {"written": 3, "outcomes": {"failed": 1}}
    page = checked(qtbot, service)
    asked: list[str] = []
    page.connect_window(
        settings=lambda: asked.append("settings"), activity=lambda: asked.append("activity")
    )
    page.repair_button.click()
    qtbot.waitUntil(lambda: bool(service.executed) and not page.running, timeout=10_000)
    assert page.outcome.tone == "danger" and confirmed
    (button,) = page.outcome.buttons
    assert button.text() == "See them in Activity"
    button.click()
    page.settings_button.click()
    assert asked == ["activity", "settings"]


def test_unread_tracks_are_offered_before_the_check(qtbot: Any) -> None:
    service = Service(unread=1_204)
    page = make(qtbot, service)
    qtbot.waitUntil(page.unread_card.isVisible, timeout=10_000)
    assert page.unread_label.text() == (
        "An older version read only the first genre of 1,204 tracks."
    )
    page.read_button.click()
    qtbot.waitUntil(lambda: not page.running and not page.unread_card.isVisible(), timeout=10_000)
    assert page.outcome.tone == "ok"


def test_while_a_repair_is_paused_no_click_does_nothing_without_a_word(
    qtbot: Any, confirmed: list[Any]
) -> None:
    """The paused repair goes first: the buttons for a new read or check are off and say so."""

    service = Service(unread=12)
    page = checked(qtbot, service)
    qtbot.waitUntil(page.unread_card.isVisible, timeout=10_000)
    assert page.read_button.isEnabled() and page.check_button.isEnabled()
    service.result = {"status": "stopped", "resume": True, "written": 2, "remaining": 2}
    repair(qtbot, page, service)
    for button in (page.read_button, page.check_button):
        assert not button.isEnabled() and "paused" in button.toolTip()
    checks = len(service.plans)
    for start in (page.start_read, page.start_plan):
        page.outcome.show_outcome("")
        assert not start()
        assert "paused" in page.outcome.message_label.text()
    assert service.unread == 12 and len(service.plans) == checks


def test_the_order_choice_checks_the_order_and_needs_its_setting(qtbot: Any) -> None:
    service = Service()
    on: list[bool] = []
    page = make(qtbot, service, genre_order_on=lambda: bool(on))
    page.fix_choice.setCurrentIndex(page.fix_choice.findData(FIX_ORDER))
    assert not page.check_button.isEnabled()
    assert page.summary.note_label.text().startswith("Available when Settings")
    on.append(True)
    page.fix_choice.setCurrentIndex(page.fix_choice.findData(FIX_RULES))
    page.fix_choice.setCurrentIndex(page.fix_choice.findData(FIX_ORDER))
    page.check_button.click()
    idle(qtbot, page)
    assert service.plans[0]["compare_hierarchy"] is True


def test_a_read_only_window_asks_at_the_click(qtbot: Any, confirmed: list[Any]) -> None:
    service = Service()
    asked: list[tuple[str, Any]] = []
    blocked = [False]

    def write_blocked(action: str, retry: Any) -> bool:
        if blocked[0]:
            asked.append((action, retry))
        return blocked[0]

    page = checked(qtbot, service, write_blocked=write_blocked)
    blocked[0] = True
    opened(qtbot, page, "junk")
    page.show_groups()
    assert not asked  # looking asks nothing
    page.repair_button.click()
    assert [action for action, _retry in asked] == ["repair genres"] and not service.previews
    blocked[0] = False
    asked[0][1]()
    qtbot.waitUntil(lambda: bool(service.executed), timeout=10_000)
    idle(qtbot, page)
    assert confirmed


def test_a_click_that_waited_does_not_repair_other_groups(qtbot: Any) -> None:
    service = Service()
    retries: list[Any] = []
    blocked = [False]

    def write_blocked(_action: str, retry: Any) -> bool:
        if blocked[0]:
            retries.append(retry)
        return blocked[0]

    page = checked(qtbot, service, write_blocked=write_blocked)
    blocked[0] = True
    page.repair_button.click()
    at_click = retries[0].targets()
    page.cards.cards["holiday"].tick.setChecked(True)
    # The window compares them after the switch, and starts nothing.
    assert retries[0].targets() != at_click and not service.previews


def test_a_library_without_a_better_genre_says_so(qtbot: Any) -> None:
    service = Service([row(1, "junk", "Glimble", [], "none")])
    service.more = {"stats": {"examined": 9}}
    page = checked(qtbot, service)
    assert list(page.cards.cards) == ["left_alone"]
    assert not page.repair_button.isEnabled() and not page.bar.all_button.isVisible()
    # The track has no better genre, so not every genre follows the rules.
    assert page.summary.headline_label.text() == "Nothing to repair in the 9 tracks checked"
    assert "Checked 9 tracks. 1 track stays as it is." in page.summary.note_label.text()


def test_a_repair_whose_backups_are_not_kept_offers_no_undo(qtbot: Any) -> None:
    service = Service()
    page = checked(qtbot, service)
    assert page.steps.facts[PAGE_DONE].text() == "Undo here and in Activity"
    service.more = {"recovery": {"backups_kept": False}}
    service.kept = False
    page.check_button.click()
    idle(qtbot, page)
    assert page.steps.facts[PAGE_DONE].text() == "No Undo"
    assert "No Undo" in [label.text() for label in page.header.findChildren(QLabel)]


def test_a_repair_that_nothing_can_undo_is_chosen_and_confirmed_by_name(
    qtbot: Any, confirmed: list[Any]
) -> None:
    """No group starts ticked, and the question names every track, also the 201st."""

    rows = [row(index, "junk", "BadMusic", ["Rock"], "musicbrainz") for index in range(260)]
    service = Service(rows)
    service.more = {"recovery": {"backups_kept": False}}
    service.kept = False
    service.preview = {
        "confirmation_id": CONFIRMATION,
        "file_count": 260,
        "by_source": {"musicbrainz": 260},
        "samples": {"musicbrainz": rows},
        "renamed_to_fit": [
            {"from": f"Long {index}.mp3", "to": f"{index}.mp3"} for index in range(30)
        ],
        "renamed_to_fit_count": 30,
        "undo": {"available": False},
    }
    service.result = {"written": 260, "undo": {"available": False, "operation_ids": ["b" * 32]}}
    page = checked(qtbot, service)
    said = "With your backup setting, these changes cannot be undone."
    assert page.cards.ticked() == () and said in page.summary.note_label.text()
    assert not page.repair_button.isEnabled()
    page.bar.all_button.click()  # Tick all may choose them
    page.repair_button.click()
    qtbot.waitUntil(lambda: bool(service.executed), timeout=10_000)
    idle(qtbot, page)
    (spec,) = confirmed
    assert service.previews[0]["every_row"] is True
    assert [one.track for one in spec.rows[:260]] == [f"Track {index}.mp3" for index in range(260)]
    assert len(spec.rows) == 290
    assert spec.no_undo and spec.reversibility.startswith(said) and said in spec.summary
    text = page.outcome.message_label.text()
    assert "260" in text and "undo" not in text.casefold()
    assert not page.undo_button.isVisible()


def test_with_kept_backups_the_question_shows_a_few_of_each_source(
    qtbot: Any, confirmed: list[Any]
) -> None:
    rows = [row(index, "junk", "BadMusic", ["Rock"], "musicbrainz") for index in range(60)]
    service = Service(rows)
    service.preview = {
        "confirmation_id": CONFIRMATION,
        "file_count": 60,
        "by_source": {"musicbrainz": 60},
        "samples": {"musicbrainz": rows},
        "undo": {"available": True},
    }
    page = checked(qtbot, service)
    page.repair_button.click()
    qtbot.waitUntil(lambda: bool(service.executed), timeout=10_000)
    idle(qtbot, page)
    assert len(confirmed[0].rows) < 20 and not confirmed[0].no_undo


def test_when_every_track_changed_since_the_check_that_is_said(
    qtbot: Any, confirmed: list[Any]
) -> None:
    service = Service()
    service.preview = {
        "confirmation_id": None,
        "changed_since_plan": 4,
        "path_skipped": [{"path": "M:\\Music\\A.mp3", "message": "The path is hidden."}],
        "path_skipped_count": 1,
    }
    page = checked(qtbot, service)
    page.repair_button.click()
    idle(qtbot, page)
    assert not confirmed and not service.executed
    assert page.outcome.message_label.text() == (
        "4 tracks changed since the plan and are left out. "
        "A.mp3 left out: The path is hidden. Nothing was written."
    )


def test_after_a_repair_only_its_groups_wait_for_a_new_check(
    qtbot: Any, confirmed: list[Any]
) -> None:
    """The next group is repaired from the same check, with its tick and its choices."""

    service = Service()
    page = checked(qtbot, service)
    opened(qtbot, page, "list")
    page.set_choice("4", ["Soul", "Blues"])
    page.show_groups()
    page.cards.cards["holiday"].tick.setChecked(True)
    page.cards.cards["list"].tick.setChecked(False)
    repair(qtbot, page, service)
    assert service.previews[-1]["reasons"] == ["junk", "holiday"]
    junk, listed = page.cards.cards["junk"], page.cards.cards["list"]
    assert junk.group.done and not junk.tick.isChecked() and not junk.tick.isEnabled()
    assert shows(junk, "A repair took these tracks. Check again to see what is left.")
    assert not listed.group.done and listed.tick.isEnabled()
    assert page.summary.headline_label.text() == "1 track needs a better genre"
    assert "Files changed since this check." in page.summary.note_label.text()
    listed.tick.setChecked(True)
    assert page.repair_button.isEnabled() and page.steps.current == PAGE_REVIEW
    repair(qtbot, page, service)
    assert service.previews[-1]["reasons"] == ["list"]
    assert service.previews[-1]["genre_choices"] == {"4": ["Soul", "Blues"]}
    assert len(service.plans) == 1 and len(service.executed) == 2
    # Nothing is left of this check.
    assert not page.repair_button.isEnabled() and page.steps.current == PAGE_DONE
    assert page.bar.why_label.text() == "Check again to see what is left."
    assert page.summary.headline_label.text() == "Check again to see what is left."


def test_a_tick_of_another_group_survives_a_repair_of_one_source(
    qtbot: Any, confirmed: list[Any]
) -> None:
    service = Service()
    page = checked(qtbot, service)
    choose_source(page, "backups")
    assert list(page.cards.cards) == ["junk"]
    assert page.cards.cards["junk"].count_label.text() == "1"
    assert page.cards.cards["junk"].note_label.text() == "From: Earliest backup 1"
    assert page.repair_button.text() == "Repair 1 track…"
    repair(qtbot, page, service)
    assert service.previews[-1]["reasons"] == ["junk"]
    assert service.previews[-1]["sources"] == ["backups"]
    assert page.cards.cards["junk"].group.done
    choose_source(page, "")
    junk = page.cards.cards["junk"]
    # The two tracks of the other source still wait, chosen as before.
    assert junk.count_label.text() == "2" and junk.tick.isChecked() and not junk.group.done
    assert page.cards.cards["list"].tick.isChecked()
    opened(qtbot, page, "junk")
    assert [cells(page, line)[0] for line in range(2)] == ["Track 1.mp3", "Track 2.mp3"]
    assert page.tracks.table.rowCount() == 2


def test_the_source_filter_limits_what_is_shown_and_repaired(
    qtbot: Any, confirmed: list[Any]
) -> None:
    service = Service()
    page = checked(qtbot, service)
    choice = page.cards.source_choice
    assert choice.isVisible() and page.cards.source == ""
    assert [choice.itemText(place) for place in range(choice.count())] == [
        "Every source",
        "Earliest backup",
        "MusicBrainz",
        "The file's own value",
    ]
    choose_source(page, "musicbrainz")
    assert list(page.cards.cards) == ["junk", "holiday"]
    assert page.repair_button.text() == "Repair 2 tracks…"
    opened(qtbot, page, "junk")
    assert page.tracks.title_label.text() == "Junk genre · 2"
    assert page.tracks.table.rowCount() == 2
    page.show_groups()
    # What the filter hides keeps its tick, and a new check keeps the filter.
    choose_source(page, "")
    assert page.cards.cards["list"].tick.isChecked()
    choose_source(page, "musicbrainz")
    page.check_button.click()
    idle(qtbot, page)
    assert page.cards.source == "musicbrainz" and list(page.cards.cards) == ["junk", "holiday"]
    assert page.summary.headline_label.text() == "5 tracks need a better genre · 3 groups"
    # The filter stays at the top, right above its cards, also when there is one card.
    choose_source(page, "backups")
    card, line = page.cards.cards["junk"], page.cards.source_row
    qtbot.waitUntil(lambda: card.y() == line.height() + 8, timeout=5_000)
    assert line.y() == 0 and list(page.cards.cards) == ["junk"]


def test_one_source_offers_no_filter(qtbot: Any) -> None:
    page = checked(qtbot, Service([row(1, "junk", "BadMusic", ["Rock"], "musicbrainz")]))
    assert not page.cards.source_choice.isVisible()


def test_an_undo_makes_only_its_own_group_ready_again(qtbot: Any, confirmed: list[Any]) -> None:
    service = Service()
    page = checked(qtbot, service)
    page.cards.cards["list"].tick.setChecked(False)
    service.result = {"undo": {"available": True, "operation_ids": ["1" * 32, "2" * 32]}}
    repair(qtbot, page, service)
    page.cards.cards["list"].tick.setChecked(True)
    service.result = {
        "undo": {"available": True, "operation_ids": ["3" * 32]},
        "batches": [{"undo_operation_id": "3" * 32, "files": 17}],
    }
    repair(qtbot, page, service)

    def done() -> set[str]:
        return {key for key, card in page.cards.cards.items() if card.group.done}

    assert done() == {"junk", "list"}
    undo(qtbot, page)
    assert service.undone == ["3" * 32] and done() == {"junk"}
    assert "17 files" in confirmed[-1].summary
    listed = page.cards.cards["list"]
    # Not chosen again for the person, but ready at once.
    assert not listed.tick.isChecked() and listed.tick.isEnabled()
    undo(qtbot, page)
    assert done() == {"junk"}  # another batch of the same repair still stands
    assert "17 files" not in confirmed[-1].summary
    undo(qtbot, page)
    assert done() == set()
    page.cards.cards["junk"].tick.setChecked(True)
    repair(qtbot, page, service)
    assert service.previews[-1]["reasons"] == ["junk"] and len(service.plans) == 1


def test_a_repair_that_wrote_nothing_leaves_its_groups_ready_and_not_chosen(
    qtbot: Any, confirmed: list[Any]
) -> None:
    service = Service()
    service.result = {"written": 0, "outcomes": {"failed": 3}, "undo": {"available": False}}
    page = checked(qtbot, service)
    page.cards.cards["list"].tick.setChecked(False)
    repair(qtbot, page, service)
    junk = page.cards.cards["junk"]
    assert not junk.group.done and not junk.tick.isChecked() and junk.tick.isEnabled()
    assert "Nothing was written." in page.summary.note_label.text()


def test_the_header_says_at_once_when_nothing_can_be_undone(qtbot: Any) -> None:
    """The setting is read when the page opens, and again each time it shows."""

    service = Service()
    service.kept = False
    page = make(qtbot, service)
    qtbot.waitUntil(lambda: "no_undo" in page.header.touches.touches, timeout=10_000)
    assert page.steps.facts[PAGE_DONE].text() == "No Undo"
    service.kept = True
    page.hide()
    page.show()
    qtbot.waitUntil(lambda: "undo" in page.header.touches.touches, timeout=10_000)
    page.check_button.click()
    idle(qtbot, page)
    assert page.cards.ticked()
    # Backups were switched off after the check: nothing stays chosen for the person.
    service.kept = False
    page.hide()
    page.show()
    qtbot.waitUntil(lambda: "no_undo" in page.header.touches.touches, timeout=10_000)
    assert not page.cards.ticked()


def test_an_undo_of_an_earlier_checks_batch_says_so(qtbot: Any, confirmed: list[Any]) -> None:
    """The restored tracks are not in the newer check; what it found stays ready."""

    service = Service()
    page = checked(qtbot, service)
    page.repair_button.click()
    qtbot.waitUntil(lambda: bool(service.executed), timeout=10_000)
    idle(qtbot, page)
    page.check_button.click()
    idle(qtbot, page)
    assert page.repair_button.isEnabled()
    page.undo_button.click()
    idle(qtbot, page)
    assert service.undone == ["b" * 32]
    assert page.repair_button.isEnabled()
    assert "Files changed since this check." in page.summary.note_label.text()
    page.check_button.click()
    idle(qtbot, page)
    assert page.repair_button.isEnabled()


def test_a_group_opens_in_a_window_that_only_reads(qtbot: Any, tmp_path: Path) -> None:
    """The plan was kept while this window wrote; looking at it only reads."""

    window, *_rest = _read_only(qtbot, tmp_path, HELPER)
    service = Service(unread=3)
    window._create_ui_automation_service = service._create
    window.show()
    window.tools_wiring.open_tool("genres")
    page = window.tools_workspace._genres_page
    assert page is not None
    qtbot.waitUntil(lambda: page._unread == 3, timeout=10_000)
    page.show_plan(plan_of(service.rows))
    opened(qtbot, page, "junk")
    assert [one["record_id"] for one in page.tracks.rows] == [1, 2, 3]


def test_genre_names_are_text_not_markup(qtbot: Any) -> None:
    page = checked(qtbot, Service([row(1, "junk", "<b>R&B</b>", ["R&B"], "musicbrainz")]))
    card = page.cards.cards["junk"]
    assert card.example_label.text() == "<b>&lt;b&gt;R&amp;B&lt;/b&gt;</b> → R&amp;B"
    opened(qtbot, page, "junk")
    assert cells(page, 0)[1] == "<b>R&B</b>"


def test_an_unknown_kind_of_fix_still_gets_a_card() -> None:
    plan = {"groups": genre_repair.groups([row(1, "future", "A", ["B"]), row(2, "junk", "A", [])])}
    (future, left) = read_groups(plan)
    assert (future.key, future.name, future.writable) == ("future", "future", True)
    assert left.key == "left_alone" and not left.writable


def test_the_page_keeps_the_job_of_the_activity_strip(qtbot: Any) -> None:
    jobs: list[WindowJob[Any]] = []
    page = make(qtbot, Service(), register_job=jobs.append)
    assert jobs == [page.job] and page.job.label == "Repairing genres"
    page.shutdown()
    assert not page.start_plan()


def test_the_keyboard_reaches_the_first_group_after_a_check(qtbot: Any) -> None:
    page = make(qtbot, Service())
    page.check_button.setFocus()
    qtbot.keyClick(page.check_button, Qt.Key.Key_Space)
    idle(qtbot, page)
    assert page.window().focusWidget() is page.cards.cards["junk"].tick


def test_a_window_that_only_reads_says_so_and_the_rules_are_one_click_away(
    qtbot: Any, tmp_path: Path
) -> None:
    window, *_rest, questions = _read_only(qtbot, tmp_path, HELPER)
    window.show()
    window.tools_wiring.open_tool("genres")
    page = window.tools_workspace._genres_page
    assert page is not None
    qtbot.waitUntil(page.notice.isVisible, timeout=10_000)
    assert page.check_button.isEnabled() and questions.asked == []
    page.check_button.click()
    assert [ask.action for ask in questions.asked] == ["audit genres"] and not page.running
    page.settings_button.click()
    assert window.navigation.currentRow() == Workspace.SETTINGS
    # First display can finish loading the saved folds after opening the requested setting.
    QTimer.singleShot(50, window, lambda: window.settings_workspace.set_show_advanced(False))
    qtbot.wait(600)
    target = window.settings_workspace.find_control("junkGenresEdit")
    assert target is not None and not target.visibleRegion().isEmpty()
    window.tools_wiring.show_genres_page()
    page.fix_choice.setCurrentIndex(page.fix_choice.findData(FIX_ORDER))
    page.settings_button.click()
    qtbot.wait(600)
    order = window.settings_workspace.find_control("genreHierarchyComboBox")
    assert order is not None and not order.visibleRegion().isEmpty()
    window.tools_wiring.show_genres_page()
    # Opened again it is the same page, connected once.
    assert window.tools_workspace._genres_page is page
    assert window.tools_workspace._tool_forms.count(page) == 1
