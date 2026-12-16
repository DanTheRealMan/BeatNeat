"""Tag editor patches write only the previewed fields using the standard staged writer."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TRCK, TXXX, USLT
from mutagen.mp4 import MP4

from beatneat.application.mutation_plan import (
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values, stage_id3_copy
from beatneat.audio.synthetic_media import (
    mpeg_frames,
    write_flac,
    write_m4a,
    write_ogg_opus,
    write_ogg_vorbis,
)
from beatneat.audio.tag_editor import apply_id3_patch, read_editable_tags
from beatneat.audio.tag_preservation import id3v1_trailer
from beatneat.domain.tag_editor import TagPatch


@pytest.mark.parametrize("label", [None, "MP3 Cleaner", "Translation"])
def test_new_plain_lyrics_get_the_new_name_but_existing_labels_survive(label: str | None) -> None:
    tags = ID3()
    tags.add(TXXX(encoding=3, desc="My field", text=["mine"]))
    if label is not None:
        tags.add(USLT(encoding=3, desc=label, text="Old", lang="eng"))
    apply_id3_patch(tags, TagPatch.from_mapping({"lyrics": ("New lyrics",)}))
    (frame,) = tags.getall("USLT")
    assert frame.desc == (label or "BeatNeat")
    assert frame.lang == ("eng" if label is not None else "und")
    assert frame.text == "New lyrics" and tags["TXXX:My field"].text == ["mine"]


_EMPTY = ManagedID3Values(None, None, None, None, None, None, None, None, None, None)


def _mp3(path: Path) -> Path:
    path.write_bytes(mpeg_frames(layer=3))
    tag = ID3()
    tag.add(TIT2(encoding=3, text=["Synthetic title"]))
    tag.add(TPE1(encoding=3, text=["Artist One", "Artist Two"]))
    tag.add(TALB(encoding=3, text=["Synthetic album"]))
    tag.add(TRCK(encoding=3, text=["3/10"]))
    tag.add(TXXX(encoding=3, desc="private", text=["One", "Two"]))
    tag.save(path, v1=2)
    return path


def test_exact_patch_leaves_unselected_tags_audio_and_legacy_trailer_intact(
    tmp_path: Path,
) -> None:
    source = _mp3(tmp_path / "track.mp3")
    stage = tmp_path / "track.stage.mp3"
    original = source.read_bytes()
    baseline = read_editable_tags(source)
    patch = TagPatch.from_mapping({"title": ("New title",)})
    values = replace(_EMPTY, tag_patch=patch)

    stage_id3_copy(source, stage, values)
    assert read_editable_tags(stage) == {**baseline, "title": ("New title",)}
    assert ID3(stage)["TPE1"].text == ["Artist One", "Artist Two"]
    assert ID3(stage)["TXXX:private"].text == ["One", "Two"]
    assert id3v1_trailer(source) == id3v1_trailer(stage)
    assert source.read_bytes() == original


def test_manifest_binds_patch_and_disallows_path_or_unreviewed_changes(tmp_path: Path) -> None:
    library = tmp_path / "library"
    patch = TagPatch.from_mapping({"title": ("New title",)})
    values = replace(_EMPTY, tag_patch=patch)
    args = dict(
        decision_id="synthetic-confirmation",
        source=SourceIdentity(library / "clip.mp3", 42, 98765, "a" * 64),
        managed_values=values,
        library_root=library,
        backup_root=tmp_path / "recovery",
    )
    manifest = build_mutation_manifest(**args, target_relative_path=PureWindowsPath("clip.mp3"))
    document = serialize_mutation_manifest(manifest)
    assert deserialize_mutation_manifest(document) == manifest
    with pytest.raises(ValueError, match="tampered"):
        deserialize_mutation_manifest(document.replace("New title", "Different title"))
    with pytest.raises(ValueError, match="exact source path"):
        build_mutation_manifest(**args, target_relative_path=PureWindowsPath("other.mp3"))
    with pytest.raises(ValueError, match=r"only.*selected"):
        replace(values, composer="Unreviewed composer")


@pytest.mark.parametrize(
    ("suffix", "factory"),
    [(".flac", write_flac), (".ogg", write_ogg_vorbis), (".opus", write_ogg_opus)],
)
def test_vorbis_patch_keeps_native_multivalue_credits_and_comments(
    tmp_path, suffix, factory
) -> None:
    source = factory(
        tmp_path / ("source" + suffix),
        comments={"TITLE": ["Before"], "ARTIST": ["One", "Two"], "PRIVATE": ["keep"]},
    )
    stage = source.with_name("stage" + suffix)
    patch = TagPatch.from_mapping({"title": ("After",), "genre": ("Folk", "Jazz")})
    from beatneat.audio.tag_preservation import capture

    prior = capture(source)
    stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))
    assert read_editable_tags(stage)["title"] == ("After",)
    assert read_editable_tags(stage)["genre"] == ("Folk", "Jazz")
    assert read_editable_tags(stage)["artist"] == ("One", "Two")
    assert [item for item in capture(stage).items if item.key.endswith(":PRIVATE")] == [
        item for item in prior.items if item.key.endswith(":PRIVATE")
    ]


def test_mp4_patch_keeps_private_atoms_and_writes_exact_lists(tmp_path: Path) -> None:
    from beatneat.audio.tag_preservation import capture

    source = write_m4a(tmp_path / "source.m4a")
    audio = MP4(source)
    if audio.tags is None:
        audio.add_tags()
    assert audio.tags is not None
    audio.tags["©nam"] = ["Before"]
    audio.tags["©ART"] = ["One", "Two"]
    audio.tags["©cmt"] = ["private"]
    audio.save()
    stage = tmp_path / "stage.m4a"
    patch = TagPatch.from_mapping({"title": ("After",), "genre": ("Folk", "Jazz")})
    prior = capture(source)
    stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))
    assert read_editable_tags(stage)["title"] == ("After",)
    assert read_editable_tags(stage)["genre"] == ("Folk", "Jazz")
    assert read_editable_tags(stage)["artist"] == ("One", "Two")
    assert [item for item in capture(stage).items if item.key.endswith(":©cmt")] == [
        item for item in prior.items if item.key.endswith(":©cmt")
    ]


def test_clear_removes_only_selected_id3v1_fallback_field(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "track.mp3")
    stage = tmp_path / "stage.mp3"
    trailer = id3v1_trailer(source)
    assert trailer is not None and b"Synthetic album" in trailer[63:93]
    patch = TagPatch.from_mapping({"album": ()})
    stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))
    assert read_editable_tags(stage)["album"] == ()
    assert id3v1_trailer(source) == trailer
    assert id3v1_trailer(stage) == trailer[:63] + bytes(30) + trailer[93:]


def _native_sources(tmp_path: Path, suffix: str) -> Path:
    from tests.unit.audio.test_native_audio_formats import _aiff, _dsf, _wavpack

    from beatneat.audio.synthetic_media import write_ape, write_dff, write_wav, write_wma

    source = tmp_path / ("source" + suffix)
    if suffix == ".wav":
        return write_wav(
            source,
            info={"INAM": "Before", "IART": "Test", "ISFT": "Keep"},
            tags={"title": "Before", "Private": "Keep"},
        )
    if suffix == ".wma":
        return write_wma(source, tags={"Title": "Before", "Author": "Test", "Private": "Keep"})
    if suffix == ".ape":
        return write_ape(source, tags={"Title": "Before", "Artist": "Test", "Private": "Keep"})
    if suffix == ".aiff":
        return _aiff(source, tags=True)
    if suffix == ".dff":
        return write_dff(source, tags={"title": "Before", "artist": "Test", "Private": "Keep"})
    return {".dsf": _dsf, ".wv": _wavpack}[suffix](source, tagged=True)


@pytest.mark.parametrize("suffix", [".ape", ".wma", ".aiff", ".dsf", ".dff", ".wav", ".wv"])
def test_native_container_patch_keeps_unselected_tag_values(tmp_path: Path, suffix: str) -> None:
    from beatneat.audio.tag_editor import tag_patch_scope
    from beatneat.audio.tag_preservation import capture, compare

    source = _native_sources(tmp_path, suffix)
    stage = tmp_path / ("stage" + suffix)
    before = source.read_bytes()
    patch = TagPatch.from_mapping({"title": ("New title",)})
    stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))
    assert read_editable_tags(stage)["title"] == ("New title",)
    assert not compare(capture(source), capture(stage), tag_patch_scope(patch))
    assert source.read_bytes() == before


def test_wav_patch_keeps_the_riff_info_list_in_step(tmp_path: Path) -> None:
    from beatneat.audio.wav_media import info_fields

    source = _native_sources(tmp_path, ".wav")
    stage = tmp_path / "stage.wav"
    original = source.read_bytes()
    patch = TagPatch.from_mapping({"title": ("New title",)})
    stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))
    assert info_fields(stage) == {"title": "New title", "artist": "Test"}
    assert read_editable_tags(stage)["artist"] == ("Test",)
    assert source.read_bytes() == original
