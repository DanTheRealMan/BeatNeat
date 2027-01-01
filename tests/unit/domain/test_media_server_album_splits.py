"""Album-tag discrepancies and server groupings are separate observations."""

from dataclasses import replace

import pytest

from beatneat.domain.album_details import MAX_ALBUM_DETAIL_SONGS
from beatneat.domain.media_server_album_splits import (
    AlbumSplitTrack,
    ServerAlbum,
    explain_album_split,
)
from beatneat.domain.release_identity import MusicBrainzIdentifiers

_RELEASE = "69576469-582e-4339-a831-78bf189e3301"
_EDITION = "1290ea69-35ce-4bf7-9714-bb2d7f2d880a"
_TAGS = {"album": ("Flood",), "album_artist": ("A", "B"), "date": ("2002",)}
_IDS = MusicBrainzIdentifiers(album_id=(_RELEASE,))
_FIRST = ServerAlbum("jellyfin", "studio/main", "first")
_SECOND = ServerAlbum("jellyfin", "studio/main", "second")


def test_local_editions_are_clues_not_proof_of_multiple_server_albums() -> None:
    other = {"album": ("Flood (Deluxe)",), "album_artist": ("B", "A"), "date": ("2024",)}
    tracks = [
        AlbumSplitTrack(7, _TAGS, _IDS),
        AlbumSplitTrack(4, other, MusicBrainzIdentifiers(album_id=(_EDITION,))),
        AlbumSplitTrack(2, _TAGS, _IDS),
    ]
    result = explain_album_split(tracks)
    assert result == explain_album_split(tracks[::-1])
    assert not result.multiple_server_albums
    assert result.server_groups == ()
    assert result.unobserved == (2, 4, 7)
    assert [field.name for field in result.fields if field.conflicting] == [
        "album",
        "album_artist",
        "date",
        "album_id",
    ]
    assert not any(field.matches_server_groups for field in result.fields)
    _, credits, _, releases = result.fields
    assert [(g.value, g.inventory_ids) for g in credits.groups] == [
        (("A", "B"), (2, 7)),
        (("B", "A"), (4,)),
    ]
    assert [g.value for g in releases.groups] == [(_RELEASE,), (_EDITION,)]


def test_missing_unreadable_and_conflicting_are_distinct() -> None:
    result = explain_album_split(
        [
            AlbumSplitTrack(1, _TAGS, _IDS),
            AlbumSplitTrack(2, {"album": (" ",)}, MusicBrainzIdentifiers()),
            AlbumSplitTrack(3, None, None),
        ]
    )
    for field in result.fields:
        assert field.missing == (2,)
        assert field.unreadable == (3,)
        assert not field.conflicting
        assert field.groups[0].inventory_ids == (1,)


def test_per_song_and_disc_differences_are_not_album_evidence() -> None:
    tracks = [
        AlbumSplitTrack(
            i,
            {**_TAGS, "artist": (name,), "disc_number": (str(i),), "title": (name,)},
            MusicBrainzIdentifiers(
                release_group_id=(key,), release_track_id=(key,), recording_id=(key,)
            ),
            group,
        )
        for i, name, key, group in [(1, "Solo", _RELEASE, _FIRST), (2, "Duo", _EDITION, _SECOND)]
    ]
    result = explain_album_split(tracks)
    assert result.multiple_server_albums
    assert not any(field.conflicting or field.matches_server_groups for field in result.fields)
    assert result.fields[-1].missing == (1, 2)


def test_only_the_field_that_partitions_the_same_songs_matches_the_server() -> None:
    one = ServerAlbum("navidrome", "home/1", "10")
    two = replace(one, album_id="11")
    later = {**_TAGS, "date": ("2020",)}
    edition = MusicBrainzIdentifiers(album_id=(_EDITION,))
    result = explain_album_split(
        [
            AlbumSplitTrack(1, later, _IDS, one),
            AlbumSplitTrack(2, _TAGS, edition, two),
            AlbumSplitTrack(3, _TAGS, _IDS, one),
            AlbumSplitTrack(4, later, edition, two),
        ]
    )
    assert result.multiple_server_albums
    assert result.unobserved == ()
    assert [(g.value, g.inventory_ids) for g in result.server_groups] == [
        (one, (1, 3)),
        (two, (2, 4)),
    ]
    assert [field.name for field in result.fields if field.conflicting] == ["date", "album_id"]
    assert [field.name for field in result.fields if field.matches_server_groups] == ["album_id"]


@pytest.mark.parametrize("other", [None, _FIRST, _SECOND])
def test_incomplete_server_observations_never_explain_the_partition(
    other: ServerAlbum | None,
) -> None:
    result = explain_album_split(
        [
            AlbumSplitTrack(1, _TAGS, _IDS, _FIRST),
            AlbumSplitTrack(2, _TAGS, MusicBrainzIdentifiers(album_id=(_EDITION,)), other),
            AlbumSplitTrack(3, _TAGS, _IDS),
        ]
    )
    assert result.multiple_server_albums == (other == _SECOND)
    assert result.unobserved == ((2, 3) if other is None else (3,))
    assert not any(field.matches_server_groups for field in result.fields)


@pytest.mark.parametrize("ids", [None, MusicBrainzIdentifiers()])
def test_unknown_release_is_not_a_second_release(ids: MusicBrainzIdentifiers | None) -> None:
    result = explain_album_split(
        [
            AlbumSplitTrack(1, _TAGS, _IDS, _FIRST),
            AlbumSplitTrack(2, _TAGS, ids, _SECOND),
        ]
    )
    assert not result.fields[-1].matches_server_groups


@pytest.mark.parametrize(
    "other",
    [replace(_SECOND, server="navidrome"), replace(_SECOND, scope="studio/other")],
)
def test_never_compare_album_keys_across_servers_or_libraries(other: ServerAlbum) -> None:
    with pytest.raises(ValueError):
        explain_album_split(
            [
                AlbumSplitTrack(1, _TAGS, _IDS, _FIRST),
                AlbumSplitTrack(2, _TAGS, _IDS, other),
            ]
        )


@pytest.mark.parametrize("scope, key", [("", "one"), ("home", "  "), ("home", "one ")])
def test_invalid_server_keys_cannot_create_a_split(scope: str, key: str) -> None:
    with pytest.raises(ValueError):
        ServerAlbum("jellyfin", scope, key)


@pytest.mark.parametrize("ids", [(), (1,), (1, 1), (1, 0), (1, 2**63), (2, True)])
def test_requires_distinct_inventory_songs(ids: tuple[int, ...]) -> None:
    with pytest.raises(ValueError):
        explain_album_split([AlbumSplitTrack(i, _TAGS, _IDS) for i in ids])


def test_preserve_the_full_selection_or_refuse_it() -> None:
    tracks = [AlbumSplitTrack(i + 1, _TAGS, _IDS, _FIRST) for i in range(MAX_ALBUM_DETAIL_SONGS)]
    result = explain_album_split(tracks)
    assert result.server_groups[0].inventory_ids == tuple(range(1, len(tracks) + 1))
    assert not result.multiple_server_albums
    assert not any(field.matches_server_groups for field in result.fields)
    with pytest.raises(ValueError):
        explain_album_split([*tracks, AlbumSplitTrack(len(tracks) + 1, _TAGS, _IDS, _SECOND)])


def test_only_unambiguous_release_ids_count_as_known_releases() -> None:
    result = explain_album_split(
        [
            AlbumSplitTrack(1, None, _IDS, _FIRST),
            AlbumSplitTrack(2, None, MusicBrainzIdentifiers(album_id=(_RELEASE.upper(),)), _SECOND),
            AlbumSplitTrack(3, None, MusicBrainzIdentifiers(album_id=("invalid",)), _SECOND),
            AlbumSplitTrack(4, None, MusicBrainzIdentifiers(album_id=(_RELEASE, _EDITION)), _FIRST),
        ]
    )
    releases = result.fields[-1]
    assert not releases.conflicting
    assert releases.groups[0].inventory_ids == (1, 2)
    assert releases.unreadable == (3, 4)
    assert not releases.matches_server_groups
