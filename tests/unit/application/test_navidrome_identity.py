"""Only changes to a song's identity require a scan of its new location."""

from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "field",
    [
        "album_artist",
        "album",
        "disc_number",
        "track_number",
        "title",
        "date",
        "artist",
        "track_total",
        "genre",
        "composer",
        "lyrics",
        "initial_key",
        "bpm",
        "mood",
    ],
)
def test_only_a_change_of_song_identity_needs_the_move(
    field: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import navidrome_identity as identity
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.domain.release_identity import MusicBrainzIdentifiers
    from beatneat.domain.tag_editor import TagPatch

    current = {"album_artist": ("Band",), "track_number": ("1",)}
    monkeypatch.setattr(identity, "read_editable_tags", lambda *_a, **_kw: current)
    monkeypatch.setattr(
        identity, "read_musicbrainz_identifiers", lambda _p: MusicBrainzIdentifiers()
    )
    values = {field: ("2026" if field == "date" else "2",)}
    if field.startswith(("track_", "disc_")):
        prefix = field.split("_")[0]
        values.setdefault(prefix + "_number", ("1",))
        values.setdefault(prefix + "_total", ("3",))
    patch = TagPatch.from_mapping(values)
    tags = ManagedID3Values(
        None, None, None, None, None, None, None, None, None, None, tag_patch=patch
    )
    assert identity.changes_song_identity(tmp_path / "track.mp3", tags) == (
        field in {"album_artist", "album", "disc_number", "track_number", "title", "date"}
    )


@pytest.mark.parametrize("album,track", [(False, False), (True, False), (True, True)])
def test_navidrome_release_track_precedes_album_and_fallback_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, album: bool, track: bool
) -> None:
    from dataclasses import replace

    from beatneat.application import navidrome_identity as identity
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.domain.release_identity import MusicBrainzIdentifiers, MusicBrainzTags

    code = ("12345678-1234-4234-9234-1234567890ab",)
    old = MusicBrainzIdentifiers(
        album_id=code if album else (), release_track_id=code if track else ()
    )
    monkeypatch.setattr(identity, "read_editable_tags", lambda *_a, **_kw: {"album": ("First",)})
    monkeypatch.setattr(identity, "read_musicbrainz_identifiers", lambda _p: old)
    values = ManagedID3Values(None, None, None, "Second", None, None, None, None, None, None)
    path = tmp_path / "test.mp3"
    assert identity.changes_song_identity(path, values) == (not album)
    assert identity.changes_song_identity(path, replace(values, title="New")) == (not track)
    assert identity.changes_song_identity(
        path, replace(values, musicbrainz=MusicBrainzTags(release_track_id=() if track else code))
    )
    assert identity.changes_song_identity(
        path, replace(values, musicbrainz=MusicBrainzTags(album_id=() if album else code))
    ) == (not track)
