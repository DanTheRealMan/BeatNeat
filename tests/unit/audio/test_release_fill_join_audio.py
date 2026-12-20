"""The partial writer shares both sets of format safeguards with Review."""

import pytest
from mutagen.apev2 import APEv2
from mutagen.id3 import ID3
from tests.unit.audio.test_disc_title_writers import _file
from tests.unit.audio.test_release_fill_write import _values

from beatneat.audio.disc_titles import read_disc_title
from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.sort_names import read_sort_names
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.domain.tag_editor import TagPatch


@pytest.mark.parametrize(
    "suffix", [".mp3", ".mp2", ".flac", ".m4a", ".mp4", ".ogg", ".opus", ".ape"]
)
def test_fill_only_the_checked_empty_fields_in_every_native_format(tmp_path, suffix):
    source = tmp_path / f"source{suffix}"
    kind, reader = _file(source)
    before = source.read_bytes()
    staged = tmp_path / f"stage{suffix}"
    fields = {"disc_title": ["Late takes"]}
    if suffix != ".ape":
        fields.update(artist_sort=["Pines, The"], album_artist_sort=["Alders, The"])
    patch = TagPatch.from_document({"release_fill": fields})
    stage_id3_copy(source, staged, _values(patch))
    assert read_disc_title(reader(staged), kind=kind) == "Late takes"
    assert media_audio_payload_digest(source) == media_audio_payload_digest(staged)
    assert source.read_bytes() == before
    if kind == "id3":
        assert ID3(source, translate=False).version == ID3(staged, translate=False).version
    if suffix != ".ape":
        names = read_sort_names(staged)
        assert names.artist_sort == ("Pines, The",) and names.album_artist_sort == ("Alders, The",)
    with pytest.raises((ID3WriteError, ValueError)):
        stage_id3_copy(staged, tmp_path / f"again{suffix}", _values(patch))


@pytest.mark.parametrize(
    "role,key",
    [
        ("disc_title", "DiscSubtitle"),
        ("artist_sort", "ArtistSort"),
        ("album_artist_sort", "AlbumArtistSort"),
    ],
)
def test_fill_refuses_a_personal_apev2_tag_on_mp3(tmp_path, role, key):
    source = tmp_path / "song.mp3"
    _file(source)
    tag = APEv2()
    tag[key] = "Personal"
    tag.save(source)
    before = source.read_bytes()
    patch = TagPatch.from_document({"release_fill": {role: ["New"]}})
    staged = tmp_path / "stage.mp3"
    with pytest.raises((ID3WriteError, ValueError)):
        stage_id3_copy(source, staged, _values(patch))
    assert source.read_bytes() == before and not staged.exists()


def test_fill_on_a_tagless_mp3_uses_the_ordinary_version(tmp_path):
    source = tmp_path / "song.mp3"
    source.write_bytes(mpeg_frames(layer=3))
    staged = tmp_path / "stage.mp3"
    patch = TagPatch.from_document(
        {"release_fill": {"disc_title": ["Late takes"], "artist_sort": ["Pines, The"]}}
    )
    stage_id3_copy(source, staged, _values(patch))
    assert ID3(staged, translate=False).version[1] == 3
    assert read_disc_title(ID3(staged, translate=False), kind="id3") == "Late takes"
    assert read_sort_names(staged).artist_sort == ("Pines, The",)
