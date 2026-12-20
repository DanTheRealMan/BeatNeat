"""0.8.62: Matroska and WebM audio tags, covers and verified writes by BeatNeat's own EBML
writer. Synthetic files built from bytes (audio/synthetic_media); no encoder, no network."""

from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.audio import ebml, matroska_media, tag_preservation
from beatneat.audio import matroska_layout as ml
from beatneat.audio.formats import (
    MATROSKA,
    SUPPORTED_MEDIA_SUFFIXES,
    WEBM,
    media_format_for_path,
)
from beatneat.audio.id3_writer import EmbeddedArtwork, ID3WriteError, ManagedID3Values
from beatneat.audio.media import (
    content_mismatch,
    inspect_media,
    media_audio_payload_digest,
    read_media_embedded_front_cover,
    sniff_container,
)
from beatneat.audio.synthetic_media import matroska_bytes, matroska_tag, write_matroska
from beatneat.audio.tag_editor import read_editable_tags
from beatneat.audio.unsupported_audio import UNSUPPORTED_AUDIO
from beatneat.domain.tag_editor import TagPatch


def _png(color: tuple[int, int, int]) -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (2, 2), color).save(buffer, format="PNG")
    return buffer.getvalue()


_PNG = _png((200, 30, 30))
_OLD_PNG = _png((30, 30, 200))


def _spec_tags() -> list[bytes]:
    return [
        matroska_tag(
            [("TITLE", "Old Album"), ("ARTIST", "Old Album Artist"), ("TOTAL_PARTS", "9")],
            level=50,
        ),
        matroska_tag(
            [
                ("TITLE", "Old Title"),
                ("TITLE", "Alter Titel", "ger", False),
                ("ARTIST", "Old Artist"),
                ("PART_NUMBER", "1"),
                ("MUSICBRAINZ_TRACKID", "11111111-2222-4333-8444-555555555555"),
                ("COMMENT", "kept"),
            ],
            level=30,
        ),
        matroska_tag([("ENCODER", "per-track encoder")], track_uid=0x1234_5678),
    ]


def _ffmpeg_tags() -> list[bytes]:
    return [
        matroska_tag(
            [
                ("ARTIST", "Flat Artist"),
                ("ALBUM", "Flat Album"),
                ("ALBUM_ARTIST", "Flat Album Artist"),
                ("PART_NUMBER", "3/10"),
                ("DISC", "1/2"),
                ("DATE", "2001"),
                ("GENRE", "Rock"),
                ("ENCODER", "Lavf63.16.100"),
            ]
        )
    ]


def _values(**changes: object) -> ManagedID3Values:
    base = ManagedID3Values(
        title="New Title",
        artist="New Artist",
        album_artist="New Album Artist",
        album="New Album",
        track_number=2,
        track_total=10,
        disc_number=1,
        disc_total=2,
        date="2026-05-04",
        genre="Jazz",
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def _cluster_starts(path: Path) -> list[int]:
    return [item.start for item in ml.iter_top_level(path) if item.id == ml.CLUSTER]


def _stage(source: Path, values: ManagedID3Values) -> Path:
    destination = source.with_name(f".{source.stem}.0123456789abcdef.stage{source.suffix}")
    matroska_media.stage_matroska_metadata_copy(source, destination, values)
    return destination


def _cues_and_seek_heads_agree(path: Path) -> None:
    with path.open("rb") as stream:
        layout = ml.read_layout(stream, path.stat().st_size)
        ml.require_indexes(layout, stream)


# -- the registry and the sniff -------------------------------------------------------------------


def test_matroska_and_webm_are_native_formats() -> None:
    assert {".mka", ".mkv", ".webm"} <= SUPPORTED_MEDIA_SUFFIXES
    assert ".mka" not in UNSUPPORTED_AUDIO
    assert media_format_for_path("a/Song.MKA") is MATROSKA
    assert media_format_for_path("Song.webm") is WEBM
    assert MATROSKA.tag_system == WEBM.tag_system == "matroska"
    assert WEBM.describe()["artwork_types"] == []
    assert MATROSKA.describe()["artwork_types"] == ["image/jpeg", "image/png"]


def test_the_sniff_names_matroska_and_webm_one_family(tmp_path: Path) -> None:
    webm = write_matroska(tmp_path / "a.webm", doc_type="webm")
    mka_named_webm = tmp_path / "b.webm"
    mka_named_webm.write_bytes(matroska_bytes())
    mp3 = tmp_path / "c.mp3"
    mp3.write_bytes(matroska_bytes())
    assert sniff_container(webm) == "matroska"
    assert content_mismatch(webm) is None
    assert content_mismatch(mka_named_webm) is None
    mismatch = content_mismatch(mp3)
    assert mismatch is not None
    assert mismatch.readable_as is MATROSKA
    assert mismatch.suggested_suffix == ".mka"


# -- reading --------------------------------------------------------------------------------------


def test_the_matroska_layout_reads_album_and_track_levels(tmp_path: Path) -> None:
    path = write_matroska(tmp_path / "song.mka", tags=_spec_tags(), title="Segment title")
    result = inspect_media(path)
    assert result.status == "ok"
    metadata = result.metadata
    assert (metadata.title, metadata.artists) == ("Old Title", ("Old Artist",))
    assert (metadata.album, metadata.album_artist) == ("Old Album", "Old Album Artist")
    assert (metadata.track_number, metadata.track_total) == (1, 9)
    assert result.technical.sample_rate == 8_000
    assert result.technical.channels == 1
    assert result.technical.duration_seconds == pytest.approx(1.0)
    assert matroska_media.tag_layout(matroska_media.read_file(path)) == "matroska"


def test_the_ffmpeg_layout_reads_flat_names_and_the_info_title(tmp_path: Path) -> None:
    path = write_matroska(
        tmp_path / "song.mka", tags=_ffmpeg_tags(), title="Flat Title", muxing_app="Lavf63.16.100"
    )
    file = matroska_media.read_file(path)
    assert matroska_media.tag_layout(file) == "ffmpeg"
    metadata = matroska_media.metadata_of(file)
    assert (metadata.title, metadata.artists) == ("Flat Title", ("Flat Artist",))
    assert (metadata.album, metadata.album_artist) == ("Flat Album", "Flat Album Artist")
    assert (metadata.track_number, metadata.track_total) == (3, 10)
    assert (metadata.disc_number, metadata.disc_total) == (1, 2)
    assert (metadata.date, metadata.genre) == ("2001", "Rock")


def test_taglib_totals_at_the_track_level(tmp_path: Path) -> None:
    path = write_matroska(
        tmp_path / "song.mka",
        tags=[
            matroska_tag(
                [("TITLE", "Album"), ("PART_NUMBER", "2"), ("TOTAL_PARTS", "3")], level=50
            ),
            matroska_tag([("PART_NUMBER", "4"), ("TOTAL_PARTS", "12")], level=30),
        ],
    )
    metadata = inspect_media(path).metadata
    assert (metadata.track_number, metadata.track_total) == (4, 12)
    assert (metadata.disc_number, metadata.disc_total) == (2, 3)


def test_the_tag_editor_reads_matroska_fields(tmp_path: Path) -> None:
    path = write_matroska(tmp_path / "song.mka", tags=_spec_tags())
    values = read_editable_tags(path)
    assert values["title"] == ("Old Title",)
    assert values["album"] == ("Old Album",)
    assert values["track_number"] == ("1",) and values["track_total"] == ("9",)
    assert "work" not in values  # unavailable for Matroska: the editor says so


# -- metadata writes ------------------------------------------------------------------------------


def test_a_write_without_padding_relayouts_and_keeps_everything_else(tmp_path: Path) -> None:
    source = write_matroska(
        tmp_path / "song.mka",
        tags=_spec_tags(),
        chapters=True,
        crc=True,
        attachments=[("cover.png", "image/png", _PNG), ("font.ttf", "font/ttf", b"\x00\x01")],
        unknown_element=True,
    )
    original = source.read_bytes()
    audio = media_audio_payload_digest(source)
    kept = ml.kept_digest(source)
    staged = _stage(source, _values())
    assert source.read_bytes() == original
    metadata = inspect_media(staged).metadata
    assert (metadata.title, metadata.artists, metadata.album) == (
        "New Title",
        ("New Artist",),
        "New Album",
    )
    assert (metadata.track_number, metadata.track_total) == (2, 10)
    assert (metadata.disc_number, metadata.disc_total) == (1, 2)
    assert (metadata.date, metadata.genre) == ("2026-05-04", "Jazz")
    assert media_audio_payload_digest(staged) == audio
    assert ml.kept_digest(staged) == kept
    _cues_and_seek_heads_agree(staged)
    names = matroska_media.matroska_tag_names(staged)
    assert names["COMMENT"] == ("kept",)
    assert names["MUSICBRAINZ_TRACKID"] == ("11111111-2222-4333-8444-555555555555",)
    assert names["ALBUM"] == ("New Album",)  # the FFmpeg name, on by default
    file = matroska_media.read_file(staged)
    translations = [item for tag in file.tags for item in tag.simple if not item.default]
    assert [(item.name, item.text) for item in translations] == [("TITLE", "Alter Titel")]
    assert any(tag.uids for tag in file.tags)  # the per-track Tag is kept
    assert [item.name for item in file.attachments] == ["cover.png", "font.ttf"]
    assert _cluster_starts(staged) != _cluster_starts(source)


def test_a_write_that_fits_the_padding_moves_no_cluster(tmp_path: Path) -> None:
    source = write_matroska(
        tmp_path / "song.mka", tags=_spec_tags(), void_after_tags=2048, crc=True, chapters=True
    )
    staged = _stage(source, _values())
    assert _cluster_starts(staged) == _cluster_starts(source)
    assert staged.stat().st_size == source.stat().st_size
    assert inspect_media(staged).metadata.title == "New Title"
    # Only the Tags element and the Void after it changed: every other byte is the source's.
    old, new = source.read_bytes(), staged.read_bytes()
    before = {item.id: item for item in ml.iter_top_level(source)}
    after = list(ml.iter_top_level(staged))
    tags = before[ml.TAGS]
    slot_end = next(
        item.start
        for item in ml.iter_top_level(source)
        if item.start > tags.start and item.id != ebml.VOID_ID
    )
    assert new[: tags.start] == old[: tags.start]
    assert new[slot_end:] == old[slot_end:]
    assert [item.id for item in after if item.start < tags.start] == [
        item.id for item in ml.iter_top_level(source) if item.start < tags.start
    ]
    changed = [item for item in after if tags.start <= item.start < slot_end]
    assert [item.id for item in changed] == [ml.TAGS, ebml.VOID_ID]
    assert changed[-1].end == slot_end


def test_a_relayout_leaves_padding_for_the_next_write(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "song.mka", tags=_spec_tags())
    first = _stage(source, _values())
    second = first.with_name("second.mka")
    first.rename(second)
    again = _stage(second, _values(title="A Longer New Title For The Second Write"))
    assert _cluster_starts(again) == _cluster_starts(second)


def test_a_file_without_tags_gets_explicit_level_tags(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "song.mka", void_after_seek_head=1024)
    staged = _stage(source, _values())
    file = matroska_media.read_file(staged)
    levels = [(tag.level, tag.explicit_level, tag.target_type) for tag in file.tags]
    assert levels == [(60, True, None), (50, True, None), (30, True, None)]
    assert matroska_media.tag_layout(file) == "matroska"
    assert _cluster_starts(staged) == _cluster_starts(source)  # it fit the SeekHead's Void
    _cues_and_seek_heads_agree(staged)
    with staged.open("rb") as stream:
        layout = ml.read_layout(stream, staged.stat().st_size)
        head = ml.read_element(stream, layout.all(ml.SEEK_HEAD)[0], ml.MAX_OTHER_BYTES)
    assert ml.TAGS in {target for target, _position in ml.seek_entries(head)}


def test_the_ffmpeg_layout_stays_flat(tmp_path: Path) -> None:
    source = write_matroska(
        tmp_path / "song.mka", tags=_ffmpeg_tags(), title="Flat Title", muxing_app="Lavf63.16.100"
    )
    staged = _stage(source, _values())
    file = matroska_media.read_file(staged)
    assert matroska_media.tag_layout(file) == "ffmpeg"
    assert file.info.title == "New Title"
    names = matroska_media.matroska_tag_names(staged)
    assert names["ALBUM"] == ("New Album",)
    assert names["PART_NUMBER"] == ("2/10",)
    assert names["DISC"] == ("1/2",)
    assert names["DATE"] == ("2026-05-04",)
    assert names["ENCODER"] == ("Lavf63.16.100",)
    assert "DATE_RELEASED" not in names
    assert all(not tag.explicit_level for tag in file.tags)


def test_the_disc_goes_where_ffmpeg_and_the_specification_read_it(tmp_path: Path) -> None:
    fresh = _stage(write_matroska(tmp_path / "fresh.mka"), _values())
    names = matroska_media.matroska_tag_names(fresh)
    # FFmpeg reads every PART_NUMBER as the track number: only the track's is written.
    assert names["PART_NUMBER"] == ("2",)
    assert names["DISC"] == ("1/2",)
    assert inspect_media(fresh).metadata.disc_number == 1
    spec = _stage(write_matroska(tmp_path / "spec.mka"), _values(matroska_ffmpeg_names=False))
    file = matroska_media.read_file(spec)
    levels = {(tag.level, item.name): item.text for tag in file.tags for item in tag.simple}
    assert levels[(50, "PART_NUMBER")] == "1"
    assert levels[(60, "TOTAL_PARTS")] == "2"
    assert "DISC" not in matroska_media.matroska_tag_names(spec)
    kept = write_matroska(
        tmp_path / "kept.mka",
        tags=[matroska_tag([("TITLE", "Album"), ("PART_NUMBER", "3")], level=50)],
    )
    file = matroska_media.read_file(_stage(kept, _values()))
    levels = {(tag.level, item.name): item.text for tag in file.tags for item in tag.simple}
    assert levels[(50, "PART_NUMBER")] == "1"  # the file's own place is kept in step


def test_the_default_write_holds_the_names_plex_reads(tmp_path: Path) -> None:
    """Plex Media Server 1.43.5's Plex Music scanner reads the album, album artist, year and disc
    only from the FFmpeg names, and every PART_NUMBER as the track number (checked on a test
    server): the setting's default keeps them, so a default write shows correctly in Plex."""

    from beatneat.application.mutation_plan import matroska_choices
    from beatneat.config import UserSettings

    source = write_matroska(tmp_path / "song.mka")
    choice = matroska_choices(source, UserSettings())
    assert choice == {"matroska_ffmpeg_names": True}
    staged = _stage(source, _values(**choice))
    file = matroska_media.read_file(staged)
    album = {item.name: item.text for tag in file.tags if tag.level == 50 for item in tag.simple}
    track = {item.name: item.text for tag in file.tags if tag.level == 30 for item in tag.simple}
    assert album["ALBUM"] == album["TITLE"] == "New Album"
    assert album["ALBUM_ARTIST"] == "New Album Artist"
    assert album["DATE"] == "2026-05-04"
    assert album["DISC"] == "1/2"
    assert "PART_NUMBER" not in album  # Plex would read it as the track number
    assert track["PART_NUMBER"] == "2" and track["TITLE"] == "New Title"
    assert track["ARTIST"] == "New Artist"


def test_matroska_names_only_removes_the_ffmpeg_names(tmp_path: Path) -> None:
    source = write_matroska(
        tmp_path / "song.mka",
        tags=[matroska_tag([("TITLE", "Old Album"), ("ALBUM", "Old Album")], level=50)],
    )
    staged = _stage(source, _values(matroska_ffmpeg_names=False))
    names = matroska_media.matroska_tag_names(staged)
    assert "ALBUM" not in names and "ALBUM_ARTIST" not in names and "DISC" not in names
    assert inspect_media(staged).metadata.album == "New Album"


def test_unchanged_values_leave_the_file_byte_for_byte(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "song.mka", tags=_spec_tags())
    current = inspect_media(source).metadata
    values = ManagedID3Values(
        title=current.title,
        artist=current.artists[0],
        album_artist=current.album_artist,
        album=current.album,
        track_number=current.track_number,
        track_total=current.track_total,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        matroska_ffmpeg_names=False,
    )
    staged = _stage(source, values)
    assert staged.read_bytes() == source.read_bytes()


def test_a_tag_editor_patch_writes_only_its_fields(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "song.mka", tags=_spec_tags())
    patch = TagPatch((("title", ("Patched",)),))
    staged = _stage(
        source,
        _values(
            **{
                name: None
                for name in (
                    "artist",
                    "album_artist",
                    "album",
                    "track_number",
                    "track_total",
                    "disc_number",
                    "disc_total",
                    "date",
                    "genre",
                )
            },
            title="journal label",
            tag_patch=patch,
        ),
    )
    metadata = inspect_media(staged).metadata
    assert metadata.title == "Patched"
    assert metadata.album == "Old Album" and metadata.artists == ("Old Artist",)


def test_unsupported_writes_are_refused(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "song.mka", tags=_spec_tags())
    with pytest.raises(ID3WriteError, match="lyrics"):
        _stage(source, _values(lyrics="La la"))


# -- covers ---------------------------------------------------------------------------------------


def test_a_cover_write_replaces_cover_named_attachments_only(tmp_path: Path) -> None:
    source = write_matroska(
        tmp_path / "song.mka",
        attachments=[
            ("small_cover.png", "image/png", _PNG),
            ("Cover.PNG", "image/png", _OLD_PNG),
            ("notes.txt", "text/plain", b"liner notes"),
        ],
    )
    before = matroska_media.read_file(source)
    old_uid = next(item.uid for item in before.attachments if item.front_cover)
    audio = media_audio_payload_digest(source)
    matroska_media.replace_matroska_artwork_in_staged_copy(
        source, EmbeddedArtwork(_PNG, "image/png", "Front cover")
    )
    after = matroska_media.read_file(source)
    assert [item.name for item in after.attachments] == [
        "cover.png",
        "small_cover.png",
        "notes.txt",
    ]
    assert after.attachments[0].uid == old_uid
    assert media_audio_payload_digest(source) == audio
    cover = read_media_embedded_front_cover(source)
    assert cover is not None and cover.data == _PNG and cover.mime_type == "image/png"


def test_a_cover_write_adds_attachments(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "song.mka", tags=_spec_tags())
    matroska_media.replace_matroska_artwork_in_staged_copy(
        source, EmbeddedArtwork(_PNG, "image/png", "Front cover")
    )
    assert [item.name for item in matroska_media.read_file(source).attachments] == ["cover.png"]
    assert inspect_media(source).metadata.artwork_count == 1
    _cues_and_seek_heads_agree(source)


def test_webm_never_gets_a_cover(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "song.webm", doc_type="webm")
    original = source.read_bytes()
    with pytest.raises(ID3WriteError, match="WebM files cannot hold a cover"):
        matroska_media.replace_matroska_artwork_in_staged_copy(
            source, EmbeddedArtwork(_PNG, "image/png", "Front cover")
        )
    assert source.read_bytes() == original


# -- refusals and edge cases -----------------------------------------------------------------------


def test_a_video_track_is_read_and_never_written(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "clip.mkv", video=True, tags=_spec_tags())
    assert inspect_media(source).metadata.title == "Old Title"
    with pytest.raises(ID3WriteError, match="video track"):
        matroska_media.require_matroska_writable(source)
    with pytest.raises(ID3WriteError, match="video track"):
        _stage(source, _values())
    with source.open("rb") as handle:
        audit = matroska_media.audit_matroska_structure(handle, source.stat().st_size)
    assert ("matroska_contains_video", "attention") in {
        (item.code, item.severity) for item in audit.findings
    }


def test_a_truncated_file_is_refused_and_fails_the_audit(tmp_path: Path) -> None:
    data = matroska_bytes(tags=_spec_tags())
    path = tmp_path / "cut.mka"
    path.write_bytes(data[: len(data) - 500])
    assert inspect_media(path).status == "error"
    with pytest.raises(ID3WriteError):
        matroska_media.require_matroska_writable(path)
    with path.open("rb") as handle:
        audit = matroska_media.audit_matroska_structure(handle, path.stat().st_size)
    assert [item.code for item in audit.findings] == ["matroska_truncated"]


def test_a_bad_ebml_size_is_refused(tmp_path: Path) -> None:
    data = bytearray(matroska_bytes(tags=_spec_tags()))
    first = data.index(ebml.encode_id(ml.TRACKS))  # the SeekHead's entry names it first
    tracks = data.index(ebml.encode_id(ml.TRACKS), first + 1)
    data[tracks + 4] = 0x00  # a size longer than eight bytes
    path = tmp_path / "bad.mka"
    path.write_bytes(bytes(data))
    assert inspect_media(path).status == "error"
    with pytest.raises(ID3WriteError):
        _stage(path, _values())


def test_a_damaged_crc_is_refused(tmp_path: Path) -> None:
    data = bytearray(matroska_bytes(tags=_spec_tags(), crc=True))
    title = data.index(b"Old Album")
    data[title] ^= 0x20
    path = tmp_path / "crc.mka"
    path.write_bytes(bytes(data))
    with pytest.raises(ID3WriteError, match="CRC-32"):
        _stage(path, _values())


def test_a_damaged_seek_head_is_refused(tmp_path: Path) -> None:
    data = bytearray(matroska_bytes(tags=_spec_tags()))
    position = data.index(ebml.encode_id(0x53AC))
    data[position + 3 + 7] ^= 0x01  # the last byte of the first eight-byte position
    path = tmp_path / "seek.mka"
    path.write_bytes(bytes(data))
    with pytest.raises(ID3WriteError, match="index"):
        _stage(path, _values())


def test_data_after_the_segment_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "two.mka"
    path.write_bytes(matroska_bytes() + matroska_bytes())
    with pytest.raises(ID3WriteError, match="follow"):
        _stage(path, _values())


@pytest.mark.parametrize("lacing", ["xiph", "ebml", "fixed"])
def test_laced_blocks_and_unknown_size_clusters_are_kept(tmp_path: Path, lacing: str) -> None:
    source = write_matroska(
        tmp_path / "laced.mka",
        lacing=lacing,
        unknown_size_clusters=True,
        unknown_size_segment=True,
        tags=_spec_tags(),
    )
    assert any(item.unknown_size for item in ml.iter_top_level(source))
    audio = media_audio_payload_digest(source)
    staged = _stage(source, _values())
    assert media_audio_payload_digest(staged) == audio
    assert inspect_media(staged).metadata.title == "New Title"


def test_a_file_without_seek_head_or_cues_is_written(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "plain.mka", seek_head=False, cues=False)
    staged = _stage(source, _values())
    assert inspect_media(staged).metadata.album == "New Album"
    assert not [item for item in ml.iter_top_level(staged) if item.id == ml.SEEK_HEAD]


def test_several_audio_tracks_are_kept(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "two.mka", second_audio=True, tags=_spec_tags())
    audio = media_audio_payload_digest(source)
    staged = _stage(source, _values())
    assert media_audio_payload_digest(staged) == audio
    assert len(matroska_media.read_file(staged).audio_tracks) == 2


def test_very_large_tags_are_written(tmp_path: Path) -> None:
    notes = [("COMMENT", f"note {index} " + "x" * 2000) for index in range(1000)]
    source = write_matroska(
        tmp_path / "big.mka", tags=[*_spec_tags(), matroska_tag(notes, level=30)]
    )
    staged = _stage(source, _values())
    assert len(matroska_media.matroska_tag_names(staged)["COMMENT"]) == 1001
    assert staged.stat().st_size > 2_000_000


def test_void_padding_too_small_falls_back_to_a_relayout(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "small.mka", tags=_spec_tags(), void_after_tags=3)
    staged = _stage(source, _values(title="A title far longer than three bytes of padding"))
    assert _cluster_starts(staged) != _cluster_starts(source)
    _cues_and_seek_heads_agree(staged)


def test_a_preservation_snapshot_lists_every_simple_tag(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "song.mka", tags=_spec_tags(), title="Segment title")
    snapshot = tag_preservation.capture(source)
    fields: dict[str, str | None] = {}
    for item in snapshot.items:
        fields.setdefault(item.key, item.field)
    assert snapshot.tag_system == "matroska"
    assert fields["MKV:30:TITLE"] == "title"
    assert fields["MKV:50:TITLE"] == "album"
    assert fields["MKV:30:COMMENT"] is None
    assert fields["MKV:info:Title"] == "title"
    assert fields["MKV:50:track=305419896:ENCODER"] is None
    document = tag_preservation.before_state_document(snapshot)
    tag_preservation.validate_before_state_document(document)


def test_mutated_files_never_crash_the_reader_or_slip_past_the_writer(tmp_path: Path) -> None:
    """Deterministic fuzzing: flipped bytes and cut lengths either read (or refuse) with a
    plain error, and any write that succeeds keeps the audio digest it started from."""

    original = matroska_bytes(tags=_spec_tags(), crc=True, chapters=True, clusters=3)
    rng = random.Random(8620)
    written = refused = 0
    for case in range(120):
        data = bytearray(original)
        if case % 3 == 0:
            data = data[: rng.randrange(1, len(data))]
        else:
            for _flip in range(rng.randrange(1, 4)):
                data[rng.randrange(len(data))] = rng.randrange(256)
        path = tmp_path / f"fuzz{case}.mka"
        path.write_bytes(bytes(data))
        inspect_media(path)  # never raises
        try:
            audio = media_audio_payload_digest(path)
            staged = _stage(path, _values())
        except ID3WriteError:
            refused += 1
            continue
        written += 1
        assert media_audio_payload_digest(staged) == audio
    assert written and refused


def test_format_conversion_carries_matroska_tags(tmp_path: Path) -> None:
    from beatneat.audio.format_conversion_tags import read_conversion_tags
    from beatneat.domain.format_conversion import ConversionTarget

    source = write_matroska(
        tmp_path / "song.mka", tags=_spec_tags(), attachments=[("cover.png", "image/png", _PNG)]
    )
    carried = read_conversion_tags(source, ConversionTarget.FLAC)
    assert carried.fields["title"] == ("Old Title",)
    assert carried.fields["album"] == ("Old Album",)
    assert carried.fields["album artist"] == ("Old Album Artist",)
    assert carried.fields["track"] == ("1/9",)
    assert carried.fields["comment"] == ("kept",)
    assert carried.musicbrainz is not None
    assert "TITLE-ger" in carried.unmapped  # the German title is named, not lost silently
    assert carried.cover is not None and carried.cover.data == _PNG


def test_header_facts_and_lossless_codecs(tmp_path: Path) -> None:
    from beatneat.audio.quality_analysis import read_header

    source = write_matroska(tmp_path / "pcm.mka", seconds=2.0)
    facts = read_header(source)
    assert (facts.codec, facts.lossless, facts.sample_rate, facts.bits_per_sample) == (
        "wav",
        True,
        8_000,
        16,
    )
    assert matroska_media.matroska_lossless(source)
    assert matroska_media.codec_name("A_OPUS") == "opus"
    assert matroska_media.codec_name("A_AAC/MPEG4/LC") == "aac"


def test_an_encrypted_track_is_read_and_never_written(tmp_path: Path) -> None:
    path = write_matroska(tmp_path / "locked.mka", tags=_spec_tags(), encrypted=True)
    assert inspect_media(path).status == "ok"
    with pytest.raises(ID3WriteError, match="encrypted"):
        matroska_media.require_matroska_writable(path)


@pytest.mark.parametrize("tags_at_end", [False, True])
def test_a_quick_read_sees_what_the_full_walk_sees(tmp_path: Path, tags_at_end: bool) -> None:
    source = write_matroska(
        tmp_path / "song.mka",
        tags=_spec_tags(),
        attachments=[("cover.png", "image/png", _PNG)],
        tags_at_end=tags_at_end,
        clusters=5,
    )
    quick = matroska_media.read_file(source, quick=True)
    full = matroska_media.read_file(source)
    assert not quick.layout.complete and full.layout.complete
    assert matroska_media.metadata_of(quick) == matroska_media.metadata_of(full)
    assert [tag.stored for tag in quick.tags] == [tag.stored for tag in full.tags]
    assert not [item for item in quick.layout.elements if item.id == ml.CLUSTER]
    assert quick.layout.cluster_bytes == full.layout.cluster_bytes
    with source.open("rb") as stream, pytest.raises(ml.MatroskaStructureError, match="quick"):
        ml.plan_relayout(quick.layout, stream, ml.Change())


@pytest.mark.parametrize("ffmpeg_names", [True, False])
def test_a_target_type_label_goes_only_while_ffmpeg_names_are_written(
    tmp_path: Path, ffmpeg_names: bool
) -> None:
    source = write_matroska(
        tmp_path / "labelled.mka",
        tags=[
            matroska_tag([("TITLE", "Old Album")], level=50, target_type="ALBUM"),
            matroska_tag([("TITLE", "Old Title")], level=30, target_type="TRACK"),
        ],
    )
    staged = _stage(source, _values(matroska_ffmpeg_names=ffmpeg_names))
    labels = [tag.target_type for tag in matroska_media.read_file(staged).tags]
    assert labels == ([None, None, None] if ffmpeg_names else [None, "ALBUM", "TRACK"])
    assert [tag.level for tag in matroska_media.read_file(staged).tags] == [60, 50, 30]
