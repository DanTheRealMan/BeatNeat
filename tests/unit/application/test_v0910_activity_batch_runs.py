"""0.9.10: one Apply of Mood or of BPM and key is one row of Activity and of Home, counted whole.

A group without a run that reaches the limit of Activity's window says "at least".
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.unit.application.batch_runs import Library, batch_library, operations
from tests.unit.application.journal_copies import copy_write, record_run

from beatneat.application.activity_feed import (
    FILL_DETAIL_LIMIT,
    MAX_HEAD_LIMIT,
    read_activity_detail,
    review_group_members,
)


@pytest.fixture(params=["mood", "tempo_key"])
def library(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Library]:
    with batch_library(request.param, tmp_path) as opened:
        yield opened


def test_an_apply_is_one_row_with_one_undo_and_each_song_keeps_its_own(library: Library) -> None:
    first, second = library.write(*library.paths[:2]), library.write(library.paths[2])

    later, earlier = library.rows()
    assert (later.title, later.count) == (f"Wrote {library.tags} to 1 file", 1)
    assert (earlier.title, earlier.count) == (f"Wrote {library.tags} to 2 files", 2)
    assert (earlier.undo_operation, earlier.undo_operation_id) == (
        f"library.{library.tool}.batch.undo",
        first["run_id"],
    )
    assert later.undo_operation_id == second["run_id"]
    assert earlier.batch_undo_operation_id is None and not earlier.at_least
    detail = read_activity_detail(library.sessions, earlier)
    assert [(item.operation_id, item.undo_operation) for item in detail.undo_items] == [
        (operation, "review.undo") for operation in reversed(operations(first))
    ]
    assert len(detail.tracks) == 2 and detail.verified_steps == len(detail.steps)


def test_an_undone_song_and_an_undone_apply_are_counted(library: Library) -> None:
    run = library.write()
    library.service.undo_review_apply(operations(run)[1])
    back, written = library.rows()
    assert back.title == f"Restored {library.tags} in 1 file"
    assert (written.count, written.undo_count, written.outcome) == (3, 2, "done")
    assert "partly undone" in written.detail and "1 of 3 files restored" in written.detail
    assert [item.undone for item in read_activity_detail(library.sessions, written).undo_items] == [
        False,
        True,
        False,
    ]

    library.undo(run)
    (written,) = library.rows()
    assert (written.title, written.count) == (f"Wrote {library.tags} to 3 files", 3)
    assert (written.outcome, written.undo_operation) == ("undone", None)


def test_an_apply_larger_than_the_window_is_counted_whole(library: Library) -> None:
    before = library.write(library.paths[0])
    large = library.write(*library.paths[1:])
    at = datetime.now(UTC) + timedelta(seconds=5)
    copies = copy_write(library.sessions, operations(large)[0], 2 * MAX_HEAD_LIMIT, first=at)
    record_run(library.sessions, library.provider, copies, large["run_id"])

    row, older = library.rows()
    assert (row.title, row.count) == (f"Wrote {library.tags} to 2,002 files", 2002)
    assert row.undo_operation_id == large["run_id"] and not row.at_least
    detail = read_activity_detail(library.sessions, row)
    assert detail.track_count == 2002
    assert len(detail.tracks) == FILL_DETAIL_LIMIT
    from dataclasses import replace

    last = read_activity_detail(library.sessions, replace(row, detail_offset=2000))
    assert len(last.tracks) == 2
    assert last.track_count == 2002
    # The copies name one song: only its newest write can be taken back.
    assert [item.operation_id for item in detail.undo_items] == [copies[-1]]
    assert detail.verified_steps > len(detail.steps) > 0
    # The Apply before it lies outside the window and keeps its row and its Undo.
    assert (older.title, older.count) == (f"Wrote {library.tags} to 1 file", 1)
    assert older.undo_operation_id == before["run_id"]


def test_an_older_fill_without_a_run_says_at_least(library: Library) -> None:
    run = library.write(library.paths[0])
    library.without_runs()
    at = datetime.now(UTC) + timedelta(seconds=5)
    copies = copy_write(library.sessions, operations(run)[0], MAX_HEAD_LIMIT + 200, first=at)

    (row,) = library.rows()
    assert row.title == "Wrote at least 1,000 tracks"
    assert row.at_least and row.count == MAX_HEAD_LIMIT
    assert (
        "Undo takes back only these 1,000, the older ones are in All journal entries" in row.detail
    )
    # It reads like any long series of single Review writes. Its Undo takes exactly the listed
    # ones, also from Home.
    assert row.source == "review"
    assert row.batch_undo_operation_id is not None
    members = review_group_members(library.sessions, row.batch_undo_operation_id)
    assert list(members) == copies[-MAX_HEAD_LIMIT:]


def test_an_older_fill_that_is_partly_undone_names_one_number_everywhere(
    library: Library,
) -> None:
    run = library.write()
    library.without_runs()
    for back, title in enumerate(("Wrote 3 tracks", " · 1 already put back", " · 2 already")):
        if back:
            library.service.undo_review_apply(operations(run)[back - 1])
        # ``rows`` compares Home with Activity.
        (row,) = [entry for entry in library.rows() if entry.title.startswith("Wrote")]
        assert title in row.title and row.undo_count == 3 - back
        asked = library.service.invoke(
            "review.stopped_batch_undo.preview", {"operation_id": row.batch_undo_operation_id}
        )
        assert asked["file_count"] == 3 - back


def test_only_a_group_that_goes_on_says_at_least(library: Library) -> None:
    run = library.write(library.paths[0])
    library.without_runs()
    at = datetime.now(UTC) + timedelta(hours=1)
    copy_write(library.sessions, operations(run)[0], MAX_HEAD_LIMIT, first=at)
    (row,) = library.rows()
    assert (row.title, row.at_least) == ("Wrote 1,000 tracks", False)
    assert "All journal entries" not in row.detail

    # Two groups in the window: only the older one is cut.
    copy_write(library.sessions, operations(run)[0], 10, first=at + timedelta(hours=1))
    newest, older = library.rows()
    assert (newest.title, newest.at_least) == ("Wrote 10 tracks", False)
    assert (older.title, older.at_least) == ("Wrote at least 990 tracks", True)


def test_an_undo_larger_than_the_window_is_one_row_too(library: Library) -> None:
    run = library.write()
    library.undo(run)
    with library.sessions() as session:
        undo = session.scalar(
            text(
                "SELECT operation_id FROM file_transaction_events WHERE event_type = 'COMMITTED' "
                "AND transaction_kind = 'file_undo' ORDER BY sequence DESC LIMIT 1"
            )
        )
    assert undo is not None
    at = datetime.now(UTC) + timedelta(seconds=5)
    copies = copy_write(library.sessions, operations(run)[0], 1500, first=at)
    record_run(library.sessions, library.provider, copies, run["run_id"])
    # Stopped before the last 400 of them.
    later = at + timedelta(hours=1)
    copy_write(library.sessions, str(undo), 1100, first=later, undo_of=copies[400:])

    back, written = library.rows()
    assert (back.title, back.count) == (f"Restored {library.tags} in 1,103 files", 1103)
    assert (written.title, written.count) == (f"Wrote {library.tags} to 1,503 files", 1503)
    assert (written.outcome, written.undo_count) == ("done", 400)
    assert written.undo_operation_id == run["run_id"]
    assert "1,103 of 1,503 files restored" in written.detail
    detail = read_activity_detail(library.sessions, back)
    assert (detail.track_count, len(detail.tracks)) == (1103, MAX_HEAD_LIMIT)
    assert detail.verified_steps * MAX_HEAD_LIMIT == len(detail.steps) * 1103

    last = later + timedelta(hours=1)
    copy_write(library.sessions, str(undo), 400, first=last, undo_of=copies[:400])
    back, written = library.rows()
    assert back.count == 1503
    assert (written.outcome, written.undo_operation) == ("undone", None)
