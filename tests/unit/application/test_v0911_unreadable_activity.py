from datetime import UTC, datetime

import pytest
from tests import program_journals as made
from tests.program_journals import Factory
from tests.unit.application.test_v099_program_activity import library as library

from beatneat.application import activity_feed


def test_a_broken_repair_does_not_hide_its_neighbors_or_another_journal(
    library: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    made.kodi_clean(library)
    good = {"path": "Song.mp3", "created_at": datetime.now(UTC), "removed_bytes": 10}
    repairs = [
        dict(good, operation_id="a"),
        dict(good, operation_id="b", created_at="unreadable"),
        dict(good, operation_id="c"),
    ]
    monkeypatch.setattr(activity_feed, "_audio_repairs", lambda _session: repairs)
    rows = activity_feed.read_activity(library).entries
    assert {row.key for row in rows} >= {"audio_repair:a", "audio_repair:c"}
    assert any(row.source == "kodi_clean" for row in rows)
    (warning,) = [row for row in rows if "could not be read" in row.title]
    assert warning.outcome == "failed" and warning.undo_operation is None


def test_one_unreadable_server_result_does_not_hide_another(library: Factory) -> None:
    made.kodi_clean(library)
    made.follow_up(
        library,
        "kodi",
        {"kind": "clean", "device": "Other"},
        [
            ("PREVIEWED", {"confirmation_id": "d" * 64}),
            ("ENTRY_APPLIED", {"n": 0}),
            ("ENTRY_APPLIED", {"n": 1, "removed": "unreadable"}),
        ],
    )
    rows = activity_feed.read_activity(library).entries
    assert any("Kodi removed 3 songs" in row.detail for row in rows)
    assert sum("could not be read" in row.title for row in rows) == 1
