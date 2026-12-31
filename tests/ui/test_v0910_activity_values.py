"""The question uses the values this specific Apply recorded."""

from typing import Any

from tests.unit.application.test_v08x_activity_feed import applied as applied

from beatneat.application.activity_feed import read_activity
from beatneat.ui.apply_undo_question import apply_undo_question


def test_apply_undo_reads_the_values_in_reverse(applied: Any) -> None:
    service, song = applied
    try:
        (entry,) = read_activity(service.session_factory, activity_filter="file_changes").entries
        question = apply_undo_question(
            [(song, song)], factory=service.session_factory, operations=entry.operation_ids
        )
        title = next(row for row in question.rows if row.field == "Title")
        assert title.before == "Synthetic Verified Title"
        assert title.after == "Synthetic Source"
        assert song.name in title.track and title.before in title.track
    finally:
        service.close()
