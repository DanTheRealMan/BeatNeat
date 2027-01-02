"""0.7.41: WMA (ASF) read, write, artwork and integrity.

Synthetic fixtures only: the builder writes exact ASF header objects (file and stream properties,
content and extended content descriptions) around placeholder audio packets.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from mutagen.asf import ASF
from mutagen.asf._attrs import ASFByteArrayAttribute, ASFDWordAttribute

from beatneat.application.audio_integrity import inspect_audio_integrity
from beatneat.audio.asf_media import (
    asf_audio_payload_digest,
    audit_asf_structure,
    build_picture,
    parse_picture,
)
from beatneat.audio.formats import WMA, media_format_for_path
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import (
    inspect_media,
    media_audio_payload_digest,
    read_media_compilation_flag,
    read_media_embedded_front_cover,
)
from beatneat.audio.synthetic_media import asf_bytes, write_wma
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRecord, InventoryRepository

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_JPEG = b"\xff\xd8\xff\xe0" + b"old-cover" * 8
_WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8 " + b"\x00" * 16
_TAGS = {
    "Title": "Old Title",
    "Author": "Old Artist",
    "WM/AlbumArtist": "Old Album Artist",
    "WM/AlbumTitle": "Old Album",
    "WM/TrackNumber": "3",
    "TotalTracks": "12",
    "WM/PartOfSet": "1/2",
    "WM/Year": "1998-11",
    "WM/Genre": "Rock",
    "WM/Composer": "Old Composer",
    "WM/Publisher": "Old Label",
    "WM/IsCompilation": "1",
    "MusicBrainz/Track Id": "11111111-2222-4333-8444-555555555555",
    "WM/ARTISTS": "Old Artist",
}


def _values(**changes: object) -> ManagedID3Values:
    values: dict[str, object] = {
        "title": "New Title",
        "artist": "New Artist",
        "album_artist": "New Album Artist",
        "album": "New Album",
        "track_number": 4,
        "track_total": 11,
        "disc_number": 2,
        "disc_total": 2,
        "date": "2001-02-03",
        "genre": "Pop",
    }
    values.update(changes)
    return ManagedID3Values(**values)  # type: ignore[arg-type]


def _record(path: Path, database: Path) -> InventoryRecord:
    database.mkdir(parents=True, exist_ok=True)
    identity = path.stat()
    session_factory = create_session_factory(create_database(database / "inventory.sqlite3"))
    with session_factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    return record


def _with_picture(path: Path, *pictures: tuple[int, str, bytes]) -> Path:
    audio = ASF(path)
    audio.tags["WM/Picture"] = [
        ASFByteArrayAttribute(build_picture(kind, mime, "cover", data))
        for kind, mime, data in pictures
    ]
    audio.save()
    return path


def test_repeated_artist_values_are_read_once_in_first_seen_order() -> None:
    from mutagen.asf import ASFTags

    from beatneat.audio.asf_media import metadata_from_asf_tags

    tags = ASFTags()
    tags["Author"] = ["The Alders", " The Alders ", "Oak", "The Alders", "OAK"]
    assert metadata_from_asf_tags(tags).artists == ("The Alders", "Oak", "OAK")


def test_registry_maps_wma() -> None:
    assert media_format_for_path("Song.WMA") is WMA
    assert WMA.tag_system == "asf"


def test_wma_inspection_reads_attributes_cover_and_technical_details(tmp_path: Path) -> None:
    path = _with_picture(write_wma(tmp_path / "song.wma", tags=_TAGS), (3, "image/png", _PNG))

    result = inspect_media(path)

    assert result.status == "ok"
    metadata = result.metadata
    assert (metadata.title, metadata.artists, metadata.album_artist, metadata.album) == (
        "Old Title",
        ("Old Artist",),
        "Old Album Artist",
        "Old Album",
    )
    assert (metadata.track_number, metadata.track_total) == (3, 12)
    assert (metadata.disc_number, metadata.disc_total) == (1, 2)
    assert (metadata.date, metadata.year) == ("1998-11", 1998)
    assert (metadata.composer, metadata.publisher) == ("Old Composer", "Old Label")
    assert metadata.artwork_count == 1
    technical = result.technical
    assert technical.duration_seconds == pytest.approx(3.0)
    assert (technical.bitrate, technical.sample_rate, technical.channels) == (128_000, 44_100, 2)
    assert read_media_compilation_flag(path) is True
    cover = read_media_embedded_front_cover(path)
    assert cover is not None and cover.data == _PNG
    assert inspect_media(write_wma(tmp_path / "bare.wma")).status == "no_tags"


def test_wma_stage_writes_managed_attributes_and_keeps_the_rest_and_the_audio(
    tmp_path: Path,
) -> None:
    source = write_wma(tmp_path / "source.wma", tags=_TAGS)
    original = source.read_bytes()
    staged = tmp_path / "staged.wma"
    before = asf_audio_payload_digest(source)

    stage_id3_copy(source, staged, _values(producer="New Producer"))

    assert source.read_bytes() == original
    assert asf_audio_payload_digest(staged) == before
    assert media_audio_payload_digest(staged) == before
    tags = ASF(staged).tags
    assert [str(value) for value in tags["Title"]] == ["New Title"]
    assert [str(value) for value in tags["Author"]] == ["New Artist"]
    assert [str(value) for value in tags["WM/TrackNumber"]] == ["4"]
    assert [str(value) for value in tags["TotalTracks"]] == ["11"]
    assert [str(value) for value in tags["WM/PartOfSet"]] == ["2/2"]
    assert [str(value) for value in tags["WM/Year"]] == ["2001-02-03"]
    assert [str(value) for value in tags["WM/Producer"]] == ["New Producer"]
    assert [str(value) for value in tags["WM/Composer"]] == ["Old Composer"]
    assert [str(value) for value in tags["MusicBrainz/Track Id"]] == [
        "11111111-2222-4333-8444-555555555555"
    ]
    assert [str(value) for value in tags["WM/ARTISTS"]] == ["Old Artist"]


def test_wma_stage_keeps_a_numeric_track_attribute_and_the_legacy_zero_based_track(
    tmp_path: Path,
) -> None:
    source = write_wma(tmp_path / "source.wma", tags={"Title": "Song"})
    audio = ASF(source)
    audio.tags["WM/TrackNumber"] = [ASFDWordAttribute(3)]
    audio.tags["WM/Track"] = [ASFDWordAttribute(2)]
    audio.save()
    assert inspect_media(source).metadata.track_number == 3
    staged = tmp_path / "staged.wma"

    stage_id3_copy(source, staged, _values(track_total=None, disc_number=None, disc_total=None))

    tags = ASF(staged).tags
    assert [type(value) for value in tags["WM/TrackNumber"]] == [ASFDWordAttribute]
    assert [value.value for value in tags["WM/TrackNumber"]] == [4]
    assert [value.value for value in tags["WM/Track"]] == [3]
    assert "TotalTracks" not in tags and "WM/PartOfSet" not in tags


def test_wma_stage_refuses_mislabeled_bytes_and_a_video_only_file(tmp_path: Path) -> None:
    source = tmp_path / "mislabeled.wma"
    source.write_bytes(b"\xff\xfb\x90\x64" + b"mpeg" * 200)
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, tmp_path / "staged.wma", _values())
    assert not (tmp_path / "staged.wma").exists()
    video = write_wma(tmp_path / "video.wma", tags={"Title": "x"}, video=True)
    with pytest.raises(ID3WriteError):
        stage_id3_copy(video, tmp_path / "video-staged.wma", _values())


def test_wma_artwork_replacement_keeps_one_front_picture_and_the_back_cover(tmp_path: Path) -> None:
    large = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 300  # > 64 KB: metadata library object
    source = _with_picture(
        write_wma(tmp_path / "source.wma", tags={"Title": "Song"}),
        (3, "image/jpeg", _JPEG),
        (4, "image/jpeg", _JPEG),
    )
    staged = tmp_path / "staged.wma"
    before = asf_audio_payload_digest(source)

    stage_artwork_copy(source, staged, EmbeddedArtwork(large, "image/jpeg"))

    # 0.7.54: the front cover is replaced (first) and the back cover (type 4) is kept.
    assert inspect_media(staged).metadata.artwork_count == 2
    pictures = [parse_picture(value.value) for value in ASF(staged).tags["WM/Picture"]]
    assert [picture[0] for picture in pictures if picture is not None] == [3, 4]
    cover = read_media_embedded_front_cover(staged)
    assert cover is not None and cover.data == large and cover.mime_type == "image/jpeg"
    assert [str(value) for value in ASF(staged).tags["Title"]] == ["Song"]
    assert asf_audio_payload_digest(staged) == before
    with pytest.raises(ID3WriteError, match="JPEG or PNG"):
        stage_artwork_copy(source, tmp_path / "webp.wma", EmbeddedArtwork(_WEBP, "image/webp"))


def test_wm_picture_round_trip_and_malformed_values() -> None:
    blob = build_picture(3, "image/png", "Front cover", _PNG)
    assert parse_picture(blob) == (3, "image/png", "Front cover", _PNG)
    assert parse_picture(blob[:-1]) is None
    assert parse_picture(b"\x03") is None
    assert parse_picture("text") is None


def test_wma_payload_digest_ignores_tags_and_detects_audio_changes(tmp_path: Path) -> None:
    plain = write_wma(tmp_path / "plain.wma")
    tagged = write_wma(tmp_path / "tagged.wma", tags=_TAGS)
    assert asf_audio_payload_digest(plain) == asf_audio_payload_digest(tagged)
    data = bytearray(plain.read_bytes())
    data[-100] ^= 0x01
    changed = tmp_path / "changed.wma"
    changed.write_bytes(bytes(data))
    assert asf_audio_payload_digest(changed) != asf_audio_payload_digest(plain)


def test_wma_structure_audit(tmp_path: Path) -> None:
    healthy = write_wma(tmp_path / "ok.wma", tags={"Title": "x"})
    with healthy.open("rb") as handle:
        assert audit_asf_structure(handle, healthy.stat().st_size).findings == ()

    data = asf_bytes()
    cut = tmp_path / "cut.wma"
    cut.write_bytes(data[:-5000])
    with cut.open("rb") as handle:
        findings = audit_asf_structure(handle, len(data) - 5000).findings
    assert [item.code for item in findings] == ["asf_truncated"]

    video = write_wma(tmp_path / "video.wma", video=True)
    with video.open("rb") as handle:
        codes = [(item.code, item.severity) for item in audit_asf_structure(handle, 10**9).findings]
    assert ("asf_structure_invalid", "fail") in codes
    assert ("asf_contains_video", "attention") in codes

    drm = write_wma(tmp_path / "drm.wma", drm=True)
    with drm.open("rb") as handle:
        findings = audit_asf_structure(handle, drm.stat().st_size).findings
    assert [(item.code, item.severity) for item in findings] == [("asf_drm_protected", "attention")]

    foreign = tmp_path / "foreign.wma"
    foreign.write_bytes(b"RIFF" + b"\x00" * 300)
    with foreign.open("rb") as handle:
        assert [item.code for item in audit_asf_structure(handle, 304).findings] == [
            "asf_structure_invalid"
        ]


def test_integrity_audit_runs_the_wma_structure_check(tmp_path: Path) -> None:
    healthy = write_wma(tmp_path / "ok.wma", seconds=30.0, packets=200)
    result = inspect_audio_integrity(_record(healthy, tmp_path / "a"))
    assert result.state == "pass", result.findings

    cut = tmp_path / "cut.wma"
    cut.write_bytes(healthy.read_bytes()[:-50_000])
    result = inspect_audio_integrity(_record(cut, tmp_path / "b"))
    assert result.state == "fail"
    assert "asf_truncated" in [item.code for item in result.findings]


def test_wma_write_replaces_every_spelling_of_a_managed_attribute(tmp_path: Path) -> None:
    # ffmpeg writes a lower-case extended "title" next to the content description and reads it
    # first, so a stale spelling would keep the old title for those readers.
    source = write_wma(
        tmp_path / "ffmpeg-style.wma",
        tags={"Title": "Old Title", "title": "Old Title", "Author": "Old Artist"},
    )
    staged = tmp_path / "staged.wma"

    stage_id3_copy(source, staged, _values())

    names = {str(name) for name, _value in ASF(staged).tags}
    assert "title" not in names
    assert inspect_media(staged).metadata.title == "New Title"
