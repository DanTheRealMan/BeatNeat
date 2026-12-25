"""A separate artist list may move an ID3v2.3 tag to ID3v2.4, one confirmed file at a time."""

from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import (
    APIC,
    CHAP,
    COMM,
    ID3,
    IPLS,
    POPM,
    TCON,
    TDAT,
    TIME,
    TORY,
    TPE2,
    TSIZ,
    TXXX,
    TYER,
    UFID,
)
from tests.unit.audio.test_native_song_artist_tags import (
    _CREDIT,
    _IDS,
    _NAMES,
    _fill,
    _plan,
    _song,
    _values,
)
from tests.unit.audio.test_v0760_unparsed_frames import _with_frames

from beatneat.audio import id3_writer, synthetic_media
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.audio.id3_writer import ID3WriteError, rehearse_id3_write, stage_id3_copy
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.song_artists import read_song_artists
from beatneat.audio.tag_preservation import _raw_id3_frames_in
from beatneat.domain.release_identity import MusicBrainzTags
from beatneat.domain.tag_editor import TagPatch

_ALBUM_ID = "33333333-0000-4000-8000-000000000000"


def _switch(names=_NAMES, *, switch_from="id3v23", **kwargs):
    return _plan("id3v23", names, switch_from=switch_from, **kwargs)


def _older(path: Path, *frames) -> Path:
    """An ID3v2.3 tag as an older tagger leaves it, with joined identifiers."""
    song = _song(path, "id3v23")
    tags = ID3(song, translate=False)
    tags.add(TXXX(encoding=1, desc="MusicBrainz Artist Id", text=["/".join(_IDS)]))
    for frame in frames:
        tags.add(frame)
    tags.save(song, v2_version=3, v23_sep=None)
    assert ID3(song, translate=False).version[1] == 3
    return song


def _filled(plan=None, credits=None, **fields) -> id3_writer.ManagedID3Values:
    values = _fill()
    if fields:
        patch = TagPatch.from_document(
            {"release_fill": {"song_artists": list(_NAMES), **{k: [v] for k, v in fields.items()}}}
        )
        values = replace(values, tag_patch=patch, **(credits or {}))
    return replace(values, song_artists=plan or _switch(), keep_artist_list_version=True)


def _stage(song: Path, values) -> ID3:
    before = song.read_bytes()
    assert rehearse_id3_write(song, values)
    stage = song.with_name("stage")
    stage_id3_copy(song, stage, values)
    assert song.read_bytes() == before
    return ID3(stage, translate=False)


@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
def test_an_approved_list_moves_the_tag_to_v24(tmp_path: Path, suffix: str):
    song = _older(tmp_path / f"song{suffix}", TPE2(encoding=1, text=["Lark & Lantern"]))
    values = _values(song_artists=_switch(), keep_artist_list_version=True)
    tags = _stage(song, replace(values, album_artist="Lark & Lantern"))
    assert tags.version[1] == 4
    assert tags["TXXX:ARTISTS"].text == list(_NAMES)
    assert tags["TXXX:MusicBrainz Artist Id"].text == list(_IDS)
    assert tags["TPE1"].text == [_CREDIT]
    stored = read_song_artists(tmp_path / "stage", suffix=suffix)
    assert (stored.native, stored.names, stored.artist_ids) == ("id3v24", _NAMES, _IDS)
    assert not stored.protected


def test_a_song_without_a_tag_gets_a_v24_tag_with_the_list(tmp_path: Path):
    song = tmp_path / "song.mp3"
    song.write_bytes(synthetic_media.mpeg_frames(layer=3))
    values = _values(
        song_artists=_switch(switch_from="untagged"),
        musicbrainz=MusicBrainzTags(artist_ids=_IDS),
    )
    tags = _stage(song, values)
    assert tags.version[1] == 4
    assert tags["TXXX:ARTISTS"].text == list(_NAMES)


def test_a_fill_carries_every_older_field_into_its_v24_place(tmp_path: Path):
    picture = APIC(encoding=0, mime="image/png", type=4, desc="Back", data=b"\x89PNG\r\n\x1a\nxx")
    song = _older(
        tmp_path / "song.mp3",
        TYER(encoding=0, text=["2003"]),
        TDAT(encoding=0, text=["2509"]),
        TIME(encoding=0, text=["1405"]),
        TORY(encoding=0, text=["1998"]),
        TSIZ(encoding=0, text=["12345"]),
        TCON(encoding=0, text=["(17)"]),
        IPLS(encoding=1, people=[["producer", "Ada Example"], ["engineer", "Ben Example"]]),
        COMM(encoding=1, lang="eng", desc="", text=["A note"]),
        POPM(email="player@example.invalid", rating=196, count=7),
        UFID(owner="http://musicbrainz.org", data=b"11111111-0000-4000-8000-000000000000"),
        TXXX(encoding=1, desc="MusicBrainz Album Id", text=[_ALBUM_ID]),
        TXXX(encoding=1, desc="MusicBrainz Album Artist Id", text=["/".join(_IDS)]),
        TXXX(encoding=1, desc="MusicBrainz Album Type", text=["album/live"]),
        TXXX(encoding=1, desc="NOTE", text=["one/two", "three"]),
        picture,
    )
    metadata = read_id3_metadata(song)
    identifiers = read_musicbrainz_identifiers(song)
    tags = _stage(song, _filled())
    stage = tmp_path / "stage"
    assert tags.version[1] == 4
    assert read_id3_metadata(stage) == metadata
    assert read_musicbrainz_identifiers(stage) == identifiers
    assert str(tags["TDRC"].text[0]) == "2003-09-25 14:05:00"
    assert str(tags["TDOR"].text[0]) == "1998"
    assert tags["TIPL"].people == [["producer", "Ada Example"], ["engineer", "Ben Example"]]
    assert not {"TYER", "TDAT", "TIME", "TORY", "IPLS"} & set(tags)
    assert tags["TXXX:MusicBrainz Album Artist Id"].text == list(_IDS)
    # Everything without its own ID3v2.4 form stays exactly as the file stored it.
    assert tags["TSIZ"].text == ["12345"] and tags["TCON"].text == ["(17)"]
    assert tags["TXXX:MusicBrainz Album Type"].text == ["album/live"]
    assert tags["TXXX:NOTE"].text == ["one/two", "three"]
    assert tags["COMM::eng"].text == ["A note"]
    assert tags["POPM:player@example.invalid"].count == 7
    assert tags["APIC:Back"].data == picture.data


def test_frames_already_in_their_v24_form_are_not_replaced(tmp_path: Path):
    from mutagen.id3 import TDOR, TDRC, TIPL

    song = _older(
        tmp_path / "song.mp3",
        TYER(encoding=0, text=["2003"]),
        TDRC(encoding=1, text=["2004-01-02"]),
        TORY(encoding=0, text=["1998"]),
        TDOR(encoding=1, text=["1999"]),
        IPLS(encoding=1, people=[["engineer", "Ben Example"]]),
        TIPL(encoding=1, people=[["producer", "Ada Example"]]),
    )
    tags = _stage(song, _filled())
    assert str(tags["TDRC"].text[0]) == "2004-01-02" and tags["TYER"].text == ["2003"]
    assert str(tags["TDOR"].text[0]) == "1999" and tags["TORY"].text == ["1998"]
    assert tags["TIPL"].people == [["producer", "Ada Example"]]
    assert tags["IPLS"].people == [["engineer", "Ben Example"]]


def test_a_fill_with_a_disc_title_uses_the_v24_frame(tmp_path: Path):
    song = _older(tmp_path / "song.mp3")
    tags = _stage(song, _filled(disc_title="The Night Half", artist_sort="Lantern"))
    assert tags.version[1] == 4
    assert tags["TSST"].text == ["The Night Half"] and tags["TSOP"].text == ["Lantern"]
    assert "TXXX:DISCSUBTITLE" not in tags


@pytest.mark.parametrize("fill", [True, False])
def test_other_confirmed_credits_join_the_same_write(tmp_path: Path, fill: bool):
    """The other plans were made for the ID3v2.3 source. Soloists have no place in it."""
    from tests.unit.audio.test_classical_credits_staging import _ORCHESTRA
    from tests.unit.audio.test_classical_credits_staging import ready as credit
    from tests.unit.audio.test_conductor_staging import _ready as conductor

    from beatneat.audio.classical_credits import read_credit
    from beatneat.audio.conductor import read_conductor
    from beatneat.domain.classical_credits import CreditPlan

    song = _older(tmp_path / "song.mp3", IPLS(encoding=1, people=[["engineer", "Ben Example"]]))
    plans = {
        "conductor": conductor("id3v23"),
        "orchestra": credit("orchestra", "id3v23"),
        # Fill binds only the credits it writes.
        **({} if fill else {"soloists": CreditPlan("soloists", "id3v23", "id3v23")}),
    }
    values = (
        _filled(credits=plans, conductor="Mira Dahl", orchestra=_ORCHESTRA[0])
        if fill
        else _values(song_artists=_switch(), keep_artist_list_version=True, **plans)
    )
    tags = _stage(song, values)
    assert tags.version[1] == 4 and tags["TXXX:ARTISTS"].text == list(_NAMES)
    assert read_conductor(tmp_path / "stage", suffix=".mp3").value == "Mira Dahl"
    final = tmp_path / "stage.mp3"
    (tmp_path / "stage").rename(final)
    assert read_credit("orchestra", final).values == _ORCHESTRA
    assert not read_credit("soloists", final).values
    assert tags["TIPL"].people == [["engineer", "Ben Example"]]


def _raw_frame(song: Path, frame_id: bytes, body: bytes) -> None:
    """Add one ID3v2.3 frame that the tag library keeps as raw bytes."""
    tags = ID3(song, translate=False)
    tags.unknown_frames.append(frame_id + len(body).to_bytes(4, "big") + b"\x00\x00" + body)
    tags.save(song, v2_version=3, v23_sep=None)
    assert ID3(song, translate=False).unknown_frames


@pytest.mark.parametrize(
    ("name", "frame"),
    [
        ("year", TYER(encoding=0, text=["03"])),
        ("years", TYER(encoding=0, text=["2003", "2004"])),
        ("day", TDAT(encoding=0, text=["9999"])),
        ("time", TIME(encoding=0, text=["1405"])),
    ],
)
def test_a_date_without_an_exact_v24_form_keeps_the_file_as_it_is(tmp_path: Path, name, frame):
    frames = [frame] if name.startswith("year") else [TYER(encoding=0, text=["2003"]), frame]
    song = _older(tmp_path / "song.mp3", *frames)
    before = song.read_bytes()
    stage = tmp_path / "stage"
    for write in (rehearse_id3_write, lambda path, values: stage_id3_copy(path, stage, values)):
        with pytest.raises(ID3WriteError, match=r"ID3v2\.4"):
            write(song, _filled())
    assert song.read_bytes() == before and not stage.exists()


def test_older_data_that_v24_cannot_hold_keeps_the_file_as_it_is(tmp_path: Path):
    from beatneat.audio.id3_version import can_switch

    song = _older(tmp_path / "song.mp3")
    assert can_switch(song, date_managed=False)
    chapter = _older(
        tmp_path / "chapter.mp3",
        CHAP(element_id="one", start_time=0, end_time=1, start_offset=0, end_offset=1),
    )
    assert can_switch(chapter, date_managed=False)
    _raw_frame(song, b"EQUA", b"\x10\x01\x02\x03\x04")
    assert not can_switch(song, date_managed=False)
    before = song.read_bytes()
    stage = tmp_path / "stage"
    for write in (rehearse_id3_write, lambda path, values: stage_id3_copy(path, stage, values)):
        with pytest.raises(ID3WriteError):
            write(song, _filled())
    assert song.read_bytes() == before and not stage.exists()


_UTF16_COMMENT = b"\x01eng\xff\xfe\x00\x00\xff\xfe"
_EMPTY = {
    "comment": (b"COMM", b"\x00eng\x00"),
    "comment_utf16": (b"COMM", _UTF16_COMMENT),
    "comment_name": (b"COMM", b"\x00engnote\x00"),
    "lyrics": (b"USLT", b"\x00eng\x00"),
    "encoder": (b"TENC", b"\x00"),
    "encoder_utf16": (b"TENC", b"\x01\xff\xfe"),
    "encoder_ended": (b"TENC", b"\x00\x00"),
    "own_field": (b"TXXX", b"\x01\xff\xfeN\x00\x00\x00\xff\xfe"),
    "own_url": (b"WXXX", b"\x00\x00"),
    "own_url_name": (b"WXXX", b"\x01\xff\xfeA\x00\x00\x00"),
    "url": (b"WCOP", b"\x00"),
    "year": (b"TYER", b"\x00\x00"),
    "original_year": (b"TORY", b"\x00"),
    "people": (b"IPLS", b"\x00"),
}


def _bodies(song: Path) -> list[tuple[str, bytes]]:
    major, frames = _raw_id3_frames_in(io.BytesIO(song.read_bytes()))
    assert major
    return [(name, raw[10:]) for name, raw in frames]


@pytest.mark.parametrize("name", _EMPTY)
def test_an_empty_field_moves_along_unchanged(tmp_path: Path, name: str):
    from beatneat.audio.id3_version import can_switch

    frame_id, body = _EMPTY[name]
    song = _older(tmp_path / "song.mp3")
    _with_frames(song, frame_id + len(body).to_bytes(4, "big") + b"\x00\x00" + body)
    assert (frame_id.decode(), body) in _bodies(song)
    assert can_switch(song, date_managed=False)
    tags = _stage(song, _filled())
    assert tags.version[1] == 4 and tags["TXXX:ARTISTS"].text == list(_NAMES)
    assert _bodies(tmp_path / "stage").count((frame_id.decode(), body)) == 1
    # A later edit keeps the empty field and the version as well.
    later = (tmp_path / "stage").rename(tmp_path / "later.mp3")
    patch = TagPatch.from_document({"genre": ["Folk"]})
    tags = _stage(later, replace(_fill(), tag_patch=patch))
    assert tags.version[1] == 4
    assert _bodies(tmp_path / "stage").count((frame_id.decode(), body)) == 1


@pytest.mark.parametrize(
    ("frame_id", "body", "kept"),
    [
        (b"TENC", b"\x00" * 200, b"\x00\x00"),
        (b"TENC", b"\x01" + b"\x00" * 9, b"\x01\x00\x00"),
        (b"TENC", b"\x01\xff\xfe" + b"\x00" * 6, b"\x01\xff\xfe"),
        (b"COMM", b"\x00eng" + b"\x00" * 30, b"\x00eng\x00"),
        (b"WXXX", b"\x00home" + b"\x00" * 5, b"\x00home\x00"),
    ],
)
def test_padding_after_an_empty_value_does_not_become_more_values(
    tmp_path: Path, frame_id: bytes, body: bytes, kept: bytes
):
    """ID3v2.3 readers skip zero padding. In ID3v2.4 each zero starts another value."""
    song = _older(tmp_path / "song.mp3")
    _with_frames(song, frame_id + len(body).to_bytes(4, "big") + b"\x00\x00" + body)
    before = [frame.text for frame in ID3(song, translate=False).getall("TENC")]
    tags = _stage(song, _filled())
    assert tags.version[1] == 4
    assert [frame.text for frame in tags.getall("TENC")] == before
    assert _bodies(tmp_path / "stage").count((frame_id.decode(), kept)) == 1


def test_an_empty_day_or_time_leaves_the_year_its_exact_place(tmp_path: Path):
    song = _older(tmp_path / "song.mp3", TYER(encoding=0, text=["2003"]))
    empty = [name + b"\x00\x00\x00\x02\x00\x00\x00\x00" for name in (b"TDAT", b"TIME")]
    _with_frames(song, *empty)
    tags = _stage(song, _filled())
    assert str(tags["TDRC"].text[0]) == "2003" and "TYER" not in tags
    assert {("TDAT", b"\x00\x00"), ("TIME", b"\x00\x00")} <= set(_bodies(tmp_path / "stage"))


def test_an_empty_field_keeps_its_header_notes_in_their_v24_places(tmp_path: Path):
    song = _older(tmp_path / "song.mp3")
    # "Discard after a change" and "read only" sit one bit lower in ID3v2.4.
    _with_frames(song, b"TENC\x00\x00\x00\x01\xa0\x00\x00")
    _stage(song, _filled())
    assert b"TENC\x00\x00\x00\x01\x50\x00\x00" in (tmp_path / "stage").read_bytes()


@pytest.mark.parametrize(
    "frame",
    [
        # A damaged comment, a player rating, an encrypted field and an unknown header note.
        b"COMM\x00\x00\x00\x06\x00\x00\x00engAB",
        b"TFOO\x00\x00\x00\x05\x00\x00\x01\xff\x00\xfe\x00",
        b"POPM\x00\x00\x00\x04\x00\x00a@b\x00",
        b"TENC\x00\x00\x00\x02\x00\x40\x07\x00",
        b"TENC\x00\x00\x00\x01\x01\x00\x00",
    ],
)
def test_only_an_empty_field_moves_as_raw_bytes(tmp_path: Path, frame: bytes):
    from beatneat.audio.id3_version import can_switch

    song = _older(tmp_path / "song.mp3")
    assert can_switch(song, date_managed=False)
    _with_frames(song, frame)
    assert not can_switch(song, date_managed=False)


def test_a_date_the_write_replaces_does_not_decide(tmp_path: Path):
    from beatneat.audio.id3_version import can_switch

    song = _older(tmp_path / "song.mp3", TYER(encoding=0, text=["03"]))
    assert not can_switch(song, date_managed=False)
    assert can_switch(song, date_managed=True)
    values = replace(_values(song_artists=_switch()), date="2003")
    tags = _stage(song, values)
    assert str(tags["TDRC"].text[0]) == "2003" and "TYER" not in tags


def test_an_older_tag_version_or_a_missing_file_cannot_switch(tmp_path: Path):
    from beatneat.audio.id3_version import can_switch

    assert not can_switch(tmp_path / "missing.mp3", date_managed=True)
    song = tmp_path / "song.mp3"
    song.write_bytes(b"ID3\x02\x00\x00\x00\x00\x00\x00" + synthetic_media.mpeg_frames(layer=3))
    assert not can_switch(song, date_managed=True)


def test_only_a_plan_that_names_the_switch_can_make_it(tmp_path: Path):
    from beatneat.domain.song_artists import SongArtistPlan

    song = _older(tmp_path / "song.mp3")
    with pytest.raises(ID3WriteError):
        rehearse_id3_write(song, _fill())
    with pytest.raises(ValueError):
        _plan("id3v23")
    # The version line belongs to an added list in an ID3v2.3 file and to nothing else.
    with pytest.raises(ValueError):
        _plan("id3v24", switch_from="id3v23")
    with pytest.raises(ValueError):
        SongArtistPlan("single", "id3v23", _CREDIT, _IDS[:1], switch_from="id3v23")
    with pytest.raises(ValueError):
        _plan("id3v23", switch_from="id3v22")
    # A file that already changed needs a new preview.
    newer = _song(tmp_path / "newer.mp3", "id3v24")
    with pytest.raises(ID3WriteError):
        rehearse_id3_write(newer, _filled())
    with pytest.raises(ID3WriteError):
        rehearse_id3_write(song, _filled(_switch(switch_from="untagged")))


def test_a_replaced_credit_also_switches(tmp_path: Path):
    song = _older(
        tmp_path / "song.mp3",
        TXXX(encoding=1, desc="ARTISTS", text=["Lark & Lantern", "Old Guest"]),
    )
    plan = _switch(
        previous=("Lark & Lantern", "Old Guest"), previous_ids=_IDS, previous_decision="before"
    )
    tags = _stage(song, _values(song_artists=plan, keep_artist_list_version=True))
    assert tags.version[1] == 4 and tags["TXXX:ARTISTS"].text == list(_NAMES)


def test_the_plan_document_names_the_switch_only_when_there_is_one():
    from beatneat.domain.song_artists import SongArtistPlan

    ordinary = _plan("id3v24")
    assert "switch_from" not in ordinary.document() and "tag_version" not in ordinary.changes()
    plan = _switch()
    document = plan.document()
    assert document["switch_from"] == "id3v23"
    assert SongArtistPlan.from_document(document) == plan
    assert SongArtistPlan.from_document(ordinary.document()) == ordinary
    assert plan.changes()["tag_version"] == {"current": ["ID3v2.3"], "planned": ["ID3v2.4"]}
    fresh = _switch(switch_from="untagged")
    assert fresh.changes()["tag_version"] == {"current": None, "planned": ["ID3v2.4"]}
    assert "ID3v2.4" in plan.reason
    with pytest.raises(ValueError):
        SongArtistPlan.from_document({**ordinary.document(), "switch_from": None})
