"""0.7.50: what a write does to a file's MusicBrainz release identity (pure rules)."""

from __future__ import annotations

import pytest

from beatneat.domain.release_identity import (
    EDITION_FIELDS,
    RELEASE_SCOPED,
    VARIOUS_ARTISTS_ID,
    MusicBrainzIdentifiers,
    MusicBrainzTags,
    ReleaseContext,
    album_artist_ids_from_credit,
    normalize_values,
    plan_release_identity,
)

COMPILATION = "e440f006-1111-4222-8333-444444444444"
COMPILATION_GROUP = "8e0f3618-1111-4222-8333-444444444444"
ORIGINAL = "cc0dbeca-5555-4666-8777-888888888888"
ORIGINAL_GROUP = "aaaaaaaa-5555-4666-8777-888888888888"
RECORDING = "12345678-1234-4234-9234-123456789abc"
OTHER_RECORDING = "22345678-1234-4234-9234-123456789abc"
ARTIST = "c3cceeed-3332-4cf0-8c4c-bbde425147b6"
TRACK = "537a8d88-7feb-304a-b7ee-c72110d8bcd3"

PICARD = MusicBrainzIdentifiers(
    album_id=(COMPILATION,),
    release_group_id=(COMPILATION_GROUP,),
    release_track_id=(TRACK,),
    album_artist_ids=(VARIOUS_ARTISTS_ID,),
    artist_ids=(ARTIST,),
    recording_id=(RECORDING,),
    album_type=("album", "compilation"),
    album_status=("official",),
    release_country=("US",),
    barcode=("602527514215",),
    catalog_number=("B0014885-02",),
    asin=("B0043JJ5EG",),
)
CONTEXT = ReleaseContext(
    release_id=ORIGINAL,
    release_group_id=ORIGINAL_GROUP,
    recording_id=RECORDING,
    artist_ids=(ARTIST,),
    album_artist_ids=(ARTIST,),
    album_type=("album",),
    album_status="official",
    release_country="GB",
)


def test_a_move_with_a_release_context_writes_that_release_and_drops_the_edition() -> None:
    plan = plan_release_identity(
        PICARD,
        context=CONTEXT,
        album_from_context=True,
        album_changed=True,
        artist_changed=False,
        album_artist_changed=True,
        written_artist_matches_context=True,
        written_album_artist="Sinéad O'Connor",
    )

    assert plan.rule == "release_context"
    assert plan.tags is not None
    assert plan.expected == MusicBrainzIdentifiers(
        album_id=(ORIGINAL,),
        release_group_id=(ORIGINAL_GROUP,),
        album_artist_ids=(ARTIST,),
        artist_ids=(ARTIST,),
        recording_id=(RECORDING,),
        album_type=("album",),
        album_status=("official",),
        release_country=("GB",),
    )
    # Unchanged fields are not managed (the manifest only binds what changes).
    assert set(plan.tags.managed_fields()) == {
        "album_id",
        "release_group_id",
        "album_artist_ids",
        "album_type",
        "release_country",
        *EDITION_FIELDS,
    } - {"disc_id"}
    changes = {change["field"]: change for change in plan.tags.changes(PICARD)}
    assert changes["barcode"]["action"] == "remove"
    assert changes["album_id"] == {
        "field": "album_id",
        "label": "MusicBrainz release (album) id",
        "from": [COMPILATION],
        "to": [ORIGINAL],
        "action": "set",
    }


def test_the_same_release_only_fills_in_what_is_missing() -> None:
    current = MusicBrainzIdentifiers(album_id=(ORIGINAL,), barcode=("123",))

    plan = plan_release_identity(
        current,
        context=CONTEXT,
        album_from_context=True,
        album_changed=False,
        artist_changed=False,
        album_artist_changed=False,
    )

    assert plan.rule == "same_release"
    assert plan.tags is not None
    assert plan.expected.barcode == ("123",)  # the edition is the same release's
    assert plan.expected.release_group_id == (ORIGINAL_GROUP,)


def test_an_album_change_without_a_release_removes_the_former_release() -> None:
    plan = plan_release_identity(
        PICARD,
        context=None,
        album_from_context=False,
        album_changed=True,
        artist_changed=False,
        album_artist_changed=True,
        written_album_artist="Bomb the Bass",
    )

    assert plan.rule == "album_changed"
    assert plan.expected == MusicBrainzIdentifiers(artist_ids=(ARTIST,), recording_id=(RECORDING,))
    assert plan.tags is not None
    assert set(plan.tags.managed_fields()) == (RELEASE_SCOPED - {"disc_id"})


def test_an_album_artist_identity_that_stays_keeps_its_ids_unless_it_was_various_artists() -> None:
    own = MusicBrainzIdentifiers(album_id=(COMPILATION,), album_artist_ids=(ARTIST,))

    kept = plan_release_identity(
        own,
        context=None,
        album_from_context=False,
        album_changed=True,
        artist_changed=False,
        album_artist_changed=False,
        written_album_artist="Sinéad O'Connor",
    )
    unknown = plan_release_identity(
        PICARD,
        context=None,
        album_from_context=False,
        album_changed=True,
        artist_changed=None,
        album_artist_changed=None,
        written_album_artist="Various Artists",
    )

    assert kept.expected.album_artist_ids == (ARTIST,)
    assert unknown.expected.album_artist_ids == (VARIOUS_ARTISTS_ID,)


def test_an_identity_only_write_leaves_the_release_alone() -> None:
    plan = plan_release_identity(
        PICARD,
        context=None,
        album_from_context=False,
        album_changed=False,
        artist_changed=False,
        album_artist_changed=False,
    )
    other_recording = plan_release_identity(
        PICARD,
        context=ReleaseContext(ORIGINAL, ORIGINAL_GROUP, recording_id=OTHER_RECORDING),
        album_from_context=False,
        album_changed=False,
        artist_changed=False,
        album_artist_changed=False,
    )

    assert plan.rule == "album_unchanged" and plan.tags is None
    assert other_recording.tags == MusicBrainzTags(recording_id=(OTHER_RECORDING,))


def test_artist_ids_follow_the_artist_credit() -> None:
    changed = plan_release_identity(
        PICARD,
        context=None,
        album_from_context=False,
        album_changed=False,
        artist_changed=True,
        album_artist_changed=False,
    )
    unknown = plan_release_identity(
        PICARD,
        context=None,
        album_from_context=False,
        album_changed=False,
        artist_changed=None,
        album_artist_changed=None,
    )

    assert changed.tags == MusicBrainzTags(artist_ids=())
    assert unknown.tags is None


def test_a_release_group_alone_replaces_another_release() -> None:
    plan = plan_release_identity(
        PICARD,
        context=ReleaseContext(release_id=None, release_group_id=ORIGINAL_GROUP),
        album_from_context=True,
        album_changed=True,
        artist_changed=False,
        album_artist_changed=False,
        written_album_artist="Sinéad O'Connor",
    )

    assert plan.expected.album_id == ()
    assert plan.expected.release_group_id == (ORIGINAL_GROUP,)
    assert plan.expected.album_type == ()  # the former release's type


def test_nothing_to_change_manages_nothing() -> None:
    current = MusicBrainzIdentifiers(
        album_id=(ORIGINAL,),
        release_group_id=(ORIGINAL_GROUP,),
        album_artist_ids=(ARTIST,),
        artist_ids=(ARTIST,),
        recording_id=(RECORDING,),
        album_type=("album",),
        album_status=("official",),
        release_country=("GB",),
    )

    plan = plan_release_identity(
        current,
        context=CONTEXT,
        album_from_context=True,
        album_changed=False,
        artist_changed=False,
        album_artist_changed=False,
        written_artist_matches_context=True,
    )

    assert plan.tags is None and plan.expected == current
    assert plan.document()["changes"] == []


def test_managed_values_validate_and_round_trip() -> None:
    tags = MusicBrainzTags(album_id=(ORIGINAL,), barcode=(), album_type=("album", "live"))

    assert MusicBrainzTags.from_document(tags.document()) == tags
    assert tags.applied_to(PICARD).barcode == ()
    assert tags.matches(tags.applied_to(PICARD))
    with pytest.raises(ValueError):
        MusicBrainzTags(album_id=("not-a-uuid",))
    with pytest.raises(ValueError):
        MusicBrainzTags(album_id=(ORIGINAL, COMPILATION))
    with pytest.raises(ValueError):
        MusicBrainzTags()
    with pytest.raises(ValueError):
        MusicBrainzTags(release_country=("United States",))
    with pytest.raises(ValueError):
        MusicBrainzTags.from_document({"unknown": []})


def test_values_normalize_like_the_reader() -> None:
    assert normalize_values("artist_ids", [f"{ARTIST}/{ORIGINAL.upper()}", "junk"]) == (
        ARTIST,
        ORIGINAL,
    )
    assert normalize_values("album_type", ["Album/Compilation", "album"]) == (
        "album",
        "compilation",
    )
    assert normalize_values("barcode", [" 0602 ", b"0602"]) == ("0602",)
    assert album_artist_ids_from_credit((ARTIST,), ["sineadoconnor"], "sineadoconnor") == (ARTIST,)
    assert album_artist_ids_from_credit((ARTIST, ORIGINAL), ["a"], "a") == ()


def test_research_values_a_tag_cannot_hold_are_left_unmanaged() -> None:
    from beatneat.application.release_identity import release_type

    plan = plan_release_identity(
        MusicBrainzIdentifiers(album_id=(ORIGINAL,), release_country=("US",)),
        context=ReleaseContext(
            release_id=ORIGINAL,
            release_group_id=ORIGINAL_GROUP,
            release_country="United States",
            album_type=("album", "Not A Token!"),
        ),
        album_from_context=True,
        album_changed=False,
        artist_changed=False,
        album_artist_changed=False,
    )

    assert plan.tags is not None
    assert plan.expected.release_country == ("US",)
    assert plan.expected.album_type == ("album",)
    assert release_type(
        {"primary_type": "Album", "secondary_types": ["Mixtape/Street", "Compilation"]}
    ) == ("album", "mixtape", "street", "compilation")
    assert release_type({"primary_type": None}) == ()
