"""0.7.54: the tag preservation invariant every tag and cover write passes before promotion.

The v0.7.51 data loss (a producer write replaced the whole involved-people frame) went unnoticed
because the verification compared only the managed fields. Every writer now compares every
item it does not manage, in every format, and refuses (fails closed, naming the field) on any
difference outside the documented normalizations. The audit of the writers found more of the
same class, fixed here: an ID3v2.3 save joined several values of a frame with "/", the ID3
rewrite's v2.4 translation dropped RVAD/TRDA/TSIZ/EQUA frames, renamed TORY and turned
TYER/TDAT/TIME into TDRC on cover writes, the ID3v1 comment was emptied, and a cover write
replaced every picture (back covers, booklets, artist photos) instead of the front cover.
Synthetic fixtures only.
"""

from __future__ import annotations

import base64
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.apev2 import BINARY, APEv2, APEValue
from mutagen.asf import ASF
from mutagen.asf._attrs import ASFByteArrayAttribute, ASFUnicodeAttribute
from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    COMM,
    GEOB,
    ID3,
    PCNT,
    POPM,
    PRIV,
    RVA2,
    RVAD,
    SYLT,
    TCOM,
    TIPL,
    TMCL,
    TORY,
    TPE1,
    TRDA,
    TSIZ,
    TSOP,
    TXXX,
    TYER,
    UFID,
    USLT,
)
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.oggvorbis import OggVorbis

import beatneat.audio.id3_writer as id3_writer_module
import beatneat.audio.vorbis_comments as vorbis_module
from beatneat.audio import tag_preservation
from beatneat.audio.asf_media import build_picture, parse_picture
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    InvolvedPeople,
    ManagedID3Values,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.audio.synthetic_media import (
    write_ape,
    write_flac,
    write_mp2,
    write_ogg_vorbis,
    write_wma,
)
from beatneat.audio.tag_preservation import (
    TagItem,
    TagPreservationError,
    TagSnapshot,
    WriteScope,
    before_state_document,
    capture,
    compare,
    cover_scope,
    metadata_scope,
    preservation_error_document,
    validate_before_state_document,
)
from beatneat.domain.release_identity import MusicBrainzTags

_JPEG = b"\xff\xd8\xff\xe0" + b"synthetic-jpeg"
_PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic-png"
_BACK = b"\xff\xd8\xff\xe0" + b"back-cover"
_ARTIST_ID_A = "11111111-1111-1111-1111-111111111111"
_ARTIST_ID_B = "22222222-2222-2222-2222-222222222222"


def _values(path: Path, **changes: Any) -> ManagedID3Values:
    metadata = inspect_media(path).metadata
    fields: dict[str, Any] = {
        "title": metadata.title,
        "artist": "; ".join(metadata.artists) or None,
        "album_artist": metadata.album_artist,
        "album": metadata.album,
        "track_number": metadata.track_number,
        "track_total": metadata.track_total,
        "disc_number": metadata.disc_number,
        "disc_total": metadata.disc_total,
        "date": metadata.date,
        "genre": metadata.genre,
        "composer": metadata.composer,
        "producer": metadata.producer,
        "publisher": metadata.publisher,
    }
    fields.update(changes)
    return ManagedID3Values(**fields)


def _unmanaged(path: Path, suffix: str, scope: WriteScope) -> dict[str, list[str]]:
    return capture(path, suffix).values_by_key(scope)


# --- the comparison ---------------------------------------------------------------------------


def test_compare_names_removed_added_changed_and_reordered_items() -> None:
    before = TagSnapshot(
        "id3",
        (
            TagItem("ID3:TXXX:A", '"1"'),
            TagItem("ID3:TXXX:B", '"x"'),
            TagItem("ID3:TXXX:B", '"y"'),
            TagItem("ID3:TXXX:C", '"old"'),
            TagItem("ID3:TIT2", '"Song"', "title"),
        ),
    )
    after = TagSnapshot(
        "id3",
        (
            TagItem("ID3:TXXX:B", '"y"'),
            TagItem("ID3:TXXX:B", '"x"'),
            TagItem("ID3:TXXX:C", '"new"'),
            TagItem("ID3:TXXX:D", '"added"'),
            TagItem("ID3:TIT2", '"Other"', "title"),
        ),
    )

    differences = {item.key: item for item in compare(before, after, metadata_scope(None))}

    assert {key: item.change for key, item in differences.items()} == {
        "ID3:TXXX:A": "removed",
        "ID3:TXXX:B": "reordered",
        "ID3:TXXX:C": "changed",
        "ID3:TXXX:D": "added",
    }
    assert differences["ID3:TXXX:C"].before == ('"old"',)
    # The managed title is not compared.
    assert "ID3:TIT2" not in differences


def test_scope_counts_credit_fields_only_when_their_value_changes() -> None:
    class Current:
        composer = "A"
        producer = "P"
        publisher = None

    kept = ManagedID3Values(None, None, None, None, None, None, None, None, None, None, "A", "P")
    changed = ManagedID3Values(None, None, None, None, None, None, None, None, None, None, "B")

    assert not {"composer", "producer", "publisher"} & metadata_scope(kept, Current()).fields
    assert "composer" in metadata_scope(changed, Current()).fields
    assert cover_scope().fields == frozenset({"cover"})
    assert "cover" in metadata_scope(kept, Current(), artwork=True).fields


def test_error_document_names_each_field() -> None:
    scope = cover_scope()
    error = TagPreservationError(
        "MP3",
        scope,
        compare(
            TagSnapshot("id3", (TagItem("ID3:TXXX:ARTISTS", '["A","B"]'),)),
            TagSnapshot("id3", (TagItem("ID3:TXXX:ARTISTS", '["A/B"]'),)),
            scope,
        ),
    )

    assert "TXXX:ARTISTS (ID3)" in str(error)
    assert "Nothing was written" in str(error)
    wrapped = ID3WriteError("staging failed")
    wrapped.__cause__ = error
    document = preservation_error_document(wrapped)
    assert document is not None
    assert document["reason"] == "unmanaged_tag_changed"
    assert document["differences"] == [
        {
            "field": "TXXX:ARTISTS (ID3)",
            "key": "ID3:TXXX:ARTISTS",
            "change": "changed",
            "before_count": 1,
            "after_count": 1,
            "before": ['["A","B"]'],
            "after": ['["A/B"]'],
        }
    ]
    assert preservation_error_document(ID3WriteError("other")) is None


def test_before_state_document_is_bounded_and_validated() -> None:
    items = [TagItem("ID3:TIPL", '["engineer","E"]', "involved_people")]
    items += [TagItem(f"ID3:TXXX:K{index}", '"' + "v" * 300 + '"') for index in range(200)]
    items.append(TagItem("ID3:USLT::eng", '"' + "lyrics " * 1_000 + '"'))
    document = before_state_document(TagSnapshot("id3", tuple(items)), max_bytes=8_192)

    validate_before_state_document(document)
    listed = cast(list[list[object]], document["items"])
    assert listed[0] == ["ID3:TIPL", '["engineer","E"]', "involved_people"]
    assert cast(int, document["omitted"]) > 0
    assert document["item_count"] == len(items)
    small = before_state_document(TagSnapshot("id3", tuple(items[:1] + items[-1:])))
    long_value = cast(list[list[object]], small["items"])[1][1]
    assert isinstance(long_value, str) and '"sha256"' in long_value
    with pytest.raises(ValueError):
        validate_before_state_document({**document, "items": [["only one"]]})
    with pytest.raises(ValueError):
        validate_before_state_document({**document, "version": "other"})


# --- ID3 ----------------------------------------------------------------------------------------


def _rich_mp3(
    tmp_path: Path,
    *,
    version: int = 4,
    v1_comment: bytes | None = None,
    musicians: bool = True,
    artists: bool = True,
) -> Path:
    path = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song", "artist": "Act"})
    tags = ID3(path)
    for frame in (
        TXXX(encoding=3, desc="ARTISTS", text=["Perry Farrell", "Dave Navarro"]),
        TSOP(encoding=3, text=["Farrell, Perry", "Navarro, Dave"]),
        COMM(encoding=3, lang="eng", desc="", text=["English note"]),
        COMM(encoding=3, lang="deu", desc="", text=["Deutsche Notiz"]),
        USLT(encoding=3, lang="eng", desc="", text="Lyrics line one\nline two"),
        USLT(encoding=3, lang="fra", desc="", text="Paroles"),
        SYLT(encoding=3, lang="eng", format=2, type=1, desc="", text=[("la", 1000)]),
        PRIV(owner="WM/MediaClassPrimaryID", data=b"\x01\x02\x03"),
        UFID(owner="http://example.org", data=b"own-id"),
        POPM(email="no@email", rating=196, count=12),
        PCNT(count=42),
        RVA2(desc="track", channel=1, gain=-3.5, peak=0.9),
        GEOB(encoding=3, mime="text/plain", filename="a.txt", desc="notes", data=b"blob"),
        TIPL(encoding=3, people=[["engineer", "E"], ["producer", "P"], ["mix", "M"]]),
        TMCL(encoding=3, people=[["guitar", "Dave Navarro"]]),
        TCOM(encoding=3, text=["Composer One", "Composer Two"]),
        APIC(encoding=3, mime="image/jpeg", type=3, desc="front", data=_JPEG),
        APIC(encoding=3, mime="image/jpeg", type=4, desc="back", data=_BACK),
    ):
        if (musicians or frame.FrameID != "TMCL") and (artists or frame.HashKey != "TXXX:ARTISTS"):
            tags.add(frame)
    tags.save(path, v2_version=version)
    if v1_comment is not None:
        trailer = (
            b"TAG"
            + b"Song".ljust(30, b"\x00")
            + b"Act".ljust(30, b"\x00")
            + b"Album".ljust(30, b"\x00")
            + b"1988"
            + v1_comment.ljust(28, b"\x00")
            + b"\x00\x07"
            + b"\x0c"
        )
        with path.open("ab") as stream:
            stream.write(trailer)
    return path


@pytest.mark.parametrize(("artists", "version"), [(True, 4), (False, 3)])
def test_an_id3_write_keeps_every_frame_it_does_not_manage(
    tmp_path: Path, artists: bool, version: int
) -> None:
    # Musician credits (TMCL) exist only in ID3v2.4 and would keep that version (0.9.8). So does
    # the list of separate artists since 0.9.9: ID3v2.3 would join its names.
    source = _rich_mp3(tmp_path, v1_comment=b"ripped by me", musicians=False, artists=artists)
    staged = tmp_path / ".song.stage.mp3"
    values = _values(source, title="Thank You Boys", album="Nothing's Shocking")
    scope = metadata_scope(values, read_id3_metadata(source))

    stage_id3_copy(source, staged, values)

    assert _unmanaged(staged, ".mp3", scope) == _unmanaged(source, ".mp3", scope)
    written = ID3(staged, translate=False)
    assert written.version == (2, version, 0)
    # Several values stay several values, also in an ID3v2.3 tag (they were joined with "/").
    if artists:
        assert written["TXXX:ARTISTS"].text == ["Perry Farrell", "Dave Navarro"]
    assert written["TSOP"].text == ["Farrell, Perry", "Navarro, Dave"]
    assert written["TCOM"].text == ["Composer One", "Composer Two"]
    assert [frame.type for frame in written.getall("APIC")] == [3, 4]
    assert tag_preservation.id3v1_comment(staged) == b"ripped by me".ljust(28, b"\x00")
    assert read_id3_metadata(staged).title == "Thank You Boys"
    assert media_audio_payload_digest(staged) == media_audio_payload_digest(source)


def test_an_id3v23_files_own_frames_survive_metadata_and_cover_writes(tmp_path: Path) -> None:
    """Mutagen's v2.4 translation deleted RVAD, TRDA and TSIZ and renamed TORY to TDOR; a cover
    write turned TYER into TDRC."""

    source = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song"})
    tags = ID3(source, translate=False)
    tags.add(TYER(encoding=0, text=["1985"]))
    tags.add(TORY(encoding=0, text=["1984"]))
    tags.add(TRDA(encoding=0, text=["4th-7th June"]))
    tags.add(TSIZ(encoding=0, text=["123456"]))
    tags.add(RVAD(adjustments=[1, 1, 16, 512, 512, 0, 0]))
    tags.save(source, v2_version=3)
    stored = {frame.FrameID for frame in ID3(source, translate=False).values()}
    assert {"TYER", "TORY", "TRDA", "TSIZ", "RVAD"} <= stored
    metadata_write = tmp_path / ".meta.stage.mp3"
    cover_write = tmp_path / ".cover.stage.mp3"

    stage_id3_copy(source, metadata_write, _values(source, title="New"))
    stage_artwork_copy(source, cover_write, EmbeddedArtwork(_JPEG, "image/jpeg"))

    meta = {frame.FrameID for frame in ID3(metadata_write, translate=False).values()}
    cover = {frame.FrameID for frame in ID3(cover_write, translate=False).values()}
    assert {"TORY", "TRDA", "TSIZ", "RVAD"} <= meta and "TDOR" not in meta
    # The metadata write manages the date (TDRC replaces TYER, as before).
    assert "TDRC" in meta and "TYER" not in meta
    assert {"TYER", "TORY", "TRDA", "TSIZ", "RVAD"} <= cover and "TDRC" not in cover
    assert ID3(cover_write, translate=False)["RVAD"].adjustments == [1, 1, 16, 512, 512, 0, 0]


def test_a_cover_write_replaces_only_the_front_cover(tmp_path: Path) -> None:
    source = _rich_mp3(tmp_path, version=3)
    staged = tmp_path / ".cover.stage.mp3"

    stage_artwork_copy(source, staged, EmbeddedArtwork(_PNG, "image/png"))

    pictures = ID3(staged).getall("APIC")
    assert [(frame.type, frame.data) for frame in pictures] == [(3, _PNG), (4, _BACK)]
    assert _unmanaged(staged, ".mp3", cover_scope()) == _unmanaged(source, ".mp3", cover_scope())


def test_a_combined_tag_and_cover_write_keeps_the_back_cover(tmp_path: Path) -> None:
    source = _rich_mp3(tmp_path)
    staged = tmp_path / ".both.stage.mp3"

    stage_id3_copy(
        source, staged, _values(source, title="New"), artwork=EmbeddedArtwork(_PNG, "image/png")
    )

    assert [frame.type for frame in ID3(staged).getall("APIC")] == [3, 4]


@pytest.mark.parametrize("artists", [True, False])
def test_managed_musicbrainz_ids_take_the_form_of_the_written_version(
    tmp_path: Path, artists: bool
) -> None:
    """Joined in ID3v2.3. A list of separate artists keeps ID3v2.4, which stores each ID alone."""
    source = _rich_mp3(tmp_path, musicians=False, artists=artists)
    staged = tmp_path / ".mb.stage.mp3"
    plan = MusicBrainzTags(artist_ids=(_ARTIST_ID_A, _ARTIST_ID_B))

    stage_id3_copy(source, staged, _values(source, musicbrainz=plan))

    written = ID3(staged, translate=False)
    ids = written["TXXX:MusicBrainz Artist Id"].text
    if artists:
        assert ids == [_ARTIST_ID_A, _ARTIST_ID_B]
        assert written["TXXX:ARTISTS"].text == ["Perry Farrell", "Dave Navarro"]
    else:
        assert ids == [f"{_ARTIST_ID_A}/{_ARTIST_ID_B}"]


def test_musician_credits_keep_an_id3v24_tag_and_every_frame(tmp_path: Path) -> None:
    """TMCL has no ID3v2.3 frame of its own: the tag keeps its version, as for TMOO."""
    source = _rich_mp3(tmp_path)
    staged = tmp_path / ".tmcl.stage.mp3"
    values = _values(source, title="Thank You Boys")
    scope = metadata_scope(values, read_id3_metadata(source))

    stage_id3_copy(source, staged, values)

    written = ID3(staged, translate=False)
    assert written.version == (2, 4, 0)
    assert written["TMCL"].people == [["guitar", "Dave Navarro"]]
    assert "IPLS" not in written
    assert _unmanaged(staged, ".mp3", scope) == _unmanaged(source, ".mp3", scope)


def test_a_writer_that_drops_an_unmanaged_frame_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _rich_mp3(tmp_path)
    original = source.read_bytes()
    staged = tmp_path / ".song.stage.mp3"
    replace = id3_writer_module._replace_managed_frames

    def lossy(tags: Any, values: ManagedID3Values) -> None:
        replace(tags, values)
        tags.delall("COMM")
        tags.delall("PRIV")

    monkeypatch.setattr(id3_writer_module, "_replace_managed_frames", lossy)

    with pytest.raises(TagPreservationError) as raised:
        stage_id3_copy(source, staged, _values(source, title="New"))

    keys = {difference.key for difference in raised.value.differences}
    assert {"ID3:COMM::eng", "ID3:COMM::deu"} <= keys
    assert any(key.startswith("ID3:PRIV") for key in keys)
    assert "COMM::eng (ID3)" in str(raised.value)
    assert not staged.exists()
    assert source.read_bytes() == original


def test_a_frame_no_reader_can_parse_is_never_dropped_silently(tmp_path: Path) -> None:
    source = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song"})
    data = bytearray(source.read_bytes())
    size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
    # A TXXX frame whose body is too short for its encoding byte and description: Mutagen
    # drops it as junk when it reads the tag.
    junk = b"TPE3" + (1).to_bytes(4, "big") + b"\x00\x00" + b"\x05"
    insert_at = 10
    data[insert_at:insert_at] = junk
    size += len(junk)
    data[6:10] = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    source.write_bytes(bytes(data))
    snapshot = capture(source)
    if not snapshot.unreadable:
        pytest.skip("Mutagen read the synthetic junk frame")
    assert [item.key for item in snapshot.unreadable] == ["ID3:TPE3"]
    staged = tmp_path / ".s.stage.mp3"

    # 0.7.60: written back byte for byte (``id3_writer.keep_unparsed_frames``) instead of
    # refused; the invariant still checks it is there (tests/unit/audio/test_v0760_*).
    stage_id3_copy(source, staged, _values(source, title="New"))

    assert [item.key for item in capture(staged).unreadable] == ["ID3:TPE3"]
    assert junk in staged.read_bytes()


def test_a_malformed_link_frame_is_the_one_documented_drop(tmp_path: Path) -> None:
    item = TagItem("ID3:LINK:WCOh:url", "{}", "unserializable")
    assert metadata_scope(None).manages(item)
    assert cover_scope().manages(item)


def test_exact_involved_people_list_of_a_credits_repair(tmp_path: Path) -> None:
    source = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song"})
    tags = ID3(source)
    tags.add(TIPL(encoding=3, people=[["producer", "Perry Farrell; Dave Jerden"]]))
    tags.add(TMCL(encoding=3, people=[["guitar", "Dave Navarro"]]))
    tags.add(COMM(encoding=3, lang="eng", desc="", text=["kept"]))
    tags.save(source, v2_version=3)
    staged = tmp_path / ".repair.stage.mp3"
    evidence = (
        ("engineer", "Ronnie S. Champagne"),
        ("producer", "Perry Farrell"),
        ("producer", "Dave Jerden"),
        ("mix", "Perry Farrell"),
    )
    values = _values(
        source,
        producer="Perry Farrell; Dave Jerden",
        involved_people=InvolvedPeople("TIPL", evidence),
    )

    stage_id3_copy(source, staged, values)

    written = ID3(staged, translate=False)
    assert [tuple(pair) for pair in written["TIPL"].people] == list(evidence)
    assert [tuple(pair) for pair in written["TMCL"].people] == [("guitar", "Dave Navarro")]
    assert read_id3_metadata(staged).producer == "Perry Farrell; Dave Jerden"
    with pytest.raises(ValueError):
        InvolvedPeople("TMCL", evidence)
    with pytest.raises(ValueError):
        InvolvedPeople("TIPL", ())
    assert InvolvedPeople.from_document(InvolvedPeople("IPLS", evidence).document()) == (
        InvolvedPeople("IPLS", evidence)
    )
    flac = write_flac(tmp_path / "x.flac", comments={"TITLE": "x"})
    with pytest.raises(ID3WriteError, match="ID3 tags only"):
        stage_id3_copy(flac, tmp_path / ".x.stage.flac", values)


def test_an_id3v1_comment_longer_than_a_v11_comment_is_kept_whole(tmp_path: Path) -> None:
    source = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song", "track": "7"})
    comment = b"thirty characters of v1 comment"[:30]
    trailer = b"TAG" + b"Song".ljust(30, b"\x00") + b"\x00" * 64 + comment + b"\xff"
    with source.open("ab") as stream:
        stream.write(trailer)
    staged = tmp_path / ".s.stage.mp3"

    stage_id3_copy(source, staged, _values(source, title="New"))

    assert tag_preservation.id3v1_comment(staged) == comment


# --- FLAC and Ogg Vorbis -------------------------------------------------------------------------


def _flac_picture(kind: int, data: bytes, description: str) -> Any:
    picture = Picture()
    picture.type = kind
    picture.mime = "image/jpeg"
    picture.desc = description
    picture.data = data
    return picture


def _rich_flac(tmp_path: Path) -> Path:
    path = write_flac(
        tmp_path / "source.flac",
        comments={
            "TITLE": "Song",
            "ARTIST": "Act",
            "ENGINEER": ["Ronnie S. Champagne", "Dave Jerden"],
            "MIXER": "Perry Farrell",
            "replaygain_track_gain": "-6.20 dB",
            "COMPOSER": ["Composer One", "Composer Two"],
            "Comment": "mixed case key",
        },
    )
    audio = FLAC(path)
    audio.add_picture(_flac_picture(3, _JPEG, "front"))
    audio.add_picture(_flac_picture(4, _BACK, "back"))
    from mutagen.flac import MetadataBlock

    application = MetadataBlock(b"")
    application.code = 2
    application.data = b"riff" + b"application payload"
    audio.metadata_blocks.append(application)
    audio.save()
    return path


def test_a_flac_write_keeps_blocks_and_comments_it_does_not_manage(tmp_path: Path) -> None:
    source = _rich_flac(tmp_path)
    staged = tmp_path / ".song.stage.flac"
    values = _values(source, title="New", composer="Composer One")
    scope = metadata_scope(values, inspect_media(source).metadata)

    stage_id3_copy(source, staged, values)

    assert _unmanaged(staged, ".flac", scope) == _unmanaged(source, ".flac", scope)
    tags = FLAC(staged).tags
    assert tags is not None
    assert tags["COMPOSER"] == ["Composer One", "Composer Two"]
    assert tags["ENGINEER"] == ["Ronnie S. Champagne", "Dave Jerden"]


def test_a_flac_cover_write_keeps_the_back_cover_and_other_blocks(tmp_path: Path) -> None:
    source = _rich_flac(tmp_path)
    staged = tmp_path / ".cover.stage.flac"

    stage_artwork_copy(source, staged, EmbeddedArtwork(_PNG, "image/png"))

    pictures = FLAC(staged).pictures
    assert [(picture.type, bytes(picture.data)) for picture in pictures] == [
        (3, _PNG),
        (4, _BACK),
    ]
    assert _unmanaged(staged, ".flac", cover_scope()) == _unmanaged(source, ".flac", cover_scope())
    assert any(block.code == 2 for block in FLAC(staged).metadata_blocks)


def test_a_vorbis_writer_that_drops_a_comment_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _rich_flac(tmp_path)
    original = source.read_bytes()
    apply = vorbis_module.apply_managed_values

    def lossy(tags: Any, managed: ManagedID3Values) -> None:
        apply(tags, managed)
        del tags["ENGINEER"]

    monkeypatch.setattr(vorbis_module, "apply_managed_values", lossy)
    staged = tmp_path / ".song.stage.flac"

    with pytest.raises(TagPreservationError, match="ENGINEER"):
        stage_id3_copy(source, staged, _values(source, title="New"))

    assert not staged.exists()
    assert source.read_bytes() == original


def _rich_ogg(tmp_path: Path) -> Path:
    back = Picture()
    back.type = 4
    back.mime = "image/jpeg"
    back.desc = "back"
    back.data = _BACK
    front = Picture()
    front.type = 3
    front.mime = "image/jpeg"
    front.desc = "front"
    front.data = _JPEG
    path = write_ogg_vorbis(
        tmp_path / "source.ogg",
        comments={
            "TITLE": "Song",
            "ENGINEER": ["E1", "E2"],
            "METADATA_BLOCK_PICTURE": [
                base64.b64encode(front.write()).decode("ascii"),
                base64.b64encode(back.write()).decode("ascii"),
            ],
        },
    )
    return path


def test_ogg_writes_keep_comments_and_the_back_cover(tmp_path: Path) -> None:
    source = _rich_ogg(tmp_path)
    tags_write = tmp_path / ".tags.stage.ogg"
    cover_write = tmp_path / ".cover.stage.ogg"
    values = _values(source, title="New")
    scope = metadata_scope(values, inspect_media(source).metadata)

    stage_id3_copy(source, tags_write, values)
    stage_artwork_copy(source, cover_write, EmbeddedArtwork(_PNG, "image/png"))

    assert _unmanaged(tags_write, ".ogg", scope) == _unmanaged(source, ".ogg", scope)
    assert _unmanaged(cover_write, ".ogg", cover_scope()) == _unmanaged(
        source, ".ogg", cover_scope()
    )
    tags = OggVorbis(cover_write).tags
    assert tags is not None
    pictures = [Picture(base64.b64decode(value)) for value in tags["METADATA_BLOCK_PICTURE"]]
    assert [(picture.type, bytes(picture.data)) for picture in pictures] == [
        (3, _PNG),
        (4, _BACK),
    ]


# --- APEv2 and ASF ------------------------------------------------------------------------------


def _rich_ape(tmp_path: Path) -> Path:
    path = write_ape(
        tmp_path / "source.ape", tags={"Title": "Song"}, cover=(_JPEG, "front.jpg"), id3v1=True
    )
    tags = APEv2(path)
    tags["Cover Art (Back)"] = APEValue(b"back.jpg\x00" + _BACK, BINARY)
    tags["Engineer"] = ["E1", "E2"]
    tags["CUESHEET"] = "FILE x WAVE"
    tags["Binary Blob"] = APEValue(b"\x00\x01binary", BINARY)
    tags.save(path)
    return path


def test_ape_writes_keep_items_and_the_back_cover(tmp_path: Path) -> None:
    source = _rich_ape(tmp_path)
    tags_write = tmp_path / ".tags.stage.ape"
    cover_write = tmp_path / ".cover.stage.ape"
    values = _values(source, title="New")
    scope = metadata_scope(values, inspect_media(source).metadata)

    stage_id3_copy(source, tags_write, values)
    stage_artwork_copy(source, cover_write, EmbeddedArtwork(_PNG, "image/png"))

    assert _unmanaged(tags_write, ".ape", scope) == _unmanaged(source, ".ape", scope)
    assert _unmanaged(cover_write, ".ape", cover_scope()) == _unmanaged(
        source, ".ape", cover_scope()
    )
    assert bytes(APEv2(cover_write)["Cover Art (Back)"].value) == b"back.jpg\x00" + _BACK


def _rich_wma(tmp_path: Path) -> Path:
    path = write_wma(tmp_path / "source.wma", tags={"Title": "Song", "Author": "Act"})
    audio = ASF(path)
    audio.tags["WM/Picture"] = [
        ASFByteArrayAttribute(build_picture(3, "image/jpeg", "front", _JPEG)),
        ASFByteArrayAttribute(build_picture(4, "image/jpeg", "back", _BACK)),
    ]
    audio.tags["WM/Writer"] = [ASFUnicodeAttribute("Lyricist One"), "Lyricist Two"]
    audio.tags["WM/Mood"] = ["Calm"]
    audio.save()
    return path


def test_asf_writes_keep_attributes_and_the_back_cover(tmp_path: Path) -> None:
    source = _rich_wma(tmp_path)
    tags_write = tmp_path / ".tags.stage.wma"
    cover_write = tmp_path / ".cover.stage.wma"
    values = _values(source, title="New")
    scope = metadata_scope(values, inspect_media(source).metadata)

    stage_id3_copy(source, tags_write, values)
    stage_artwork_copy(source, cover_write, EmbeddedArtwork(_PNG, "image/png"))

    assert _unmanaged(tags_write, ".wma", scope) == _unmanaged(source, ".wma", scope)
    assert _unmanaged(cover_write, ".wma", cover_scope()) == _unmanaged(
        source, ".wma", cover_scope()
    )
    pictures = [parse_picture(value.value) for value in ASF(cover_write).tags["WM/Picture"]]
    assert [picture[0] for picture in pictures if picture is not None] == [3, 4]


# --- MP4 ----------------------------------------------------------------------------------------


def _m4a(tmp_path: Path) -> Path:
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.skip("ffmpeg is required for the synthetic M4A fixture")
    source = tmp_path / "source.m4a"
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
            "-metadata",
            "title=Song",
            "-metadata",
            "artist=Artist",
            str(source),
        ],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    audio = MP4(source)
    assert audio.tags is not None
    audio.tags["----:com.apple.iTunes:ENGINEER"] = [b"E1", b"E2"]
    audio.tags["----:com.apple.iTunes:iTunNORM"] = [
        MP4FreeForm(b" 00000A2B 00000A2B", dataformat=1)
    ]
    audio.tags["\N{COPYRIGHT SIGN}lyr"] = ["Lyrics"]
    audio.tags["tmpo"] = [120]
    audio.save()
    return source


def test_mp4_writes_keep_atoms_they_do_not_manage(tmp_path: Path) -> None:
    source = _m4a(tmp_path)
    tags_write = tmp_path / ".tags.stage.m4a"
    cover_write = tmp_path / ".cover.stage.m4a"
    values = _values(source, title="New")
    scope = metadata_scope(values, inspect_media(source).metadata)

    stage_id3_copy(source, tags_write, values)
    stage_artwork_copy(source, cover_write, EmbeddedArtwork(_PNG, "image/png"))

    assert _unmanaged(tags_write, ".m4a", scope) == _unmanaged(source, ".m4a", scope)
    assert _unmanaged(cover_write, ".m4a", cover_scope()) == _unmanaged(
        source, ".m4a", cover_scope()
    )
    tags = MP4(tags_write).tags
    assert tags is not None
    assert [bytes(value) for value in tags["----:com.apple.iTunes:ENGINEER"]] == [b"E1", b"E2"]


def test_capture_rejects_an_unknown_format(tmp_path: Path) -> None:
    path = tmp_path / "x.wav"
    path.write_bytes(b"RIFF")
    with pytest.raises(ID3WriteError):
        capture(path)


def test_capture_reads_a_file_without_tags(tmp_path: Path) -> None:
    plain = write_mp2(tmp_path / "plain.mp3", layer=3)
    assert capture(plain).items == ()
    assert capture(write_ape(tmp_path / "plain.ape")).items == ()


def test_a_cover_write_refuses_a_kept_picture_with_the_new_covers_description(
    tmp_path: Path,
) -> None:
    source = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song"})
    tags = ID3(source)
    tags.add(APIC(encoding=3, mime="image/jpeg", type=4, desc="Front cover", data=_BACK))
    tags.save(source, v2_version=3)

    with pytest.raises(ID3WriteError, match="description"):
        stage_artwork_copy(source, tmp_path / ".c.stage.mp3", EmbeddedArtwork(_JPEG, "image/jpeg"))


def test_tpe1_multi_values_are_managed_by_the_artist_field(tmp_path: Path) -> None:
    source = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song"})
    tags = ID3(source)
    tags.add(TPE1(encoding=3, text=["A", "B"]))
    tags.save(source, v2_version=4)
    staged = tmp_path / ".s.stage.mp3"

    stage_id3_copy(source, staged, _values(source, artist="A & B"))

    assert ID3(staged)["TPE1"].text == ["A & B"]


# --- exact credits (the credits repair's writes) --------------------------------------------------


@pytest.mark.parametrize(
    ("suffix", "build"),
    [
        (".flac", lambda path: write_flac(path, comments={"TITLE": "Song", "PRODUCER": "A; B"})),
        (
            ".ogg",
            lambda path: write_ogg_vorbis(path, comments={"TITLE": "Song", "PRODUCER": "A; B"}),
        ),
        (".ape", lambda path: write_ape(path, tags={"Title": "Song", "Producer": "A; B"})),
        (".wma", lambda path: write_wma(path, tags={"Title": "Song", "WM/Producer": "A; B"})),
    ],
)
def test_exact_credits_are_written_one_value_each(tmp_path: Path, suffix: str, build: Any) -> None:
    from beatneat.audio.id3_writer import ExactCredits

    source = build(tmp_path / f"source{suffix}")
    staged = tmp_path / f".staged{suffix}"
    exact = ExactCredits(producer=("A", "B"), composer=("C1", "C2"), publisher=("L1", "L2"))

    stage_id3_copy(
        source,
        staged,
        _values(source, producer=None, composer=None, publisher=None, exact_credits=exact),
    )

    view = tag_preservation.credit_view(capture(staged, suffix))
    assert (view.producer, view.composer, view.publisher) == (
        ("A", "B"),
        ("C1", "C2"),
        ("L1", "L2"),
    )


def test_exact_id3_frames_and_their_refusals(tmp_path: Path) -> None:
    from beatneat.audio.id3_writer import ExactCredits

    source = write_mp2(tmp_path / "source.mp3", layer=3, tags={"title": "Song"})
    tags = ID3(source)
    tags.add(cast(Any, TXXX)(encoding=0, desc="ARTISTS", text=["A/B"]))
    tags.save(source, v2_version=3)
    staged = tmp_path / ".s.stage.mp3"
    exact = ExactCredits(id3_frames=(("TXXX:ARTISTS", ("A", "B")),))

    stage_id3_copy(source, staged, _values(source, exact_credits=exact))

    assert ID3(staged)["TXXX:ARTISTS"].text == ["A", "B"]
    assert ExactCredits.from_document(exact.document()) == exact
    for bad in (("TIT2", ("a", "b")), ("TCOM", ("a", "b")), ("TSRC", ("only one",))):
        with pytest.raises(ValueError):
            ExactCredits(id3_frames=(bad,))
    with pytest.raises(ValueError):
        ExactCredits()
    flac = write_flac(tmp_path / "x.flac", comments={"TITLE": "x"})
    with pytest.raises(ID3WriteError, match="ID3 tags only"):
        stage_id3_copy(flac, tmp_path / ".x.stage.flac", _values(flac, exact_credits=exact))
    missing = ExactCredits(id3_frames=(("TSRC", ("A", "B")),))
    with pytest.raises(ID3WriteError, match="no longer in the file"):
        stage_id3_copy(source, tmp_path / ".m.stage.mp3", _values(source, exact_credits=missing))


def test_exact_credits_in_mp4_atoms(tmp_path: Path) -> None:
    from beatneat.audio.id3_writer import ExactCredits

    source = _m4a(tmp_path)
    staged = tmp_path / ".staged.m4a"
    exact = ExactCredits(producer=("A", "B"), composer=("C1", "C2"), publisher=("L1", "L2"))

    stage_id3_copy(
        source,
        staged,
        _values(source, producer=None, composer=None, publisher=None, exact_credits=exact),
    )

    view = tag_preservation.credit_view(capture(staged, ".m4a"))
    assert (view.producer, view.composer, view.publisher) == (
        ("A", "B"),
        ("C1", "C2"),
        ("L1", "L2"),
    )
