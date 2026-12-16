"""Custom tag patches use native text keys and preserve all other tag data."""

from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.apev2 import APEBinaryValue, APEv2
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TIT2, TXXX
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm

from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values, stage_id3_copy
from beatneat.audio.synthetic_media import mpeg_frames, write_ape, write_flac, write_m4a
from beatneat.audio.tag_preservation import capture, compare, metadata_scope
from beatneat.domain.tag_editor import TagPatch

_MP4_PREFIX = "----:com.apple.iTunes:"
_NAME = "ShelfCode"
_UNSELECTED = "ShelfNote"
_BEFORE = "Cabinet A"
_AFTER = "Étage supérieur"
_EMPTY = ManagedID3Values(None, None, None, None, None, None, None, None, None, None)


def _tagged_file(path: Path) -> None:
    if path.suffix == ".mp3":
        path.write_bytes(mpeg_frames(layer=3))
        tag = ID3()
        tag.add(TIT2(encoding=3, text=["Track title"]))
        tag.add(TXXX(encoding=3, desc=_NAME, text=[_BEFORE]))
        tag.add(TXXX(encoding=3, desc=_UNSELECTED, text=["Leave this comment alone"]))
        tag.save(path)
    elif path.suffix == ".flac":
        write_flac(
            path, comments={"TITLE": ["Track title"], _NAME: [_BEFORE], _UNSELECTED: ["Keep"]}
        )
    elif path.suffix == ".m4a":
        write_m4a(path)
        audio = MP4(path)
        if audio.tags is None:
            audio.add_tags()
        assert audio.tags is not None
        audio.tags[_MP4_PREFIX + _NAME] = [MP4FreeForm(_BEFORE.encode("utf-8"))]
        audio.tags[_MP4_PREFIX + _UNSELECTED] = [MP4FreeForm(b"Keep")]
        audio.save()
    else:
        write_ape(path, tags={"Title": "Track title", _NAME: _BEFORE, _UNSELECTED: "Keep"})


def _selected_native_values(path: Path) -> list[tuple[str, ...]]:
    requested = _NAME.casefold()
    if path.suffix == ".mp3":
        return [
            tuple(frame.text)
            for frame in ID3(path).getall("TXXX")
            if frame.desc.casefold() == requested
        ]
    if path.suffix == ".flac":
        return [
            tuple(values) for name, values in FLAC(path).items() if name.casefold() == requested
        ]
    if path.suffix == ".m4a":
        return [
            tuple(value.decode("utf-8") for value in values)
            for name, values in MP4(path).items()
            if name.startswith(_MP4_PREFIX)
            and name.removeprefix(_MP4_PREFIX).casefold() == requested
        ]
    return [tuple(value) for name, value in APEv2(path).items() if name.casefold() == requested]


@pytest.mark.parametrize("suffix", [".mp3", ".flac", ".m4a", ".ape"])
def test_custom_patch_writes_one_native_text_field_case_insensitively(
    tmp_path: Path, suffix: str
) -> None:
    source = tmp_path / ("source" + suffix)
    stage = tmp_path / ("stage" + suffix)
    _tagged_file(source)
    original = source.read_bytes()
    assert _selected_native_values(source) == [(_BEFORE,)]

    patch = TagPatch.from_document({f"custom:{_NAME.lower()}": [_AFTER]})
    managed = replace(_EMPTY, tag_patch=patch)
    stage_id3_copy(source, stage, managed)

    assert _selected_native_values(stage) == [(_AFTER,)]
    assert not compare(capture(source), capture(stage), metadata_scope(managed))
    assert source.read_bytes() == original


def test_native_id3_case_collision_refuses_without_a_staged_file(tmp_path: Path) -> None:
    source = tmp_path / "duplicate.mp3"
    stage = tmp_path / "stage.mp3"
    _tagged_file(source)
    tags = ID3(source)
    tags.add(TXXX(encoding=3, desc=_NAME.lower(), text=["Another shelf"]))
    tags.save(source)
    assert sorted(_selected_native_values(source)) == [("Another shelf",), (_BEFORE,)]
    original = source.read_bytes()

    patch = TagPatch.from_document({f"custom:{_NAME}": [_AFTER]})
    with pytest.raises(ID3WriteError, match=r"(?i)ambiguous|duplicate|more than one"):
        stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))

    assert source.read_bytes() == original
    assert not stage.exists()


@pytest.mark.parametrize("suffix", [".m4a", ".ape"])
def test_native_binary_value_refuses_custom_text_replacement(tmp_path: Path, suffix: str) -> None:
    source = tmp_path / ("source" + suffix)
    stage = tmp_path / ("stage" + suffix)
    _tagged_file(source)
    payload = b"\xff\x00opaque"
    if suffix == ".ape":
        tags = APEv2(source)
        tags[_NAME] = APEBinaryValue(payload)
        tags.save(source)
        assert isinstance(APEv2(source)[_NAME], APEBinaryValue)
    else:
        audio = MP4(source)
        audio[_MP4_PREFIX + _NAME] = [MP4FreeForm(payload, dataformat=AtomDataType.IMPLICIT)]
        audio.save()
        (atom,) = MP4(source)[_MP4_PREFIX + _NAME]
        assert atom.dataformat == AtomDataType.IMPLICIT
    original = source.read_bytes()

    patch = TagPatch.from_document({f"custom:{_NAME}": [_AFTER]})
    with pytest.raises(ID3WriteError, match=r"(?i)binary|non-text|not text"):
        stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))

    assert source.read_bytes() == original
    assert not stage.exists()


def test_id3_patch_preserves_the_same_name_in_a_native_ape_trailer(tmp_path: Path) -> None:
    source = tmp_path / "dual-tags.mp3"
    stage = tmp_path / "stage.mp3"
    _tagged_file(source)
    trailer = APEv2()
    trailer[_NAME] = "An independent APE item"
    trailer.save(source)
    original = source.read_bytes()

    patch = TagPatch.from_document({f"custom:{_NAME}": [_AFTER]})
    stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))

    assert _selected_native_values(stage) == [(_AFTER,)]
    assert str(APEv2(stage)[_NAME]) == "An independent APE item"
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    "invalid_name", ["tItLe", "ReplayGain_Track_Gain", "MusicBrainz_TrackId", "Shel\x00f"]
)
def test_custom_patch_validates_names_at_the_manifest_boundary(invalid_name: str) -> None:
    assert TagPatch.from_document({f"custom:{_NAME}": [_AFTER]}).fields
    with pytest.raises(ValueError):
        TagPatch.from_document({f"custom:{invalid_name}": [_AFTER]})


def test_the_native_reader_marks_case_conflicts_without_changing_them() -> None:
    from beatneat.audio.tag_editor import read_native_custom_text

    tags = ID3()
    tags.add(TXXX(encoding=3, desc="Custom Index", text=["First"]))
    tags.add(TXXX(encoding=3, desc="custom index", text=["Second"]))
    values = read_native_custom_text("id3", tags)

    assert len(values) == 1
    assert next(iter(values.values())) == ("Cannot display this value",)
    assert {str(frame.text[0]) for frame in tags.getall("TXXX")} == {"First", "Second"}
