"""The Garbled letters filter and a real preview use exactly the same saved facts."""

from dataclasses import replace

import pytest
from sqlalchemy import event
from tests.unit.automation.test_review_letters import _plan
from tests.unit.automation.test_review_letters import researched as researched

from beatneat.db.review_repository import IdentificationReviewRepository


def _queue(service):
    with service.session_factory() as session:
        return IdentificationReviewRepository(session).list_full_queue(processes=1)


@pytest.mark.parametrize(
    "researched",
    [
        "",
        "missing",
        "recording",
        "echo",
        "old",
        "fingerprint",
        "stale",
        "approved",
        "pending",
        "foreign",
        "malformed",
        "release",
        "ambiguous",
        "other_proposal",
    ],
    indirect=True,
)
def test_counted_songs_are_the_current_proven_repairs(researched):
    from beatneat.application.letter_filter import letter_bits

    service, path, _ = researched
    rows = _queue(service)
    try:
        plan = _plan(researched)
    except ValueError:
        plan = None
    with service.session_factory() as session:
        assert letter_bits(session, service._settings(), rows) == 0
    service.update_settings({"review_garbled_letters": True})
    path.unlink()
    with service.session_factory() as session:
        bits = letter_bits(session, service._settings(), rows)
    assert bits == (1 if rows and plan and rows[0].top_candidate_id == plan.candidate_id else 0)


def test_count_is_batched_and_never_repairs_a_different_queue_song(researched):
    from beatneat.application.letter_filter import letter_bits

    service, _, _ = researched
    service.update_settings({"review_garbled_letters": True})
    (row,) = _queue(service)
    others = [replace(row, top_candidate_id=f"not-{i}") for i in range(2000)]
    rows = [*others, row, replace(row, inventory_record_id=row.inventory_record_id + 1)]
    settings = service._settings()
    statements = []
    with service.session_factory() as session:
        event.listen(
            session.connection(), "before_cursor_execute", lambda *args: statements.append(args[2])
        )
        bits = letter_bits(session, settings, rows)
    assert bits == 1 << len(others)
    assert 1 <= len(statements) <= 8
    service.update_settings(
        {f"field_policy_{key}": "never_change" for key in ("title", "artist", "album")}
    )
    with service.session_factory() as session:
        assert letter_bits(session, service._settings(), [row]) == 0


def test_playlist_review_scope_cannot_expand_proven_repairs_to_kept_tracks(researched, monkeypatch):
    from types import SimpleNamespace

    from beatneat.application import playlist_review_scope as playlists
    from beatneat.domain.playlist_source_filters import PlaylistReviewScope

    service, _, selected = researched
    service.update_settings({"review_garbled_letters": True})
    kept = SimpleNamespace(inventory_record_id=selected["inventory_id"] + 1)
    monkeypatch.setattr(playlists, "read_kept_tracks", lambda _: [kept])
    with service.session_factory() as session:

        def tracks(state):
            return playlists.playlist_review_track_ids(
                session, PlaylistReviewScope(state=state, facets=("issue:letters",))
            )

        assert tracks("all") == {selected["inventory_id"]}
        assert tracks("kept") == set()
