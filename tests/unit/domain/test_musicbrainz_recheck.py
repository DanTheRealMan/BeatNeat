"""What changed on MusicBrainz since a track was matched (0.8.61): the comparison's rules."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from beatneat.domain.musicbrainz_recheck import (
    CurrentTags,
    MusicBrainzFacts,
    changes,
    compare,
    minimum_age,
)

_THEN = MusicBrainzFacts(
    title="Dont Stop",
    artist="Example Band",
    release_title="Example Album (Remastered)",
    release_group_title="Example Album",
    release_date="1990-05-01",
    first_release_date="1977-02-04",
)
_CURRENT = CurrentTags(title="Dont Stop", artist="Example Band", album="Example Album", date="1977")


def _fields(now: MusicBrainzFacts, current: CurrentTags = _CURRENT) -> dict[str, str]:
    return {change.field: change.proposed for change in changes(current, _THEN, now)}


def test_nothing_changed_proposes_nothing() -> None:
    assert changes(_CURRENT, _THEN, _THEN) == ()


def test_each_corrected_field_the_file_still_carries_is_proposed() -> None:
    now = MusicBrainzFacts(
        title="Don't Stop",
        artist="The Example Band",
        release_title="Example Album (Remastered)",
        release_group_title="Example Album!",
        release_date="1990-05-01",
        first_release_date="1976-12-01",
    )
    assert _fields(now) == {
        "title": "Don't Stop",
        "artist": "The Example Band",
        # The file carries the release group's title, so that is the one compared.
        "album": "Example Album!",
        # The file's year-only date stays a year.
        "date": "1976",
    }


def test_spacing_alone_is_no_change_but_a_correction_of_capitals_is() -> None:
    assert _fields(replace_facts(title="Dont  Stop", artist="Example  Band")) == {}
    assert _fields(replace_facts(title="DONT stop")) == {"title": "DONT stop"}
    # The file already carries MusicBrainz's new spelling: nothing to propose.
    carried = CurrentTags(title="DONT stop", artist="Example Band", album=None, date=None)
    assert _fields(replace_facts(title="DONT stop"), carried) == {}


def test_a_value_offered_before_is_not_offered_again() -> None:
    now = replace_facts(title="Don't Stop")
    comparison = compare(_CURRENT, _THEN, now, {"title": "Don't Stop"})
    assert comparison.changes == ()
    assert [change.proposed for change in comparison.offered_before] == ["Don't Stop"]
    # The difference stays open: the next check still compares with the old value.
    assert comparison.baseline(_THEN, now).title == "Dont Stop"
    newer = compare(_CURRENT, _THEN, replace_facts(title="Do Not Stop"), {"title": "Don't Stop"})
    assert [change.proposed for change in newer.changes] == ["Do Not Stop"]
    assert newer.offered({"title": "Don't Stop"}) == {"title": "Do Not Stop"}


def test_research_s_display_values_decide_before_the_raw_ones() -> None:
    then = replace(_THEN, album_display="Example Album", artist_display="Example Band")
    now = replace(
        replace_facts(release_title="Example Album (2025 Remaster)", artist="Example Band ft. X"),
        album_display="Example Album",
        artist_display="Example Band",
    )
    assert compare(_CURRENT, then, now).changes == ()


def test_a_field_the_file_no_longer_carries_is_never_proposed() -> None:
    edited = CurrentTags(title="My Own Title", artist="Example Band", album="Mine", date="2001")
    now = replace_facts(title="Don't Stop", release_group_title="Other", first_release_date="1976")
    assert _fields(now, edited) == {}


def test_a_release_no_longer_listed_changes_no_album_or_date() -> None:
    now = MusicBrainzFacts(
        title="Dont Stop",
        artist="Example Band",
        release_group_title="Another",
        first_release_date="1960",
        release_listed=False,
    )
    assert _fields(now) == {}


def test_a_full_date_follows_the_source_the_file_carries() -> None:
    current = CurrentTags(title="Dont Stop", artist="Example Band", album=None, date="1990-05-01")
    now = replace_facts(release_date="1990-05-02", first_release_date="1960-01-01")
    assert _fields(now, current) == {"date": "1990-05-02"}


def test_the_match_ages() -> None:
    assert minimum_age("every_match") is None
    assert minimum_age("90_days") == timedelta(days=90)
    with pytest.raises(ValueError, match="Unknown"):
        minimum_age("soon")


def replace_facts(**values: object) -> MusicBrainzFacts:
    fields = {
        "title": _THEN.title,
        "artist": _THEN.artist,
        "release_title": _THEN.release_title,
        "release_group_title": _THEN.release_group_title,
        "release_date": _THEN.release_date,
        "first_release_date": _THEN.first_release_date,
        "release_listed": True,
    }
    fields.update(values)
    return MusicBrainzFacts(**fields)  # type: ignore[arg-type]
