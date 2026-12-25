"""Ordered song credits stay aligned with the original display and artist identifiers."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import mutagen
import pytest
from mutagen.apev2 import APEv2
from mutagen.id3 import ID3, TPE1, TPE2, TXXX
from mutagen.mp4 import MP4, MP4FreeForm
from tests.unit.audio.test_sort_names import _source

from beatneat.audio.id3_writer import (
    ID3WriteError,
    ManagedID3Values,
    rehearse_id3_write,
    stage_id3_copy,
)
from beatneat.domain.release_identity import MusicBrainzTags
from beatneat.domain.tag_editor import TagPatch

_NAMES = ("Lark & Lantern", "The Brambles")
_CREDIT = " feat. ".join(_NAMES)
_IDS = tuple(f"00000000-0000-4000-8000-{n:012}" for n in range(1, 3))
_PREFIX = "----:com.apple.iTunes:"
_FILES = [
    (".mp3", "id3v23"),
    (".mp3", "id3v24"),
    (".mp2", "id3v23"),
    (".mp2", "id3v24"),
    (".m4a", "mp4"),
    (".mp4", "mp4"),
    (".flac", "vorbis"),
    (".ogg", "vorbis"),
    (".opus", "vorbis"),
]
_WRITABLE = [(suffix, native) for suffix, native in _FILES if native != "id3v23"]


def _song(path: Path, native: str, *, with_list: bool = False) -> Path:
    version = 3 if native == "id3v23" else 4
    _source(path, version=version)
    if native.startswith("id3"):
        tags = ID3(path, translate=False)
        tags.add(TPE1(encoding=1, text=[_CREDIT]))
        tags.add(TXXX(encoding=1, desc="MusicBrainz Artist Id", text=list(_IDS)))
        if with_list:
            tags.add(TXXX(encoding=1, desc="ARTISTS", text=list(_NAMES)))
        tags.save(path, v2_version=version, v23_sep=None)
    elif native == "mp4":
        audio = MP4(path)
        audio["©ART"] = [_CREDIT]
        audio[_PREFIX + "MusicBrainz Artist Id"] = [MP4FreeForm(i.encode()) for i in _IDS]
        if with_list:
            audio[_PREFIX + "ARTISTS"] = [MP4FreeForm(i.encode()) for i in _NAMES]
        audio.save()
    else:
        audio = mutagen.File(path)
        audio["ARTIST"] = [_CREDIT]
        audio["MUSICBRAINZ_ARTISTID"] = list(_IDS)
        if with_list:
            audio["ARTISTS"] = list(_NAMES)
        audio.save()
    return path


def _values(**kwargs) -> ManagedID3Values:
    return ManagedID3Values(
        "Fresh Ink", _CREDIT, None, None, None, None, None, None, None, None, **kwargs
    )


def _plan(native: str, names=_NAMES, ids=_IDS, **kwargs):
    from beatneat.domain.song_artists import SongArtistPlan

    return SongArtistPlan(
        status="ready" if names else "cleared",
        native=native,
        display=_CREDIT,
        artist_ids=ids,
        values=names,
        recording_id="11111111-0000-4000-8000-000000000000",
        release_id="22222222-0000-4000-8000-000000000000",
        **kwargs,
    )


def _fill(names=_NAMES) -> ManagedID3Values:
    patch = TagPatch.from_document({"release_fill": {"song_artists": list(names)}})
    return _values(tag_patch=patch)


@pytest.mark.parametrize(("suffix", "native"), _FILES)
def test_read_preserves_native_order_and_display(tmp_path: Path, suffix: str, native: str):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / ("song" + suffix), native, with_list=True)
    stored = read_song_artists(song)
    assert not stored.protected
    assert stored.native == native
    assert stored.artist_ids == _IDS
    assert stored.names == _NAMES
    assert stored.display == _CREDIT


def test_display_is_not_a_source_of_individual_names(tmp_path: Path):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "a.mp3", "id3v24")
    before = read_song_artists(song)
    assert before.names == () and not before.protected
    tags = ID3(song)
    tags["TPE1"].text = list(_NAMES)
    tags.save(song)
    assert read_song_artists(song).protected


@pytest.mark.parametrize("bad", ["", "bad", _IDS[0], " " + _IDS[1]])
def test_bad_or_repeated_ids_are_never_discarded(tmp_path: Path, bad: str):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "a.flac", "vorbis")
    audio = mutagen.File(song)
    audio["MUSICBRAINZ_ARTISTID"] = [_IDS[0], bad, _IDS[1]]
    audio.save()
    stored = read_song_artists(song)
    assert stored.protected and stored.artist_ids == (_IDS[0], bad, _IDS[1])


def test_duplicate_physical_frames_are_ambiguous_even_if_the_reader_merges_them(tmp_path: Path):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "pair.mp3", "id3v24")
    raw = song.read_bytes()
    start = raw.index(b"TXXX")

    def size(offset: int) -> int:
        return sum(raw[offset + i] << (7 * (3 - i)) for i in range(4))

    length = 10 + size(start + 4)
    frame = raw[start : start + length]
    end = 10 + size(6)
    assert raw[end - length : end] == bytes(length)
    song.write_bytes(raw[:10] + frame + raw[10 : end - length] + raw[end:])
    stored = read_song_artists(song)
    assert stored.protected and stored.artist_ids == (*_IDS, *_IDS)


@pytest.mark.parametrize(("suffix", "native"), [(".mp3", "id3v24"), (".flac", "vorbis")])
@pytest.mark.parametrize("with_list", [True, False])
def test_competing_artist_tag_explains_why_the_list_stays(tmp_path, suffix, native, with_list):
    from beatneat.application.song_artists import resolve_song_artists
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / ("song" + suffix), native, with_list=with_list)
    if suffix == ".mp3":
        extra = APEv2()
        extra["Artist"] = "My credit"
        extra.save(song)
    else:
        header = ID3()
        header.add(TPE1(encoding=3, text=["My credit"]))
        header.save(song)
    current = read_song_artists(song)
    assert current.protected and current.names == (_NAMES if with_list else ())
    plan = resolve_song_artists(
        current=current,
        artist=_CREDIT,
        artist_ids=_IDS,
        credit=None,
        previous_decision=None,
        release_id=None,
        recording_id=None,
        finished=False,
    )
    assert not plan.changes() and plan.existing == current.names
    assert plan.reason == "Another tag in the file also holds the artist."


def test_unrelated_id3_header_on_flac_is_ambiguous_without_a_competing_artist(tmp_path):
    from mutagen.id3 import TIT2

    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "song.flac", "vorbis")
    header = ID3()
    header.add(TIT2(encoding=3, text=["Title"]))
    header.save(song)
    current = read_song_artists(song)
    assert current.protected and not current.secondary_artist


@pytest.mark.parametrize("source", ["ape", "alias", "ambiguous", "alternate"])
def test_existing_personal_or_secondary_tag_is_protected(tmp_path: Path, source: str):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "a.mp3", "id3v23")
    if source == "ape":
        extra = APEv2()
        extra["ARTISTS"] = "My choice"
        extra.save(song)
    else:
        tags = ID3(song, translate=False)
        desc = {"alias": "ARTISTS", "ambiguous": "Artists", "alternate": "MusicBrainz_ArtistId"}[
            source
        ]
        tags.add(TXXX(encoding=1, desc=desc, text=["A;B; C"]))
        tags.save(song, v2_version=3)
    assert read_song_artists(song).protected


def test_duplicate_freeform_items_cannot_masquerade_as_one_item(tmp_path: Path):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "a.m4a", "mp4")
    tags = MP4(song)
    tags[_PREFIX + "ARTISTS"] = [MP4FreeForm(_NAMES[0].encode())]
    tags[_PREFIX + "EXTRA01"] = [MP4FreeForm(_NAMES[1].encode())]
    tags.save()
    song.write_bytes(song.read_bytes().replace(b"EXTRA01", b"ARTISTS"))
    assert len(MP4(song)[_PREFIX + "ARTISTS"]) == 2
    assert read_song_artists(song).protected


@pytest.mark.parametrize(("suffix", "native"), _WRITABLE)
@pytest.mark.parametrize("fill", [False, True])
def test_confirmed_credit_is_written_in_native_form(
    tmp_path: Path, suffix: str, native: str, fill: bool
):
    from beatneat.audio.song_artists import read_song_artists

    song = (
        _song(tmp_path / ("song" + suffix), native)
        if fill
        else _source(tmp_path / ("song" + suffix), version=4)
    )
    original = song.read_bytes()
    staged = tmp_path / "stage"
    values = (
        _fill()
        if fill
        else _values(song_artists=_plan(native), musicbrainz=MusicBrainzTags(artist_ids=_IDS))
    )
    if native.startswith("id3"):
        assert rehearse_id3_write(song, values)
    stage_id3_copy(song, staged, values)
    assert original == song.read_bytes()
    final = staged.with_suffix(suffix)
    staged.rename(final)
    stored = read_song_artists(final)
    assert not stored.protected and stored.native == native
    assert (stored.display, stored.names, stored.artist_ids) == (_CREDIT, _NAMES, _IDS)
    if native.startswith("id3"):
        tags = ID3(final, translate=False)
        assert tags.version[1] == 4
        assert tags["TXXX:ARTISTS"].text == list(_NAMES)
        assert "TXXX:Artists" not in tags
        assert tags["TXXX:MusicBrainz Artist Id"].text == list(_IDS)
    elif native == "mp4":
        assert MP4(final)[_PREFIX + "ARTISTS"] == [i.encode() for i in _NAMES]
    else:
        assert mutagen.File(final)["ARTISTS"] == list(_NAMES)


def test_release_fill_never_acts_as_a_general_edit():
    assert TagPatch.from_document(_fill().tag_patch.document()) == _fill().tag_patch
    with pytest.raises(ValueError):
        TagPatch.from_mapping({"song_artists": _NAMES})
    assert TagPatch.from_mapping({"custom:ARTISTS": _NAMES}).fields[0][1] == _NAMES
    for names in [(), ("A",), ("A", " "), ("A", "B\n"), ("X",) * 33]:
        with pytest.raises(ValueError):
            _fill(names)


@pytest.mark.parametrize("status", [None, "present", "protected"])
@pytest.mark.parametrize("enabled", [False, True])
def test_a_v24_tag_with_the_list_keeps_its_version_with_or_without_the_option(
    tmp_path: Path, status, enabled
):
    """Was v2.3 with the option off: an ID3v2.3 save would join the separate names."""
    from beatneat.domain.song_artists import SongArtistPlan

    song = _song(tmp_path / "a.mp3", "id3v24", with_list=True)
    stage = tmp_path / "stage"
    values = replace(_values(), title="New title", keep_artist_list_version=enabled)
    if status:
        values = replace(
            values, song_artists=SongArtistPlan(status, "id3v24", _CREDIT, _IDS, existing=_NAMES)
        )
    assert rehearse_id3_write(song, values)
    stage_id3_copy(song, stage, values)
    tags = ID3(stage, translate=False)
    assert tags.version[1] == 4
    assert tags["TXXX:ARTISTS"].text == list(_NAMES)
    assert tags["TXXX:MusicBrainz Artist Id"].text == list(_IDS)


@pytest.mark.parametrize(
    "description, text, version",
    [
        ("ARTISTS", list(_NAMES), 4),
        ("Artists", list(_NAMES), 4),
        ("Song Artists", list(_NAMES), 4),
        # The artists of the album make a list too, in the spellings other taggers use.
        ("ALBUMARTISTS", list(_NAMES), 4),
        ("ALBUM ARTISTS", list(_NAMES), 4),
        ("Album_Artists", list(_NAMES), 4),
        ("ALBUMARTISTS", [_NAMES[0]], 3),
        ("ALBUMARTISTSORT", list(_NAMES), 3),
        # ID3v2.3 holds one text as it is, so these save as before.
        ("ARTISTS", [_NAMES[0]], 3),
        ("ARTISTS", ["; ".join(_NAMES)], 3),
        ("ARTISTS", [_NAMES[0], ""], 3),
        ("MOODS", ["Calm", "Bright"], 3),
        (None, [], 3),
    ],
)
@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
def test_only_a_list_of_several_artists_decides_the_version(
    tmp_path: Path, suffix, description, text, version
):
    song = _song(tmp_path / ("a" + suffix), "id3v24")
    if description:
        tags = ID3(song, translate=False)
        tags.add(TXXX(encoding=1, desc=description, text=text))
        tags.save(song, v2_version=4)
    values = replace(_values(), title="New title")
    assert rehearse_id3_write(song, values)
    stage = tmp_path / "stage"
    stage_id3_copy(song, stage, values)
    tags = ID3(stage, translate=False)
    assert tags.version[1] == version
    if description:
        assert tags[f"TXXX:{description}"].text == text


@pytest.mark.parametrize("frame", [TPE1, TPE2])
def test_several_values_in_the_artist_tags_save_as_before(tmp_path: Path, frame):
    """The names stay separate in ID3v2.3 too, so nothing is lost."""
    song = _song(tmp_path / "a.mp3", "id3v24")
    tags = ID3(song, translate=False)
    tags.setall(frame.__name__, [frame(encoding=1, text=list(_NAMES))])
    tags.save(song, v2_version=4)
    patch = TagPatch.from_document({"genre": ["Folk"]})
    stage = tmp_path / "stage"
    stage_id3_copy(song, stage, replace(_fill(), tag_patch=patch))
    tags = ID3(stage, translate=False)
    assert tags.version[1] == 3 and tags[frame.__name__].text == list(_NAMES)


def test_a_v23_tag_with_separate_names_is_never_changed_by_an_unrelated_edit(tmp_path: Path):
    song = _song(tmp_path / "a.mp3", "id3v23", with_list=True)
    stage = tmp_path / "stage"
    stage_id3_copy(song, stage, replace(_values(), title="New title"))
    tags = ID3(stage, translate=False)
    assert tags.version[1] == 3 and tags["TXXX:ARTISTS"].text == list(_NAMES)


@pytest.mark.parametrize("suffix", [".wav", ".aiff", ".dsf"])
@pytest.mark.parametrize("names, version", [(_NAMES, 4), (_NAMES[:1], 3)])
def test_an_id3_tag_inside_another_format_keeps_its_list_too(
    tmp_path: Path, suffix, names, version
):
    from tests.unit.audio.test_tag_editor_write import _native_sources

    source = _native_sources(tmp_path, suffix)
    audio = mutagen.File(source)
    audio.tags.add(TXXX(encoding=1, desc="ARTISTS", text=list(names)))
    audio.save(v2_version=4)
    stage = tmp_path / ("stage" + suffix)
    values = _values(tag_patch=TagPatch.from_mapping({"title": ("New title",)}))
    stage_id3_copy(source, stage, values)
    tags = mutagen.File(stage).tags
    assert tags.version[1] == version and tags["TXXX:ARTISTS"].text == list(names)


def test_an_edit_that_adds_or_removes_the_list_decides_by_what_it_writes(tmp_path: Path):
    """The tag being written counts, not the one that was read."""
    plain = _song(tmp_path / "plain.mp3", "id3v24")
    add = _values(tag_patch=TagPatch.from_mapping({"custom:ARTISTS": _NAMES}))
    assert rehearse_id3_write(plain, add)
    stage_id3_copy(plain, tmp_path / "added", add)
    tags = ID3(tmp_path / "added", translate=False)
    assert tags.version[1] == 4 and tags["TXXX:ARTISTS"].text == list(_NAMES)
    listed = _song(tmp_path / "listed.mp3", "id3v24", with_list=True)
    clear = _values(tag_patch=TagPatch.from_mapping({"custom:ARTISTS": ()}))
    assert rehearse_id3_write(listed, clear)
    stage_id3_copy(listed, tmp_path / "cleared", clear)
    tags = ID3(tmp_path / "cleared", translate=False)
    assert tags.version[1] == 3 and "TXXX:ARTISTS" not in tags


@pytest.mark.parametrize("with_list, version", [(True, 4), (False, 3)])
def test_unrelated_genre_edit_matches_the_plain_save(tmp_path: Path, with_list, version):
    """With the list the save was v2.3, which joined its names. Without one nothing changed."""
    from mutagen.id3 import TCON

    song = _song(tmp_path / "a.mp3", "id3v24", with_list=with_list)
    original = song.read_bytes()
    reference = tmp_path / "reference.mp3"
    reference.write_bytes(original)
    tags = ID3(reference, translate=False)
    tags.add(TCON(encoding=1, text=["Jazz"]))
    tags.save(reference, v1=0, v2_version=version, v23_sep=None)
    values = _values(tag_patch=TagPatch.from_mapping({"genre": ("Jazz",)}))
    assert rehearse_id3_write(song, values)
    stage = tmp_path / "stage"
    stage_id3_copy(song, stage, values)
    assert stage.read_bytes() == reference.read_bytes()
    assert song.read_bytes() == original


@pytest.mark.parametrize("key", ["ARTISTS", "Artists", "artists"])
def test_opted_in_edit_keeps_a_personal_list_in_its_existing_v24_frame(tmp_path: Path, key):
    from beatneat.application.song_artists import resolve_song_artists
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "personal.mp3", "id3v24")
    tags = ID3(song)
    tags.add(TXXX(encoding=3, desc=key, text=list(_NAMES)))
    tags.save(song, v2_version=4)
    stored = read_song_artists(song)
    assert stored.protected == (key != "ARTISTS")
    assert stored.names == _NAMES
    plan = resolve_song_artists(
        current=stored,
        artist=_CREDIT,
        artist_ids=_IDS,
        credit=None,
        previous_decision=None,
        release_id=None,
        recording_id=None,
        finished=False,
    )
    assert plan.existing == _NAMES and not plan.changes()
    stage = tmp_path / "stage"
    values = _values(song_artists=plan, keep_artist_list_version=True)
    stage_id3_copy(song, stage, replace(values, title="New title"))
    kept = ID3(stage, translate=False)
    assert kept.version[1] == 4 and kept[f"TXXX:{key}"].text == list(_NAMES)
    assert ("TXXX:ARTISTS" in kept) == (key == "ARTISTS")


def test_previous_nul_separated_v23_list_is_read_intact(tmp_path: Path):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "a.mp3", "id3v24", with_list=True)
    ID3(song).save(song, v2_version=3, v23_sep=None)
    stored = read_song_artists(song)
    assert not stored.protected and stored.native == "id3v23"
    assert stored.names == _NAMES and stored.artist_ids == _IDS


@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
def test_only_separate_names_can_prove_a_downgraded_list(tmp_path: Path, suffix):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / ("duet" + suffix), "id3v23", with_list=True)
    tags = ID3(song, translate=False)
    tags["TXXX:ARTISTS"].text = ["; ".join(_NAMES)]
    tags.save(song, v2_version=3, v23_sep=None)
    stored = read_song_artists(song)
    assert stored.protected and stored.names == ("; ".join(_NAMES),)
    tags["TXXX:ARTISTS"].text = ["A; B", "C"]
    tags.save(song, v2_version=3, v23_sep=None)
    stored = read_song_artists(song)
    assert not stored.protected and stored.names == ("A; B", "C")


def test_a_new_id3_tag_uses_the_existing_v23_writer_default(tmp_path: Path):
    from beatneat.audio.synthetic_media import mpeg_frames
    from beatneat.domain.song_artists import SongArtistPlan

    song = tmp_path / "no-tag.mp3"
    song.write_bytes(mpeg_frames(layer=3))
    values = _values(
        song_artists=SongArtistPlan("id3v23", "id3v23"),
        musicbrainz=MusicBrainzTags(artist_ids=_IDS),
        keep_artist_list_version=True,
    )
    assert rehearse_id3_write(song, values)
    staged = tmp_path / "stage"
    stage_id3_copy(song, staged, values)
    tags = ID3(staged, translate=False)
    assert tags.version[1] == 3 and "TXXX:ARTISTS" not in tags and "TXXX:Artists" not in tags
    assert tags["TXXX:MusicBrainz Artist Id"].text == ["/".join(_IDS)]


@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
def test_v23_refuses_fill_even_with_an_empty_list_and_exact_ids(tmp_path: Path, suffix):
    from beatneat.audio.song_artists import write_song_artists

    song = _song(tmp_path / ("song" + suffix), "id3v23")
    original = song.read_bytes()
    staged = tmp_path / "stage"
    with pytest.raises(ID3WriteError):
        rehearse_id3_write(song, _fill())
    with pytest.raises(ID3WriteError):
        stage_id3_copy(song, staged, _fill())
    assert not staged.exists() and song.read_bytes() == original
    tags = ID3(song, translate=False)
    for names in (_NAMES, ()):
        with pytest.raises(ID3WriteError):
            write_song_artists(tags, names, kind="id3")
    assert "TXXX:ARTISTS" not in tags and "TXXX:Artists" not in tags


@pytest.mark.parametrize("key", ["ARTISTS", "Artists", "artists"])
def test_v23_preserves_an_existing_personal_list_and_version(tmp_path: Path, key):
    from beatneat.domain.song_artists import SongArtistPlan

    song = _song(tmp_path / "personal.mp3", "id3v23")
    tags = ID3(song, translate=False)
    tags.add(TXXX(encoding=1, desc=key, text=["My duo; My guest"]))
    tags.save(song, v2_version=3)
    original = song.read_bytes()
    plan = SongArtistPlan("id3v23", "id3v23")
    values = replace(_values(song_artists=plan, keep_artist_list_version=True), title="New title")
    stage = tmp_path / "stage"
    stage_id3_copy(song, stage, values)
    kept = ID3(stage, translate=False)
    assert kept.version[1] == 3 and kept[f"TXXX:{key}"].text == ["My duo; My guest"]
    assert kept["TPE1"].text == [_CREDIT] and song.read_bytes() == original


def test_retiring_a_credit_can_leave_the_artist_field_absent(tmp_path: Path):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / "previous.mp3", "id3v24", with_list=True)
    plan = replace(
        _plan("id3v24", (), (), previous=_NAMES, previous_ids=_IDS, previous_decision="previous"),
        display=None,
    )
    values = replace(
        _values(), artist=None, song_artists=plan, musicbrainz=MusicBrainzTags(artist_ids=())
    )
    staged = tmp_path / "retired.mp3"
    stage_id3_copy(song, staged, values)
    stored = read_song_artists(staged)
    assert stored.native == "id3v24" and not stored.names and not stored.artist_ids
    assert stored.display is None


def test_fill_with_other_release_fields_keeps_both_values(tmp_path: Path):
    song = _song(tmp_path / "a.mp3", "id3v24")
    patch = TagPatch.from_document(
        {
            "release_fill": {
                "song_artists": list(_NAMES),
                "disc_title": ["Special"],
                "artist_sort": ["Lark & Lantern"],
            }
        }
    )
    staged = tmp_path / "stage"
    stage_id3_copy(song, staged, _values(tag_patch=patch))
    tags = ID3(staged, translate=False)
    assert tags["TSST"].text == ["Special"]
    assert tags["TSOP"].text == ["Lark & Lantern"]
    assert tags["TXXX:ARTISTS"].text == list(_NAMES)


def test_a_custom_edit_still_names_only_its_own_artists_key(tmp_path: Path):
    song = _song(tmp_path / "a.mp3", "id3v24")
    patch = TagPatch.from_mapping({"custom:ARTISTS": ("My", "Choice")})
    staged = tmp_path / "stage"
    stage_id3_copy(song, staged, _values(tag_patch=patch))
    tags = ID3(staged, translate=False)
    assert tags["TXXX:ARTISTS"].text == ["My", "Choice"]
    assert tags["TXXX:MusicBrainz Artist Id"].text == list(_IDS)


def test_credit_may_not_share_a_write_with_an_ordinary_tag_patch():
    patch = TagPatch.from_mapping({"title": ("My title",)})
    with pytest.raises(ValueError):
        _values(tag_patch=patch, song_artists=_plan("mp4"))
    with pytest.raises(TypeError):
        _values(song_artists="A and B")


def test_disabled_credits_add_no_field_to_the_original_document():
    from beatneat.automation.serialization import document

    assert "song_artists" not in document(_values())
    plan = _plan("id3v24")
    assert document(_values(song_artists=plan))["song_artists"] == plan.document()


@pytest.mark.parametrize("reason", ["occupied", "missing_ids", "wrong_version", "wrong_ids"])
def test_ambiguous_or_mismatched_writes_leave_no_stage(tmp_path: Path, reason: str):
    native = "id3v23" if reason == "wrong_version" else "id3v24"
    song = _song(tmp_path / "a.mp3", native, with_list=reason == "occupied")
    values = _fill()
    if reason == "missing_ids":
        tags = ID3(song)
        del tags["TXXX:MusicBrainz Artist Id"]
        tags.save(song, v2_version=4)
    elif reason == "wrong_version":
        values = _values(song_artists=_plan("id3v24"))
    elif reason == "wrong_ids":
        values = _values(song_artists=_plan("id3v24", ids=_IDS[::-1]))
    original = song.read_bytes()
    target = tmp_path / "stage"
    with pytest.raises(ID3WriteError):
        rehearse_id3_write(song, values)
    with pytest.raises(ID3WriteError):
        stage_id3_copy(song, target, values)
    assert not target.exists() and song.read_bytes() == original


@pytest.mark.parametrize(("suffix", "native"), _WRITABLE)
@pytest.mark.parametrize("clear", [False, True])
def test_retiring_only_the_proved_list(tmp_path: Path, suffix: str, native: str, clear: bool):
    from beatneat.audio.song_artists import read_song_artists

    song = _song(tmp_path / ("song" + suffix), native, with_list=True)
    names = () if clear else _NAMES[::-1]
    ids = _IDS[:1] if clear else _IDS[::-1]
    display = _NAMES[0] if clear else " with ".join(names)
    plan = replace(
        _plan(native, names, ids, previous=_NAMES, previous_ids=_IDS, previous_decision="prior"),
        display=display,
    )
    values = replace(
        _values(), artist=display, song_artists=plan, musicbrainz=MusicBrainzTags(artist_ids=ids)
    )
    target = tmp_path / ("staged" + suffix)
    for wrong in (
        replace(plan, previous=("Personal", _NAMES[1])),
        replace(plan, previous_ids=(_IDS[0], "33333333-0000-4000-8000-000000000000")),
    ):
        with pytest.raises(ID3WriteError):
            stage_id3_copy(song, target, replace(values, song_artists=wrong))
        assert not target.exists()
    if native.startswith("id3"):
        assert rehearse_id3_write(song, values)
    stage_id3_copy(song, target, values)
    stored = read_song_artists(target)
    assert stored.native == native and (stored.names, stored.artist_ids, stored.display) == (
        names,
        ids,
        display,
    )


@pytest.mark.parametrize("lost", ["name", "id", "display", "version"])
def test_a_partial_or_misordered_save_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lost: str
):
    import beatneat.audio.id3_writer as writer

    song = _song(tmp_path / "song.mp3", "id3v24")
    original = song.read_bytes()
    staged = tmp_path / "stage"
    save = writer._save_rewritten_tags

    def damage(tags, path, values, v1_comment):
        save(tags, path, values, v1_comment)
        stored = ID3(path, translate=False)
        if lost == "name":
            stored["TXXX:ARTISTS"].text.pop()
        if lost == "id":
            stored["TXXX:MusicBrainz Artist Id"].text.reverse()
        if lost == "display":
            stored["TPE1"].text.append("Other")
        stored.save(path, v2_version=3 if lost == "version" else 4, v23_sep=None)

    monkeypatch.setattr(writer, "_save_rewritten_tags", damage)
    with pytest.raises(ID3WriteError):
        stage_id3_copy(song, staged, _values(song_artists=_plan("id3v24")))
    assert song.read_bytes() == original and not staged.exists()
