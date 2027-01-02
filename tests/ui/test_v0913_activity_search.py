"""Activity names one matching song without ever changing the scope of Undo."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QStyleOptionButton
from tests.ui.test_v0859_polish_tour_empty import _callbacks

from beatneat.application import activity_feed as feed
from beatneat.application.activity_feed import ActivityDetail, ActivityEntry, ActivityTrack
from beatneat.application.home_overview import RecentChange
from beatneat.db.activity_repository import FileWriteFacts
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.activity_labels import entry_words
from beatneat.ui.activity_workspace import ActivityRow, ActivityWorkspace, UndoState

NOW = datetime.now(UTC)


def test_search_names_only_the_matching_member_and_undo_still_takes_all_281(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "batch.sqlite3")
    factory = create_session_factory(engine)
    batch = "b" * 32
    change = RecentChange("batch", False, "bulk", (batch,), 281, 0, NOW, NOW)
    facts = {}
    for i in range(281):
        title = "Copper Rain" if i == 280 else f"Low Harbour {i}"
        path = f"Songs/{i} {title}.flac"
        op = f"{i:032x}"
        facts[op] = FileWriteFacts(op, path, path, None, title, "Duo", "Hill")
    data = feed._Collected(
        {},
        {batch: NOW},
        (batch,),
        {batch: tuple(facts)},
        facts,
        {batch: "review"},
        (change,),
        {"bulk": batch},
        {},
        (),
        (),
        complete={batch},
        pathed={batch},
    )
    monkeypatch.setattr(feed, "_collect", lambda *_a, **_kw: data)
    try:
        (whole,) = feed.read_activity(factory).entries
        (hit,) = feed.read_activity(factory, query="rAiN copper").entries
        title, detail = entry_words(hit)
        assert title == "Changed Copper Rain and 280 more songs"
        assert "280 Copper Rain.flac · part of 281 files · From Review" in detail
        assert "Harbour" not in title + detail
        asked = []
        row = ActivityRow(hit, replace(_callbacks(), undo=asked.append), UndoState(lambda _: True))
        qtbot.addWidget(row)
        assert row.action_button and row.action_button.text() == "Undo all 281…"
        assert "281" in row.action_button.accessibleName()
        row.action_button.click()
        (undo,) = asked
        assert undo.undo_targets == whole.undo_targets == 281
        assert undo.undo_operation_id == whole.undo_operation_id == batch
        assert undo.operation_ids == whole.operation_ids == (batch,)
        # The row matches across two different songs. Neither is the song requested.
        (mixed,) = feed.read_activity(factory, query="Harbour Copper").entries
        assert all(word not in " ".join(entry_words(mixed)) for word in ("Harbour", "Copper"))
    finally:
        engine.dispose()


def test_restore_follows_only_its_parent_even_after_the_same_path_was_removed_twice(
    qtbot: Any, tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "copies.sqlite3")
    factory = create_session_factory(engine)
    store = DuplicateRecoveryEventStore(factory)
    try:
        for op, batch, name in (
            (1, 10, "Rain"),
            (2, 10, "Sun"),
            (3, 11, "Rain"),
            (4, 11, "Cloud"),
            (5, 11, "Dawn"),
            (6, 0, "Rain"),
        ):
            for event in ("STARTED", "COMPLETED"):
                store.append(
                    operation_id=f"{op:032x}",
                    transaction_kind="duplicate_remove" if batch else "duplicate_restore",
                    event_type=event,
                    source_path=tmp_path / f"{name}.mp3",
                    message="Saved",
                    details={
                        "batch_operation_id": f"{batch:032x}",
                        "duplicate_removed_song": [name, "Duo", "Hill"],
                        "duplicate_kept_path": str(tmp_path / f"Kept{op}.mp3"),
                        "destination": "managed_recovery",
                    }
                    if batch
                    else {"parent_operation_id": f"{3:032x}"},
                )
        entries = feed.read_activity(factory).entries
        restore, removal, earlier = entries
        assert restore.change and restore.change.is_undo
        assert removal.count == 3 and earlier.count == 2
        assert removal.undo_count == 2
        clicked = []
        callbacks = replace(_callbacks(), show_related=clicked.append)
        rows = [ActivityRow(e, callbacks, UndoState(lambda _: True)) for e in entries]
        for row in rows:
            qtbot.addWidget(row)
        assert not rows[2].findChildren(QPushButton, "activityRelated")
        for row, caption in zip(rows[:2], ("Show the removal", "Show the restore"), strict=True):
            button = row.findChild(QPushButton, "activityRelated")
            assert button and caption in button.text()
            button.click()
        assert clicked == [f"{3:032x}", f"{6:032x}"]
        assert rows[1].action_button.text() == "Undo the other 2…"
        assert "already put back" in rows[1].detail_label.text()
        assert rows[0].title_label.text() == "Restored 1 duplicate copy"
        assert "3 copies removed" in rows[0].detail_label.text()
        rows[0].set_expanded(True)
        rows[0].set_detail(feed.read_activity_detail(factory, restore))
        contents = " ".join(label.text() for label in rows[0].details.findChildren(QLabel))
        assert "Put back" in contents and "Kept3.mp3" in contents
        assert "Kept1.mp3" not in contents and "Kept4.mp3" not in contents
        assert "checked" in contents.casefold()
        (other,) = feed.read_activity(factory, query="Cloud.mp3").entries
        other_row = ActivityRow(other, callbacks, UndoState(lambda _: True))
        qtbot.addWidget(other_row)
        assert not other_row.findChildren(QPushButton, "activityRelated")
        assert "Removed 1 copy of Cloud" in entry_words(other)[0]
        assert "part of 3 files" in entry_words(other)[1]
        (kept,) = feed.read_activity(factory, query="Kept4.mp3").entries
        assert entry_words(kept)[0] == "Kept Kept4.mp3"
    finally:
        engine.dispose()


def test_multiple_restores_never_default_to_a_different_copy(qtbot: Any) -> None:
    first = ActivityTrack("Lake", "", "Songs/Lake.flac", operation="first")
    second = replace(first, operation="second", path="More/Lake.flac")
    change = RecentChange(
        "duplicate_removal", False, "recovery", ("first", "second", "third"), 3, 0, NOW, NOW
    )
    group = replace(
        feed.entry_for_change(change),
        tracks=(first, second),
        links=(
            feed.ActivityLink("newer", NOW, ("second",)),
            feed.ActivityLink("older", NOW, ("first",)),
        ),
    )
    asked = []
    callbacks = replace(_callbacks(), show_related=asked.append)
    row = ActivityRow(group, callbacks, UndoState(lambda _: False))
    qtbot.addWidget(row)
    assert not row.findChildren(QPushButton, "activityRelated")
    row.set_expanded(True)
    for button in row.details.findChildren(QPushButton, "activityRelated"):
        button.click()
    assert asked == ["older", "newer"]
    filtered = ActivityRow(
        replace(group, match=first, matched_query="Songs"), callbacks, UndoState(lambda _: False)
    )
    qtbot.addWidget(filtered)
    filtered.findChild(QPushButton, "activityRelated").click()
    assert asked[-1] == "older"


def test_full_auto_and_its_warning_keep_their_scope(qtbot: Any) -> None:
    track = ActivityTrack("Copper Rain", "", "Album/01 Copper Rain.flac")
    entry = ActivityEntry(
        "workflow:run",
        "write",
        (),
        "Full Auto completed",
        "36 files tagged",
        NOW,
        NOW,
        journal="workflow",
        source="full_auto",
        writes_files=True,
        count=36,
        match=track,
        matched_query="Copper Rain",
        folded_file_operations=("a",),
        description=feed.WorkflowDescription("COMPLETED", "", False, written=36),
    )
    assert entry_words(entry) == (
        "Changed Copper Rain and 35 more songs",
        "01 Copper Rain.flac · part of 36 files · From Full Auto",
    )
    failed = replace(entry, outcome="failed", detail="A copy could not be saved")
    row = ActivityRow(failed, _callbacks(), UndoState(lambda _: False))
    qtbot.addWidget(row)
    assert failed.detail in row.accessibleName()
    assert "Files verified" not in row.accessibleName()


def test_cover_and_warning_are_named_and_have_distinct_symbols(qtbot: Any) -> None:
    entry = ActivityEntry(
        "artwork:a",
        "write",
        (),
        "Embedded a cover",
        "",
        NOW,
        NOW,
        journal="artwork",
        writes_files=True,
    )
    cover = ActivityRow(entry, _callbacks(), UndoState(lambda _: False))
    qtbot.addWidget(cover)
    assert cover.glyph.property("glyphShape") == "artwork"
    paused = ActivityRow(
        replace(
            entry,
            kind="stopped",
            journal="workflow",
            outcome="stopped",
            title="Full Auto paused",
            detail="Too little space for a copy",
        ),
        _callbacks(),
        UndoState(lambda _: False),
    )
    qtbot.addWidget(paused)
    assert paused.glyph.accessibleName() in paused.accessibleName()


def test_journal_arrow_does_not_depend_on_a_font_character(qtbot: Any) -> None:
    entry = ActivityEntry("file:x", "write", (), "Changed Rain", "", NOW, NOW, journal="file")
    row = ActivityRow(entry, _callbacks(), UndoState(lambda _: False))
    qtbot.addWidget(row)
    for checked in (False, True):
        row.journal_button.setChecked(checked)
        option = QStyleOptionButton()
        row.journal_button.initStyleOption(option)
        assert not option.icon.isNull()
        assert option.text == row.journal_button.text()[2:]
        # QPushButton measures its own icon separately from the paint option.
        assert not row.journal_button.icon().isNull()


def test_paused_full_auto_keeps_the_warning_distinct_from_a_failure(qtbot: Any) -> None:
    entry = ActivityEntry(
        "run:a", "stopped", (), "Paused", "", NOW, NOW, source="full_auto", outcome="stopped"
    )
    paused = ActivityRow(entry, _callbacks(), UndoState(lambda _: False))
    failed = ActivityRow(replace(entry, outcome="failed"), _callbacks(), UndoState(lambda _: False))
    qtbot.addWidget(paused)
    qtbot.addWidget(failed)
    assert paused.glyph.property("glyphShape") == "paused"
    assert failed.glyph.property("glyphShape") == "warning"
    assert paused.glyph.accessibleName() in paused.accessibleName()


def test_jump_to_an_operation_uses_the_existing_incremental_render(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import activity_workspace

    monkeypatch.setattr(activity_workspace, "RENDER_BUDGET_MS", 0)
    page = ActivityWorkspace(QLabel(), _callbacks())
    qtbot.addWidget(page)
    page.incremental = True
    rows = [
        ActivityEntry(
            str(i),
            "duplicates",
            ("duplicates",),
            "Removed a copy",
            "",
            NOW,
            NOW,
            journal="recovery",
            operation_ids=(str(i),),
        )
        for i in range(12)
    ]
    page.set_feed(rows, NOW, total_rows=len(rows))
    assert page.focus_operation("11")
    assert page.rendering() and len(page.rows()) < len(rows)
    qtbot.waitUntil(lambda: not page.rendering())
    assert page.row("11").expanded
    assert not page.row("1").expanded


def test_warning_and_distinct_long_names_are_readable_in_activity(qtbot: Any) -> None:
    workspace = ActivityWorkspace(QLabel(), _callbacks())
    qtbot.addWidget(workspace)
    entry = ActivityEntry(
        "file:b",
        "stopped",
        ("everything",),
        "Full Auto paused",
        "Too little space for a copy",
        NOW,
        NOW,
        outcome="stopped",
        journal="file",
    )
    workspace.resize(770, 600)
    workspace.set_feed([entry], NOW)
    workspace.show()
    row = workspace.row(entry.key)
    assert row is not None
    row.set_expanded(True)
    paths = [f"Songs/{'Long' * 45} ({i}).flac" for i in (1, 2)]
    row.set_detail(
        ActivityDetail(entry.key, tuple(ActivityTrack("Rain", "", p) for p in paths), ())
    )
    assert workspace.findChild(QLabel, "activityDayHeading").property("typeStyle") == "heading"
    assert row.detail_label.property("typeStyle") == "body"
    assert "Full Auto paused" in row.accessibleName() and entry.detail in row.accessibleName()
    labels = row.findChildren(QLabel, "activityTrack")
    for path in paths:
        label = next(label for label in labels if path in label.text())
        assert path in label.accessibleName()
        assert label.property("typeStyle") == "body"
        assert label.minimumSizeHint().width() < 600
