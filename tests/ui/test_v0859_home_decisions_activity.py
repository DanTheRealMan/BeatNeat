"""0.8.59: Home's Your decisions (option B, a pipeline funnel) and Recent activity (option B,
grouped batches).

Your decisions: To review → Approved → Written as connected stages with their counts and
actions, the other queues indented under them (each drops out at 0), the quiet footer with the
pace and the eight weeks, the reading, all-reviewed, nothing-approved and empty states, the
vertical path when narrow, and Waiting for you leaving out the counts the card shows.

Recent activity: one row per run with its count under day labels, the stripes, the filter
chips, a batch that opens to its changes, Undo… where Activity offers it (through Activity's
own Undo), Plex syncs, leveling, conversions and failed or interrupted changes from the
existing journals. Synthetic data only.
"""

from __future__ import annotations

from datetime import UTC, date, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QWidget
from tests.ui.home_clock import freeze_home_clock, local_moment

from beatneat.application.activity_feed import (
    ActivityDetail,
    ActivityEntry,
    ActivityTrack,
    FieldChange,
    entry_for_change,
    home_shows,
    read_activity,
    read_home_activity,
)
from beatneat.application.home_overview import HomeOverview, RecentChange
from beatneat.application.home_status import DecisionWeek
from beatneat.application.library_analytics import HomeHealth
from beatneat.application.review_pace import BulkReviewPace, ReviewPace
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.activity_workspace import InterruptedSummary, UndoState
from beatneat.ui.home_activity import (
    chip_counts,
    chip_of,
    day_label,
    kid_words,
    row_detail,
    row_shape,
    row_tone,
)
from beatneat.ui.home_decisions import DecisionsPanel, duration_text, review_estimate
from beatneat.ui.home_workspace import HomeWorkspace, PipelineCounts

# 0.8.61: one instant, a Wednesday at noon here, that Home reads too: taken from the real clock
# at import, a run that crossed midnight showed the rows under Yesterday instead of Today.
NOW = local_moment(2026, 11, 25).astimezone(UTC)


@pytest.fixture(autouse=True)
def _home_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    freeze_home_clock(monkeypatch, NOW)


def _home(qtbot: Any, width: int = 1366, height: int = 900) -> HomeWorkspace:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(width, height)
    home.show()
    qtbot.waitUntil(lambda: home.decisions_panel is not None and home.decisions_panel.isVisible())
    return home


def _panel(home: HomeWorkspace) -> DecisionsPanel:
    panel = home.decisions_panel
    assert panel is not None
    return panel


def _counts(review: int, approved: int) -> PipelineCounts:
    return PipelineCounts(500, 0, 0, review, approved, 500)


def _health(changes: int, days: int = 7) -> HomeHealth:
    return HomeHealth(NOW, 500, (), (), (), recent_changes=changes, trend_days=days)


# Your decisions --------------------------------------------------------------------------


def test_the_path_shows_to_review_approved_and_written_with_their_actions(qtbot: Any) -> None:
    home = _home(qtbot)
    panel = _panel(home)
    # Before the first read every count is reading, never a false 0.
    assert panel.reading
    assert panel.review_stage.number.text() == "—"
    assert "Reading" in panel.review_stage.caption.text()
    assert panel.review_button.isHidden() and panel.apply_button.isHidden()

    home.set_oldest_proposal(NOW - timedelta(days=9, minutes=5))
    home.set_pipeline_counts(_counts(214, 37))
    home.set_health(_health(2410))

    assert panel.review_stage.number.text() == "214"
    assert panel.review_stage.caption.text() == "proposals\noldest 9 days ago"
    assert panel.approved_stage.number.text() == "37"
    assert panel.approved_stage.caption.text() == "changes ready to write\nnothing written yet"
    assert panel.written_stage.number.text() == "2,410"
    assert panel.written_stage.caption.text() == "in the last 7 days\neach one can be undone"
    # Amber only on the one stage that is waiting to write.
    assert panel.apply_button.text() == "Apply 37…"
    assert panel.apply_button.property("kind") == "write"
    assert panel.review_button.property("kind") == "primary"
    assert panel.activity_button.property("kind") == "quiet"
    write_buttons = [
        button for button in panel.findChildren(QPushButton) if button.property("kind") == "write"
    ]
    assert write_buttons == [panel.apply_button]

    destinations: list[str] = []
    applied: list[bool] = []
    opened: list[bool] = []
    home.destination_requested.connect(destinations.append)
    home.apply_requested.connect(lambda: applied.append(True))
    home.history_requested.connect(lambda: opened.append(True))
    panel.review_button.click()
    panel.apply_button.click()
    panel.activity_button.click()
    assert destinations == ["review"] and applied == [True] and opened == [True]

    # The trend switch decides the Written period.
    home.set_health(_health(5120, 30))
    assert panel.written_stage.caption.text().startswith("in the last 30 days")


def test_stage_states_when_nothing_is_approved_or_left_to_review(qtbot: Any) -> None:
    home = _home(qtbot)
    panel = _panel(home)
    home.set_pipeline_counts(_counts(12, 0))
    assert panel.approved_stage.property("idle") is True
    assert panel.approved_stage.caption.text() == "Approve proposals to queue them here"
    assert panel.apply_button.isHidden()

    home.set_pipeline_counts(_counts(0, 5))
    assert panel.review_stage.caption.text().startswith("All reviewed")
    assert panel.review_stage.dot.shape == "check"
    assert panel.review_button.isHidden()
    assert not panel.apply_button.isHidden()

    # More approved than one Apply takes: the button names one batch.
    home.set_pipeline_counts(_counts(0, 400))
    assert panel.apply_button.text() == "Apply 256…"
    assert "256 at a time" in panel.approved_stage.caption.text()


def test_apply_says_why_it_cannot_write_now(qtbot: Any) -> None:
    home = _home(qtbot)
    panel = _panel(home)
    home.set_pipeline_counts(_counts(3, 4))
    home.set_apply_state("Media writes are disabled in Safe Mode.")
    assert not panel.apply_button.isEnabled()
    assert panel.apply_button.toolTip() == "Media writes are disabled in Safe Mode."
    home.set_apply_state("", "Read-only: the automation server is writing.")
    assert panel.apply_button.isEnabled()
    assert "automation server" in panel.apply_button.toolTip()


def test_the_other_queues_sit_under_the_path_and_drop_out_at_zero(qtbot: Any) -> None:
    home = _home(qtbot)
    panel = _panel(home)
    home.set_pipeline_counts(_counts(214, 37))
    rows = panel.queue_rows()
    assert all(row.isHidden() for row in rows.values())

    home.set_duplicate_counts(groups=52, past_removals=18)
    home.set_decode_damage(12, 3)
    home.set_overview(HomeOverview(LibraryStatusCounts(500, 40, 20, NOW), (), NOW, 23))
    home.set_checkup_summary(checked_at=NOW - timedelta(hours=7), findings=96)

    shown = {key for key, row in rows.items() if row.isVisibleTo(panel)}
    assert shown == {"duplicates", "past_removals", "damaged", "intake", "checkup"}
    assert rows["duplicates"].accessibleName() == "52 duplicate groups · choose the copy to keep"
    assert rows["past_removals"].property("sub") is True
    assert "3 can't be decoded" in rows["damaged"].accessibleName()
    damaged_number = rows["damaged"].findChild(QLabel, "homeDecisionQueueNumber")
    assert damaged_number is not None and damaged_number.property("tone") == "danger"
    assert "checked 7 h ago" in rows["checkup"].accessibleName()

    destinations: list[str] = []
    decoded: list[bool] = []
    home.destination_requested.connect(destinations.append)
    home.decode_verify_requested.connect(lambda: decoded.append(True))
    for name in (
        "homeDecisionsDuplicatesButton",
        "homeDecisionsPastRemovalsButton",
        "homeDecisionsDamagedButton",
        "homeDecisionsIntakeButton",
        "homeDecisionsCheckupButton",
    ):
        button = panel.findChild(QPushButton, name)
        assert button is not None and button.property("kind") != "write", name
        button.click()
    assert destinations == ["duplicates", "past_removals", "intake", "checkup"]
    assert decoded == [True]

    home.set_duplicate_counts(groups=0, past_removals=0)
    home.set_decode_damage(0)
    assert rows["duplicates"].isHidden() and rows["damaged"].isHidden()
    assert rows["past_removals"].isHidden()


def test_nothing_waiting_is_the_empty_state(qtbot: Any) -> None:
    home = _home(qtbot)
    panel = _panel(home)
    home.set_pipeline_counts(_counts(0, 0))
    home.set_overview(HomeOverview(LibraryStatusCounts(500, 40, 20, NOW), (), NOW, 0))
    assert panel.empty_shown
    assert panel.findChild(QWidget, "homeDecisionsFlow").isHidden()
    home.set_duplicate_counts(groups=2, past_removals=0)
    assert not panel.empty_shown


def test_the_pace_sits_in_the_footer_and_estimates_the_proposals(qtbot: Any) -> None:
    home = _home(qtbot)
    panel = _panel(home)
    home.set_pipeline_counts(_counts(214, 0))
    weeks = tuple(
        DecisionWeek(date(2026, 10, 5) + timedelta(weeks=index), 400 + index, 50)
        for index in range(8)
    )
    home.set_decisions(weeks, ReviewPace(6.0, 120), BulkReviewPace(40.0, 25, 14))

    pace = panel.findChild(QLabel, "homeApprovalPace")
    bulk = panel.findChild(QLabel, "homeBulkApprovalPace")
    assert pace is not None and bulk is not None
    assert pace.accessibleName() == "Approvals one at a time take you about 6 s each"
    assert "One at a time" in pace.text() and "6 s" in pace.text()
    assert bulk.accessibleName() == "Bulk approvals take you about 40 s per batch of 25"
    assert panel.estimate.text() == (
        "214 at your pace: about 21 min one at a time, about 6 min in bulk"
    )
    weeks_text = panel.findChild(QLabel, "homeDecisionsWeeks")
    assert weeks_text is not None and weeks_text.text() == "3,628 decided in 8 weeks"
    accuracy = panel.findChild(QLabel, "homeAccuracyRefit")
    assert accuracy is not None and accuracy.text().startswith("96.9% of confident")

    home.set_approval_pace_enabled(False)
    assert pace.isHidden() and bulk.isHidden()
    assert panel.estimate.text() == "" and panel.estimate.parentWidget().isHidden()


def test_the_estimate_uses_only_the_figures_shown() -> None:
    assert review_estimate(214, ReviewPace(6.0, 60), None) == (
        "214 at your pace: about 21 min one at a time"
    )
    assert review_estimate(30, None, BulkReviewPace(40.0, 25, 10)) == (
        "30 at your pace: about 1 min in bulk"
    )
    assert review_estimate(0, ReviewPace(6.0, 60), None) is None
    assert duration_text(20) == "under a minute"
    assert duration_text(5_000) == "about 1 h 23 min"


def test_the_card_shows_at_every_width_and_turns_vertical_when_narrow(qtbot: Any) -> None:
    # One column (under 850 px of Home) keeps the card, above Recent activity.
    home = _home(qtbot, 700, 900)
    panel = _panel(home)
    activity = home.findChild(QWidget, "homeRecentChanges")
    assert panel.isVisible() and activity is not None
    assert (
        panel.mapTo(home, panel.rect().topLeft()).y()
        < activity.mapTo(home, activity.rect().topLeft()).y()
    )

    card = DecisionsPanel()
    qtbot.addWidget(card)
    card.set_pipeline(214, 37)
    card.resize(520, 700)
    card.show()
    qtbot.waitUntil(lambda: card.compact and card.width() < 640)

    def top_left(widget: QWidget) -> Any:
        return widget.mapTo(card, widget.rect().topLeft())

    # The arrangement follows the width one pass of the event loop later: wait for it.
    qtbot.waitUntil(
        lambda: (
            top_left(card.review_stage).x() == top_left(card.written_stage).x()
            and top_left(card.written_stage).y() > top_left(card.review_stage).y()
        )
    )
    card.resize(1100, 700)
    qtbot.waitUntil(lambda: not card.compact)
    qtbot.waitUntil(
        lambda: (
            top_left(card.review_stage).y() == top_left(card.written_stage).y()
            and top_left(card.written_stage).x() > top_left(card.review_stage).x()
        )
    )


def test_the_waiting_for_you_strip_is_gone_and_a_saved_order_naming_it_still_reads(
    qtbot: Any,
) -> None:
    """0.8.59: Your decisions carries the queues and Running and
    next the running summary, so Home has no Waiting for you strip; a saved order or a
    settings profile that names it reads without it."""

    from beatneat.config import HOME_SECTION_LABELS, UserSettings

    home = _home(qtbot)
    home.set_pipeline_counts(_counts(3, 1))
    assert home.findChild(QWidget, "homeQueues") is None
    for name in ("homeReviewQueue", "homeDuplicatesQueue", "homeIntakeQueue"):
        assert home.findChild(QPushButton, name) is None, name
    assert "queues" not in HOME_SECTION_LABELS
    assert "Waiting for you" not in HOME_SECTION_LABELS.values()
    saved = UserSettings.model_validate(
        {"home_sections": ["figures", "queues", "decisions", "activity", "jobs"]}
    )
    assert saved.home_sections == ["figures", "decisions", "activity", "jobs"]
    assert "queues" not in UserSettings().home_sections


# Recent activity -------------------------------------------------------------------------


def _change(
    category: str,
    *,
    minutes: int,
    count: int = 1,
    undo: bool = False,
    undone: bool = False,
    journal: str = "file",
    name: str | None = None,
    span: int = 0,
) -> RecentChange:
    at = NOW - timedelta(minutes=minutes)
    return RecentChange(
        category,  # type: ignore[arg-type]
        undo,
        journal,  # type: ignore[arg-type]
        (f"{minutes:032x}",),
        count,
        0,
        at,
        at - timedelta(minutes=span),
        name=name,
        undone=undone,
    )


def _entries() -> tuple[ActivityEntry, ...]:
    batch = entry_for_change(_change("batch", minutes=10, count=24, journal="bulk"))
    renamed = entry_for_change(_change("filename", minutes=20, count=14, journal="filename"))
    restored = entry_for_change(_change("tags", minutes=30, undo=True, name="02 - Lantern.mp3"))
    undone = entry_for_change(_change("tags", minutes=40, undone=True, name="02 - Lantern.mp3"))
    recycled = entry_for_change(
        _change("duplicate_removal", minutes=50, count=6, journal="recovery", span=8)
    )
    plex = ActivityEntry(
        key="workflow:" + "a" * 32,
        kind="plex",
        filters=("plex",),
        title="Plex synced",
        detail="Low Tide Radio and 2 more albums refreshed",
        at=NOW - timedelta(minutes=5),
        first_at=NOW - timedelta(minutes=5),
        journal="workflow",
        operation_ids=("a" * 32,),
        source="plex_sync",
    )
    failed = ActivityEntry(
        key="conversion:" + "b" * 32,
        kind="stopped",
        filters=("tools",),
        title="Conversion to FLAC stopped",
        detail="Paper Boats.wav · The file is open in another program",
        at=NOW - timedelta(minutes=45),
        first_at=NOW - timedelta(minutes=45),
        outcome="failed",
        journal="lossless_conversion",
        operation_ids=("b" * 32,),
        source="lossless_conversion",
    )
    return (plex, batch, renamed, restored, undone, failed, recycled)


def _overview(entries: tuple[ActivityEntry, ...]) -> HomeOverview:
    changes = tuple(entry.change for entry in entries if entry.change is not None)
    return HomeOverview(LibraryStatusCounts(500, 40, 20, NOW), changes, NOW, 0, activity=entries)


def test_each_kind_has_its_stripe_icon_and_chip() -> None:
    plex, batch, renamed, _restored, _undone, failed, recycled = _entries()
    assert [row_tone(entry) for entry in _entries()] == [
        "plex",
        "write",
        "write",
        "undo",
        "undo",
        "fail",
        "write",
    ]
    assert [row_shape(entry) for entry in _entries()] == [
        "plex",
        "tag",
        "rename",
        "undo",
        "tag",
        "swap",
        "bin",
    ]
    assert [chip_of(entry) for entry in _entries()] == [
        None,
        "writes",
        "writes",
        "writes",
        "undone",
        "writes",
        "removals",
    ]
    assert chip_counts(_entries()) == {"all": 7, "writes": 4, "removals": 1, "undone": 1}
    assert row_detail(batch).startswith("One reviewed batch · ")
    assert row_detail(batch).endswith(" · by you")
    assert row_detail(renamed).endswith("names only; tags unchanged")
    assert row_detail(recycled).endswith("removed to recoverable storage")
    assert "ratings and plays carried" not in recycled.detail
    assert " to " in row_detail(recycled)
    assert row_detail(plex).startswith("Low Tide Radio and 2 more albums refreshed · ")
    assert row_detail(failed).startswith("Paper Boats.wav · ")
    assert row_detail(failed).endswith("The file is open in another program")
    assert day_label(NOW) == "Today"
    assert day_label(NOW - timedelta(days=1)) == "Yesterday"


def test_try_again_only_on_home_for_deferred_rename(qtbot):
    home = _home(qtbot)
    op = "d" * 32
    waiting = ActivityEntry(
        key=f"file_waiting:{op}",
        kind="stopped",
        filters=("tools", "file_changes"),
        title="Interrupted Rename is waiting for storage",
        detail="Reconnect the drive.",
        journal="file_waiting",
        operation_ids=(op,),
        outcome="interrupted",
        at=NOW,
        first_at=NOW,
    )
    home.set_overview(_overview((waiting, *_entries())))
    asked = []
    home.file_retry_requested.connect(asked.append)
    row = next(row for row in home.change_rows() if row.entry == waiting)
    assert row.retry_button.text() == "Try again now"
    assert row.retry_button.accessibleName()
    assert all(r.retry_button is None for r in home.change_rows() if r is not row)
    row.retry_button.click()
    assert asked == [op]


def test_rows_sit_under_day_labels_with_counts_badges_and_chips(qtbot: Any) -> None:
    home = _home(qtbot, 1366, 1400)
    home.set_overview(_overview(_entries()))
    rows = home.change_rows()
    assert [row.title.text() for row in rows] == [
        "Plex synced",
        "Wrote 24 tracks",
        "Renamed 14 files",
        "Restored 1 track",
        "Wrote 1 track",
        "Conversion to FLAC stopped",
        "Recycled 6 duplicate copies",
    ]
    days = home.findChildren(QLabel, "homeActivityDay")
    assert [label.text() for label in days if label.isVisibleTo(home)][:1] == ["TODAY"]
    assert rows[0].property("first") is True and rows[1].property("first") is False
    assert rows[1].count.text() == "24" and rows[1].count.isVisibleTo(home)
    assert rows[0].count.isHidden()
    assert rows[4].state.text() == "Undone" and rows[5].state.text() == "Failed"
    assert rows[5].property("tone") == "fail"
    assert rows[1].verified.isVisibleTo(home) and not rows[3].verified.isVisibleTo(home)
    # No Undo until Activity says which rows its Undo can reverse.
    assert all(row.undo_button is None for row in rows)

    chips = home.findChild(QWidget, "homeActivityChips")
    assert chips is not None and chips.isVisibleTo(home)
    removals = chips.findChild(QPushButton, "homeActivityChip_removals")
    assert removals is not None and removals.text() == "Removals  1"
    removals.click()
    assert [row.title.text() for row in home.change_rows()] == ["Recycled 6 duplicate copies"]
    home.set_activity_chip("undone")
    assert [row.title.text() for row in home.change_rows()] == ["Wrote 1 track"]
    home.set_activity_chip("all")
    assert len(home.change_rows()) == 7


def test_undo_appears_where_activity_offers_it_and_goes_to_activitys_undo(
    qtbot: Any,
) -> None:
    home = _home(qtbot, 1366, 1400)
    entries = _entries()
    home.set_overview(_overview(entries))
    batch, recycled = entries[1], entries[6]
    offered = {batch.key, recycled.key, entries[4].key, entries[5].key}
    home.set_activity_undo_state(UndoState(lambda entry: entry.key in offered))
    rows = {row.entry.key: row for row in home.change_rows()}
    assert rows[batch.key].undo_button is not None
    assert rows[batch.key].undo_button.text() == "Undo all 24…"
    assert rows[batch.key].undo_button.property("kind") == "write"
    assert rows[recycled.key].undo_button.text() == "Undo all 6…"
    # Never on an undone or failed row, whatever the check says.
    assert rows[entries[4].key].undo_button is None
    assert rows[entries[5].key].undo_button is None
    assert rows[entries[0].key].undo_button is None

    asked: list[ActivityEntry] = []
    home.activity_undo_requested.connect(asked.append)
    rows[batch.key].undo_button.click()
    assert asked == [batch]

    home.set_activity_undo_state(UndoState(lambda entry: entry.key in offered, False, "Busy."))
    assert not rows[batch.key].undo_button.isEnabled()
    assert rows[batch.key].undo_button.toolTip() == "Busy."

    viewed: list[tuple[str, str]] = []
    home.change_requested.connect(lambda journal, op: viewed.append((journal, op)))
    rows[recycled.key].view_button.click()
    assert viewed == [("recovery", recycled.operation_ids[0])]


def test_a_batch_opens_to_its_changes_read_when_first_opened(qtbot: Any) -> None:
    home = _home(qtbot, 1366, 1400)
    entries = _entries()
    home.set_overview(_overview(entries))
    batch = entries[1]
    row = next(row for row in home.change_rows() if row.entry.key == batch.key)
    asked: list[ActivityEntry] = []
    home.activity_detail_requested.connect(asked.append)
    row.set_expanded(True)
    assert asked == [batch]
    assert row.expanded and row.property("open") is True
    reading = row.kids.findChild(QLabel, "homeActivityKidDetail")
    assert reading is not None and reading.text() == "Reading the changes…"

    tracks = tuple(
        ActivityTrack(
            f"Song {index} · Harbor Lights",
            "tags written",
            f"M:\\Music\\Harbor Lights\\{index:02}.mp3",
            (FieldChange("album", "Album", "Low Tide Radio", "Low Tide Radio (Deluxe)"),),
        )
        for index in range(24)
    )
    home.set_activity_detail(batch.key, ActivityDetail(batch.key, tracks, ()))
    kids = row.kids.findChildren(QWidget, "homeActivityKid")
    assert len(kids) == 3
    titles = [label.text() for label in row.kids.findChildren(QLabel, "homeActivityKidTitle")]
    assert titles[0] == "Song 0 · Harbor Lights"
    details = [
        label.text()
        for label in row.kids.findChildren(QLabel, "homeActivityKidDetail")
        if label.isVisibleTo(row)
    ]
    assert details[0] == "Album Low Tide Radio → Low Tide Radio (Deluxe)"
    more = row.kids.findChild(QPushButton, "homeActivityMoreButton")
    assert more is not None and more.text() == "+ 21 more · all 24 in Activity"

    # Read again (Home refreshed): the row stays open with its changes, asked once.
    home.set_overview(_overview(entries))
    again = next(row for row in home.change_rows() if row.entry.key == batch.key)
    assert again.expanded and asked == [batch]
    # A single change does not open.
    single = next(row for row in home.change_rows() if row.entry.key == entries[0].key)
    single.set_expanded(True)
    assert not single.expanded


def test_kid_words_name_what_the_write_replaced() -> None:
    track = ActivityTrack(
        "Winter Ferry · Harbor Lights",
        "",
        None,
        (
            FieldChange("title", "Title", "winter ferry", "Winter Ferry"),
            FieldChange("date", "Year", None, "2011"),
        ),
    )
    assert kid_words(track) == (
        "Winter Ferry · Harbor Lights",
        "Title winter ferry → Winter Ferry · Year added 2011",
    )


def test_interrupted_changes_come_first_and_open_activity(qtbot: Any) -> None:
    home = _home(qtbot, 1366, 1400)
    home.set_overview(_overview(_entries()))
    row = home.findChild(QWidget, "homeActivityInterrupted")
    assert row is not None and row.isHidden()
    home.set_interrupted(
        InterruptedSummary(
            1,
            "1 change was interrupted and needs your choice.",
            "“Winter Ferry.mp3” was in the middle of a tag or path change.",
            True,
            True,
        )
    )
    assert row.isVisibleTo(home)
    opened: list[bool] = []
    home.interrupted_requested.connect(lambda: opened.append(True))
    row.findChild(QPushButton, "homeActivityInterruptedButton").click()
    assert opened == [True]
    home.set_interrupted(None)
    assert row.isHidden()


def test_nothing_changed_yet_is_the_empty_state(qtbot: Any) -> None:
    home = _home(qtbot)
    assert home.changes_empty.text() == "Reading recent activity…"
    home.set_overview(_overview(()))
    assert home.changes_empty.text() == "Nothing changed yet."
    assert home.findChild(QWidget, "homeActivityChips").isHidden()


# The rows Home reads ---------------------------------------------------------------------


@pytest.fixture
def session_factory(tmp_path: Path) -> Any:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _conversion(
    journal: RepairJournal,
    entry: str,
    run: str,
    path: str,
    states: tuple[str, ...],
    *,
    leveling: bool,
    target: str,
) -> None:
    details: dict[str, Any] = {"target": target, "recovery_root": "R:\\Recovery"}
    if leveling:
        details["write_kind"] = "audio_leveling"
    events = [NewJournalEvent(entry, "STARTED", run, path, "Confirmed write started.", details)]
    events.extend(
        NewJournalEvent(entry, state, run, path, f"{state.capitalize()}.", None) for state in states
    )
    journal.append_many(tuple(events))


def test_leveling_conversions_and_plex_syncs_are_rows_of_their_own(session_factory: Any) -> None:
    journal = RepairJournal(session_factory, FORMAT_CONVERSION_SPEC)
    level_run, convert_run = "1" * 32, "2" * 32
    for index in range(3):
        path = f"M:\\Music\\Glasshouse\\{index:02} Track.flac"
        _conversion(
            journal,
            f"{index + 1:032x}",
            level_run,
            path,
            ("STAGED", "COMMITTED"),
            leveling=True,
            target=path,
        )
    _conversion(
        journal,
        "f" * 32,
        convert_run,
        "M:\\Music\\Paper Boats\\Paper Boats.wav",
        ("FAILED",),
        leveling=False,
        target="M:\\Music\\Paper Boats\\Paper Boats.flac",
    )
    WorkflowActivityEventStore(session_factory).append(
        operation_kind="plex_sync",
        event_type="COMPLETED",
        source_path="M:\\Music",
        message="Plex synced 3 albums after your Apply.",
        operation_id="c" * 32,
    )

    feed = read_home_activity(session_factory)
    by_title = {entry.title: entry for entry in feed.entries}
    leveled = by_title["Leveled 3 tracks"]
    assert leveled.count == 3 and leveled.source == "audio_leveling"
    assert leveled.detail.startswith("Glasshouse · by Audio leveling")
    assert row_shape(leveled) == "levels" and row_tone(leveled) == "write"
    stopped = by_title["Conversion to FLAC stopped"]
    assert stopped.outcome == "failed" and row_tone(stopped) == "fail"
    assert row_shape(stopped) == "swap"
    assert by_title["Plex synced"].kind == "plex"
    assert all(home_shows(entry) for entry in feed.entries)
    # Activity lists the leveling run too, so View finds its row there.
    assert any(entry.key == leveled.key for entry in read_activity(session_factory).entries)


def test_an_interrupted_leveling_run_is_a_stopped_row(session_factory: Any) -> None:
    journal = RepairJournal(session_factory, FORMAT_CONVERSION_SPEC)
    path = "M:\\Music\\Glasshouse\\01 Track.flac"
    _conversion(
        journal,
        "9" * 32,
        "3" * 32,
        path,
        ("STAGED", "RECOVERY_REQUIRED"),
        leveling=True,
        target=path,
    )
    (entry,) = read_home_activity(session_factory).entries
    assert entry.title == "Leveling was interrupted"
    assert entry.outcome == "interrupted" and entry.kind == "stopped"
    assert "waiting for recovery" in entry.detail


def test_home_leaves_decisions_scans_and_reads_out() -> None:
    entries = _entries()
    decision = ActivityEntry(
        key="decisions:x",
        kind="decision",
        filters=("decisions",),
        title="Approved 3 proposals",
        detail="",
        at=NOW,
        first_at=NOW,
    )
    scan = ActivityEntry(
        key="scan:y",
        kind="read",
        filters=("scans",),
        title="Scan finished",
        detail="",
        at=NOW,
        first_at=NOW,
        journal="scan",
    )
    assert all(home_shows(entry) for entry in entries)
    assert not home_shows(decision) and not home_shows(scan)
