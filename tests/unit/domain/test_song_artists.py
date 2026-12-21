"""A separate artist list always describes an entire credited collaboration."""

from dataclasses import replace

import pytest

_A, _B, _C, _REC, _ALBUM = (f"00000000-0000-4000-8000-{n:012}" for n in range(5))


def test_song_artists_bind_order_old_values_and_approval() -> None:
    from beatneat.domain.song_artists import SongArtistPlan

    plan = SongArtistPlan(
        "ready",
        "id3v24",
        "A & B feat. C",
        (_A, _B),
        values=("A & B", "C"),
        recording_id=_REC,
        release_id=_ALBUM,
    )
    assert SongArtistPlan.from_document(plan.document()) == plan
    assert plan.changes() == {"song_artists": {"current": None, "planned": ["A & B", "C"]}}
    changed = replace(
        plan, previous=("A & B", "Guest"), previous_ids=(_A, _C), previous_decision="earlier"
    )
    assert SongArtistPlan.from_document(changed.document()) == changed
    assert changed.changes()["song_artists"]["current"] == ["A & B", "Guest"]
    cleared = replace(changed, values=(), status="cleared", artist_ids=(_A,), display="A & B")
    assert cleared.changes()["song_artists"]["planned"] is None
    assert SongArtistPlan.from_document(cleared.document()) == cleared
    older = replace(cleared, native="id3v23")
    assert SongArtistPlan.from_document(older.document()) == older
    assert older.reason == "The old list was removed. This file's tag version can't hold a new one."
    for change in (plan, changed):
        with pytest.raises(ValueError):
            SongArtistPlan.from_document({**change.document(), "native": "id3v23"})
    for invalid in (
        {"values": ["A"]},
        {"values": ["A", ""]},
        {"values": ["A", "B\x00C"]},
        {"values": ["A", "B; C"], "native": "id3v23"},
        {"values": ["A", "B"] * 17},
        {"artist_ids": [_A, _A]},
        {"artist_ids": [_A, "bad"]},
        {"artist_ids": [_A]},
        {"artist_ids": _A},
        {"recording_id": None},
        {"release_id": "?"},
        {"display": None},
        {"previous": ["A", "B"]},
        {"status": "present"},
        {"status": "cleared"},
        {"native": "unsupported"},
        {"extra": "field"},
    ):
        with pytest.raises(ValueError):
            SongArtistPlan.from_document({**plan.document(), **invalid})
    with pytest.raises(ValueError):
        replace(changed, previous_decision=None)
    with pytest.raises(ValueError):
        replace(changed, previous_ids=(_A, _B), previous=changed.values)
    assert not SongArtistPlan("present").changes()


def test_older_mp3s_can_explain_a_skip_without_permission_to_write():
    from beatneat.domain.song_artists import SongArtistPlan

    plan = SongArtistPlan("id3v23", "id3v23", existing=("Personal credit",))
    assert SongArtistPlan.from_document(plan.document()) == plan
    assert not plan.changes()
    assert plan.reason == (
        "This file's tag version can't hold a list that servers read. Nothing was added."
    )


def test_an_exact_approved_respelling_can_replace_only_the_proved_names():
    from beatneat.domain.song_artists import SongArtistPlan

    plan = SongArtistPlan(
        "ready",
        "id3v24",
        "New & Guest",
        (_A, _B),
        ("New", "Guest"),
        _REC,
        _ALBUM,
        previous=("Old", "Guest"),
        previous_ids=(_A, _B),
        previous_decision="prior",
    )
    assert SongArtistPlan.from_document(plan.document()) == plan
    with pytest.raises(ValueError):
        replace(plan, previous=plan.values)
    with pytest.raises(ValueError):
        replace(plan, status="cleared", values=())
