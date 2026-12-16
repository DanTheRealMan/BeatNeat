"""Which tag fields a write set, in names no media server owns (0.8.64, bus 0120, 0121)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.application.media_fields_set import (
    OTHER,
    document,
    fields_set_by,
    from_document,
)
from beatneat.audio.id3_writer import ExactCredits, ManagedID3Values
from beatneat.domain.musical_tag_values import MusicalTagValues
from beatneat.domain.tag_editor import TagPatch
from beatneat.domain.user_frames import UserFrame, UserFramePlan

CORE = {"title", "artist", "album_artist", "album", "track", "disc", "date", "genre"}


def _values(**changes: object) -> ManagedID3Values:
    base = ManagedID3Values(
        title="T",
        artist="A",
        album_artist="A",
        album="B",
        track_number=1,
        track_total=2,
        disc_number=1,
        disc_total=1,
        date="2026",
        genre="Rock",
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def test_a_full_write_sets_the_core_fields_even_when_it_removes_them() -> None:
    assert fields_set_by(_values()) == CORE
    assert fields_set_by(_values(genre=None, date=None)) == CORE


def test_named_credits_comment_and_others() -> None:
    assert fields_set_by(_values(composer="C", publisher="P")) == CORE | {"composer", "publisher"}
    assert fields_set_by(_values(remove_copied_v1_comment="old")) == CORE | {"comment"}
    assert fields_set_by(_values(producer="X")) == CORE | {OTHER}
    exact = ExactCredits(composer=("C",), id3v1_comment="hi")
    assert fields_set_by(_values(exact_credits=exact)) == CORE | {"composer", "comment"}


def test_user_frames_name_the_rating_and_play_count_they_carry() -> None:
    popm = UserFrame("id3:popm:no@email", "POPM:no@email", rating="196", play_count=3)
    assert fields_set_by(_values(user_frames=UserFramePlan("id3", (popm,)))) == CORE | {
        "rating",
        "play_count",
    }
    count = UserFrame("id3:pcnt", "PCNT", play_count=3)
    assert fields_set_by(_values(user_frames=UserFramePlan("id3", (count,)))) == CORE | {
        "play_count"
    }


def _scoped(**changes: object) -> ManagedID3Values:
    # A scoped write names only its title and artist, as labels.
    return _values(
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        **changes,
    )


def test_scoped_writes_set_only_their_own_fields() -> None:
    assert fields_set_by(_values(lyrics="la")) == {"lyrics"}
    patch = TagPatch.from_mapping({"genre": ("Jazz",), "mood": ("Calm",)})
    assert fields_set_by(_scoped(tag_patch=patch)) == {"genre", OTHER}
    musical = MusicalTagValues(bpm=120)
    assert fields_set_by(_scoped(musical_tags=musical)) == {OTHER}


def test_the_journal_form_round_trips_and_anything_else_is_unknown() -> None:
    assert from_document(document(CORE)) == frozenset(CORE)
    assert from_document(None) is None
    assert from_document({"version": 2, "fields": []}) is None
    assert from_document({"version": 1, "fields": ["nonsense"]}) is None
    with pytest.raises(ValueError):
        document({"nonsense"})
