"""Every form entry must survive staging whole, including a month without a day."""

from dataclasses import replace

import pytest
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from tests.unit.audio.test_tag_editor_write import _EMPTY, _mp3

from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy
from beatneat.audio.synthetic_media import write_flac, write_m4a, write_ogg_vorbis
from beatneat.audio.tag_editor import read_editable_tags, require_tag_patch_written
from beatneat.domain.tag_editor import TagPatch


@pytest.mark.parametrize("kind", ["v23", "v24", "flac", "m4a", "ogg"])
@pytest.mark.parametrize("date", ["2009", "2009-03", "2009-03-21"])
def test_stage_keeps_the_exact_release_date(tmp_path, kind, date):
    if kind.startswith("v"):
        source = _mp3(tmp_path / "song.mp3")
        ID3(source).save(source, v2_version=int(kind[-1]), v23_sep=None)
    else:
        source = {"flac": write_flac, "m4a": write_m4a, "ogg": write_ogg_vorbis}[kind](
            tmp_path / ("song." + kind)
        )
    if kind == "m4a":
        # Start from a tagged MP4. Adding a new metadata handler is a separate change.
        audio = MP4(source)
        audio["©nam"] = ["Pier"]
        audio.save()
    stage = tmp_path / ("stage" + source.suffix)
    patch = TagPatch.from_mapping({"date": (date,)})
    original = source.read_bytes()
    before = read_editable_tags(source)
    stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))
    assert read_editable_tags(stage) == {**before, "date": (date,)}
    assert source.read_bytes() == original
    if date == "2009":
        longer = TagPatch.from_mapping({"date": ("2009-03",)})
        with pytest.raises(ID3WriteError, match="exact proposed date"):
            require_tag_patch_written(stage, longer, suffix=source.suffix)
