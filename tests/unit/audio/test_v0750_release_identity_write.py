"""0.7.50: every container writes the MusicBrainz identifiers the way release_identity reads them.

Each format starts with Picard's own keys for a compilation release (plus an AcoustID id and an
unrelated key), then a staged write sets another release's identifiers, removes the edition
fields and keeps everything it does not manage: the staged copy reads back exactly, the audio
payload is unchanged and every other key stays. A removal-only write and a write without a
MusicBrainz plan are checked too. Synthetic fixtures only.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import mutagen
import pytest
from mutagen.apev2 import APEv2
from mutagen.asf import ASF
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TXXX, UFID
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis

from beatneat.application.mutation_plan import (
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values, stage_id3_copy
from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.audio.release_identity import (
    FIELD_NAMES,
    TAG_SYSTEM_KEYS,
    field_of_key,
    musicbrainz_identifiers_from_tags,
    read_musicbrainz_identifiers,
    read_release_identifiers,
)
from beatneat.audio.synthetic_media import (
    write_ape,
    write_flac,
    write_mp2,
    write_ogg_vorbis,
    write_wma,
)
from beatneat.domain.release_identity import (
    FIELDS,
    MusicBrainzIdentifiers,
    MusicBrainzTags,
)

COMPILATION = "e440f006-1111-4222-8333-444444444444"
COMPILATION_GROUP = "8e0f3618-1111-4222-8333-444444444444"
ORIGINAL = "cc0dbeca-5555-4666-8777-888888888888"
ORIGINAL_GROUP = "aaaaaaaa-5555-4666-8777-888888888888"
RECORDING = "12345678-1234-4234-9234-123456789abc"
NEW_RECORDING = "22345678-1234-4234-9234-123456789abc"
RELEASE_TRACK = "537a8d88-7feb-304a-b7ee-c72110d8bcd3"
VARIOUS = "89ad4ac3-39f7-470e-963a-56509c546377"
ARTIST = "c3cceeed-3332-4cf0-8c4c-bbde425147b6"
GUEST = "d3cceeed-3332-4cf0-8c4c-bbde425147b6"
ACOUSTID = "3487396a-56a2-4c04-858c-d7d0bacae0ce"

PICARD_VALUES: dict[str, list[str]] = {
    "album_id": [COMPILATION],
    "release_group_id": [COMPILATION_GROUP],
    "release_track_id": [RELEASE_TRACK],
    "album_artist_ids": [VARIOUS],
    "artist_ids": [ARTIST],
    "recording_id": [RECORDING],
    "album_type": ["album", "compilation"],
    "album_status": ["official"],
    "release_country": ["US"],
    "barcode": ["602527514215"],
    "catalog_number": ["B0014885-02"],
    "asin": ["B0043JJ5EG"],
}
# A move to the artist's original album with a MusicBrainz release context.
MOVE = MusicBrainzTags(
    album_id=(ORIGINAL,),
    release_group_id=(ORIGINAL_GROUP,),
    release_track_id=(),
    album_artist_ids=(ARTIST,),
    artist_ids=(ARTIST, GUEST),
    recording_id=(NEW_RECORDING,),
    album_type=("album",),
    album_status=("official",),
    release_country=("GB",),
    barcode=(),
    catalog_number=(),
    asin=(),
)
# An album change without a MusicBrainz release: the former release's identifiers go.
REMOVE = MusicBrainzTags(
    album_id=(),
    release_group_id=(),
    release_track_id=(),
    album_artist_ids=(),
    disc_id=(),
    album_type=(),
    album_status=(),
    release_country=(),
    barcode=(),
    catalog_number=(),
    asin=(),
)


def _id3(path: Path) -> None:
    tags = ID3(path)
    for field, values in PICARD_VALUES.items():
        if field == "recording_id":
            tags.add(cast(Any, UFID)(owner="http://musicbrainz.org", data=values[0].encode()))
            continue
        description = TAG_SYSTEM_KEYS["id3"][field].removeprefix("TXXX:")
        tags.add(cast(Any, TXXX)(encoding=1, desc=description, text=values))
    tags.add(cast(Any, TXXX)(encoding=1, desc="Acoustid Id", text=[ACOUSTID]))
    tags.add(cast(Any, TXXX)(encoding=1, desc="UNRELATED", text=["kept"]))
    tags.save(path, v2_version=3)


def _mp3(tmp_path: Path) -> Path:
    path = write_mp2(
        tmp_path / "source.mp3",
        layer=3,
        tags={"title": "Song", "artist": "Artist", "album": "Compilation"},
    )
    _id3(path)
    return path


def _mp2(tmp_path: Path) -> Path:
    path = write_mp2(
        tmp_path / "source.mp2", tags={"title": "Song", "artist": "Artist", "album": "Compilation"}
    )
    _id3(path)
    return path


def _vorbis_comments() -> dict[str, list[str]]:
    # Picard writes Vorbis keys upper case; mutagen reads them lower case.
    comments = {
        TAG_SYSTEM_KEYS["vorbis"][field].lower(): values for field, values in PICARD_VALUES.items()
    }
    comments.update(
        {
            "title": ["Song"],
            "artist": ["Artist"],
            "album": ["Compilation"],
            "acoustid_id": [ACOUSTID],
            "unrelated": ["kept"],
        }
    )
    return comments


def _flac(tmp_path: Path) -> Path:
    return write_flac(tmp_path / "source.flac", comments=_vorbis_comments())


def _ogg(tmp_path: Path) -> Path:
    return write_ogg_vorbis(tmp_path / "source.ogg", comments=_vorbis_comments())


def _ape(tmp_path: Path) -> Path:
    # Picard's APEv2 spells most names in title case ("Musicbrainz_Albumid").
    tags = {
        TAG_SYSTEM_KEYS["apev2"][field].title(): "\x00".join(values)
        for field, values in PICARD_VALUES.items()
    }
    tags.update(
        {
            "Title": "Song",
            "Artist": "Artist",
            "Album": "Compilation",
            "Acoustid_Id": ACOUSTID,
            "Unrelated": "kept",
        }
    )
    return write_ape(tmp_path / "source.ape", tags=tags)


def _wma(tmp_path: Path) -> Path:
    path = write_wma(
        tmp_path / "source.wma",
        tags={"Title": "Song", "Author": "Artist", "WM/AlbumTitle": "Compilation"},
    )
    audio = ASF(path)
    for field, values in PICARD_VALUES.items():
        audio.tags[TAG_SYSTEM_KEYS["asf"][field]] = list(values)
    audio.tags["Acoustid/Id"] = [ACOUSTID]
    audio.tags["Unrelated"] = ["kept"]
    audio.save()
    return path


def _m4a(tmp_path: Path) -> Path:
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.skip("ffmpeg is required for the synthetic M4A fixture")
    path = tmp_path / "source.m4a"
    subprocess.run(  # nosec B603
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-metadata",
            "title=Song",
            "-metadata",
            "artist=Artist",
            "-metadata",
            "album=Compilation",
            str(path),
        ],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    audio = MP4(path)
    for field, values in PICARD_VALUES.items():
        audio.tags[TAG_SYSTEM_KEYS["mp4"][field]] = [value.encode() for value in values]
    audio.tags["----:com.apple.iTunes:Acoustid Id"] = [ACOUSTID.encode()]
    audio.tags["----:com.apple.iTunes:UNRELATED"] = [b"kept"]
    audio.save()
    return path


FIXTURES: dict[str, Callable[[Path], Path]] = {
    "mp3": _mp3,
    "mp2": _mp2,
    "flac": _flac,
    "ogg": _ogg,
    "ape": _ape,
    "wma": _wma,
    "m4a": _m4a,
}


def _tags(path: Path) -> Any:
    loaders: dict[str, Callable[[Path], Any]] = {
        ".mp3": lambda value: ID3(value),
        ".mp2": lambda value: ID3(value),
        ".flac": lambda value: FLAC(value).tags,
        ".ogg": lambda value: OggVorbis(value).tags,
        ".ape": lambda value: APEv2(value),
        ".wma": lambda value: ASF(value).tags,
        ".m4a": lambda value: MP4(value).tags,
    }
    for suffix, loader in loaders.items():
        if path.name.endswith(suffix):
            return loader(path)
    return mutagen.File(path).tags  # type: ignore[attr-defined]


def _unmanaged(path: Path) -> dict[str, list[str]]:
    """Every key the MusicBrainz reader does not map to a field, with its values."""

    tags = _tags(path)
    keys = tags.keys() if callable(getattr(tags, "keys", None)) else [name for name, _ in tags]
    found: dict[str, list[str]] = {}
    for key in keys:
        name = str(key)
        if field_of_key(name) is not None or name.upper().startswith(("APIC", "COVR")):
            continue
        value = tags[key]
        items = value if isinstance(value, list) else getattr(value, "text", [value])
        found[name.casefold()] = sorted(str(getattr(item, "value", item)) for item in items)
    return found


def _values(path: Path, musicbrainz: MusicBrainzTags | None) -> ManagedID3Values:
    metadata = inspect_media(path).metadata
    return ManagedID3Values(
        title=metadata.title,
        artist="; ".join(metadata.artists) or None,
        album_artist=metadata.album_artist,
        album=metadata.album,
        track_number=metadata.track_number,
        track_total=metadata.track_total,
        disc_number=metadata.disc_number,
        disc_total=metadata.disc_total,
        date=metadata.date,
        genre=metadata.genre,
        musicbrainz=musicbrainz,
    )


@pytest.mark.parametrize("media_format", sorted(FIXTURES))
def test_picard_keys_read_back_as_every_field(tmp_path: Path, media_format: str) -> None:
    source = FIXTURES[media_format](tmp_path)

    identifiers = read_musicbrainz_identifiers(source)

    assert identifiers is not None
    assert identifiers.document() == PICARD_VALUES
    assert read_release_identifiers(source).album_id == COMPILATION


@pytest.mark.parametrize("media_format", sorted(FIXTURES))
def test_a_move_writes_the_new_release_and_keeps_every_other_key(
    tmp_path: Path, media_format: str
) -> None:
    source = FIXTURES[media_format](tmp_path)
    staged = tmp_path / f".staged.stage{source.suffix}"
    unmanaged = _unmanaged(source)
    payload = media_audio_payload_digest(source)
    original = source.read_bytes()

    stage_id3_copy(source, staged, _values(source, MOVE))

    written = read_musicbrainz_identifiers(staged)
    assert written == MOVE.applied_to(MusicBrainzIdentifiers.from_values(PICARD_VALUES))
    assert written is not None
    assert written.release_track_id == () and written.barcode == () and written.asin == ()
    assert written.artist_ids == (ARTIST, GUEST)
    assert _unmanaged(staged) == unmanaged
    assert media_audio_payload_digest(staged) == payload
    assert source.read_bytes() == original


@pytest.mark.parametrize("media_format", sorted(FIXTURES))
def test_a_removal_drops_every_release_scoped_key_and_keeps_the_recording(
    tmp_path: Path, media_format: str
) -> None:
    source = FIXTURES[media_format](tmp_path)
    staged = tmp_path / f".removed.stage{source.suffix}"

    stage_id3_copy(source, staged, _values(source, REMOVE))

    written = read_musicbrainz_identifiers(staged)
    assert written == MusicBrainzIdentifiers(artist_ids=(ARTIST,), recording_id=(RECORDING,))
    remaining = {str(key).casefold() for key in _keys(_tags(staged))}
    for field in REMOVE.managed_fields():
        assert not remaining & FIELD_NAMES[field]


def _keys(tags: Any) -> list[str]:
    keys = tags.keys() if callable(getattr(tags, "keys", None)) else [name for name, _ in tags]
    names = []
    for key in keys:
        name = str(key)
        for prefix in ("TXXX:", "----:com.apple.iTunes:"):
            name = name.removeprefix(prefix)
        names.append(" ".join(name.split()))
    return names


@pytest.mark.parametrize("media_format", sorted(FIXTURES))
def test_a_write_without_a_plan_keeps_every_identifier(tmp_path: Path, media_format: str) -> None:
    source = FIXTURES[media_format](tmp_path)
    staged = tmp_path / f".kept.stage{source.suffix}"

    stage_id3_copy(source, staged, _values(source, None))

    identifiers = read_musicbrainz_identifiers(staged)
    assert identifiers is not None and identifiers.document() == PICARD_VALUES


def test_every_field_has_a_key_in_every_tag_system() -> None:
    for system, keys in TAG_SYSTEM_KEYS.items():
        assert set(keys) == set(FIELDS), system
        for field, key in keys.items():
            if system == "id3" and field == "recording_id":
                assert key == "UFID:http://musicbrainz.org"
                continue
            assert field_of_key(key) == field, (system, key)


def test_reading_is_tolerant_and_multi_values_split_like_picard() -> None:
    tags = {
        "TXXX:MusicBrainz Artist Id": [f"{ARTIST}/{GUEST}"],
        "TXXX:MusicBrainz Album Type": ["album/compilation"],
        "TXXX:MUSICBRAINZ_ALBUMID": [ORIGINAL.upper()],
        "TXXX:musicbrainz album release country": ["gb"],
        "TXXX:BARCODE": ["  0602527514215 "],
    }

    identifiers = musicbrainz_identifiers_from_tags(tags)

    assert identifiers.artist_ids == (ARTIST, GUEST)
    assert identifiers.album_type == ("album", "compilation")
    assert identifiers.album_id == (ORIGINAL,)
    assert identifiers.release_country == ("GB",)
    assert identifiers.barcode == ("0602527514215",)


def test_the_staged_copy_must_read_back_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _flac(tmp_path)
    staged = tmp_path / ".bad.stage.flac"
    import beatneat.audio.vorbis_comments as vorbis

    monkeypatch.setattr(vorbis, "apply_vorbis_musicbrainz", lambda _tags, _desired: None)

    with pytest.raises(ID3WriteError, match="MusicBrainz identifier verification"):
        stage_id3_copy(source, staged, _values(source, MOVE))
    assert not staged.exists()


def test_the_manifest_binds_the_managed_identifiers_and_keeps_older_identities(
    tmp_path: Path,
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    source = library / "song.mp3"
    source.write_bytes(b"x")
    identity = SourceIdentity(path=source, size_bytes=1, modified_time_ns=1, sha256_hex="a" * 64)
    from pathlib import PureWindowsPath

    def manifest(musicbrainz: MusicBrainzTags | None) -> Any:
        return build_mutation_manifest(
            decision_id="11111111-2222-4333-8444-555555555555",
            source=identity,
            managed_values=ManagedID3Values(
                title="Song",
                artist="Artist",
                album_artist="Artist",
                album="Album",
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                date=None,
                genre=None,
                musicbrainz=musicbrainz,
            ),
            library_root=library,
            target_relative_path=PureWindowsPath("song.mp3"),
            backup_root=tmp_path / "backups",
        )

    plain = manifest(None)
    managed = manifest(MOVE)
    document = serialize_mutation_manifest(managed)

    assert '"musicbrainz"' not in serialize_mutation_manifest(plain)
    assert managed.manifest_id != plain.manifest_id
    assert deserialize_mutation_manifest(document) == managed
    assert deserialize_mutation_manifest(serialize_mutation_manifest(plain)) == plain
    with pytest.raises(ValueError):
        deserialize_mutation_manifest(document.replace(ORIGINAL, "not-a-uuid"))
