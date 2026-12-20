"""A saved disc title is already filled, regardless of which spelling wrote it."""

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TSST, TXXX

from beatneat.audio.synthetic_media import write_mp2


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize("frame", ["TSST", "DISCSUBTITLE", "Disc Subtitle", "DiscTitle"])
def test_either_frame_counts_as_filled(tmp_path: Path, version: int, frame: str) -> None:
    from beatneat.audio.disc_titles import disc_title_occupied, read_disc_title
    from beatneat.audio.tag_preservation import capture

    source = write_mp2(tmp_path / "track.mp2", tags={"title": "Sky"})
    tags = ID3(source, translate=False)
    text = ["夜の録音 • Night takes"]
    tags.add(
        TSST(encoding=1, text=text) if frame == "TSST" else TXXX(encoding=1, desc=frame, text=text)
    )
    tags.save(source, v2_version=version)
    before = source.read_bytes()
    assert disc_title_occupied(capture(source))
    assert read_disc_title(ID3(source, translate=False), kind="id3") == text[0]
    assert source.read_bytes() == before


def test_no_guess_for_two_different_titles(tmp_path: Path) -> None:
    from beatneat.audio.disc_titles import disc_title_occupied, read_disc_title
    from beatneat.audio.tag_preservation import capture

    source = write_mp2(tmp_path / "track.mp2", tags={"DISCSUBTITLE": "First"})
    tags = ID3(source, translate=False)
    tags.add(TSST(encoding=1, text=["Second"]))
    tags.save(source, v2_version=3)
    assert disc_title_occupied(capture(source))
    assert read_disc_title(ID3(source, translate=False), kind="id3") is None


@pytest.mark.parametrize(
    "key",
    [
        "ID3:unknown:TSST",
        "ID3:unknown:TXXX",
        "ID3:TXXX:Disc-Subtitle",
        "APE:Disc Subtitle",
        "FLAC:ID3v2",
        "FLAC:VORBIS:DiscTitle",
        "OGG:OPUS:disc_subtitle",
        "MP4:unparsed:----:com.apple.iTunes:DISCSUBTITLE",
    ],
)
def test_opaque_or_alternate_disc_title_is_protected(key: str) -> None:
    from beatneat.audio.disc_titles import disc_title_occupied
    from beatneat.audio.tag_preservation import TagItem, TagSnapshot

    assert disc_title_occupied(TagSnapshot("id3", unreadable=(TagItem(key, "unreadable"),)))


_FORMATS = [".mp3", ".mp2", ".flac", ".ogg", ".opus", ".ape", ".m4a", ".mp4"]
_TITLE = "Night Takes • 夜"
_RELEASE = "12345678-1234-4234-9234-123456789abc"


def _file(source: Path):
    from mutagen.apev2 import APEv2
    from mutagen.flac import FLAC
    from mutagen.mp4 import MP4
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis

    from beatneat.audio.synthetic_media import (
        write_ape,
        write_flac,
        write_m4a,
        write_ogg_opus,
        write_ogg_vorbis,
    )

    ext = source.suffix
    if ext in (".mp3", ".mp2"):
        write_mp2(source, layer=3 if ext == ".mp3" else 2, tags={"title": "Sky"})
        if ext == ".mp3":
            ID3(source, translate=False).save(source, v2_version=4)
        return "id3", lambda path: ID3(path, translate=False)
    if ext == ".ape":
        write_ape(source, tags={"Title": "Sky"})
        return "apev2", APEv2
    if ext in (".m4a", ".mp4"):
        write_m4a(source, title="Sky")
        return "mp4", lambda path: MP4(path).tags
    write, reader = {
        ".flac": (write_flac, FLAC),
        ".ogg": (write_ogg_vorbis, OggVorbis),
        ".opus": (write_ogg_opus, OggOpus),
    }[ext]
    write(source, comments={}) if ext == ".opus" else write(source)
    return "vorbis", lambda path: reader(path).tags


def _values():
    from dataclasses import replace

    from tests.unit.application.test_metadata_mutation import _managed_values

    from beatneat.domain.disc_titles import DiscTitlePlan

    return replace(
        _managed_values(), disc_total=2, disc_title=DiscTitlePlan("ready", _TITLE, _RELEASE)
    )


@pytest.mark.parametrize("ext", _FORMATS)
def test_checked_round_trip_and_refusal_to_overwrite(tmp_path, ext):
    from beatneat.audio.disc_titles import read_disc_title
    from beatneat.audio.id3_writer import ID3WriteError, rehearse_id3_write, stage_id3_copy
    from beatneat.audio.media import media_audio_payload_digest

    source = tmp_path / ("source" + ext)
    kind, reader = _file(source)
    target = tmp_path / ("target" + ext)
    original = source.read_bytes()
    before = media_audio_payload_digest(source)
    if kind == "id3":
        assert rehearse_id3_write(source, _values())
    stage_id3_copy(source, target, _values())
    tags = reader(target)
    assert read_disc_title(tags, kind=kind) == _TITLE
    if kind == "id3":
        assert tags.version == reader(source).version
        assert ("TSST" in tags) == (tags.version[1] == 4)
        assert ("TXXX:DISCSUBTITLE" in tags) == (tags.version[1] == 3)
    elif kind == "mp4":
        assert tags["----:com.apple.iTunes:DISCSUBTITLE"] == [_TITLE.encode()]
    else:
        assert list(tags["DISCSUBTITLE"]) == [_TITLE]
    assert media_audio_payload_digest(target) == before
    assert source.read_bytes() == original
    copy = tmp_path / ("again" + ext)
    with pytest.raises(ID3WriteError, match="disc title"):
        stage_id3_copy(target, copy, _values())
    assert not copy.exists()


def test_injected_wrong_native_title_cannot_pass_verification(tmp_path, monkeypatch):
    from beatneat.audio import disc_titles
    from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy

    source = tmp_path / "song.mp2"
    _file(source)
    target = tmp_path / "target.mp2"
    apply = disc_titles.apply_disc_title
    monkeypatch.setattr(
        disc_titles,
        "apply_disc_title",
        lambda tags, title, **kwargs: apply(tags, "Other", **kwargs),
    )
    with pytest.raises(ID3WriteError, match="disc title"):
        stage_id3_copy(source, target, _values())
    assert not target.exists()


def test_alternate_or_unreadable_slot_cannot_be_overwritten(tmp_path):
    from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy

    source = tmp_path / "song.mp2"
    write_mp2(source, tags={"Disc Title": "Existing"})
    target = tmp_path / "target.mp2"
    before = source.read_bytes()
    with pytest.raises(ID3WriteError, match="disc title"):
        stage_id3_copy(source, target, _values())
    assert not target.exists() and source.read_bytes() == before


def test_unknown_format_refuses_before_staging(tmp_path):
    from beatneat.audio.id3_writer import ID3WriteError, stage_id3_copy

    with pytest.raises(ID3WriteError, match="disc title"):
        stage_id3_copy(tmp_path / "song.wma", tmp_path / "target.wma", _values())


def test_disc_title_is_bound_to_the_immutable_review_plan(tmp_path):
    from dataclasses import replace
    from pathlib import PureWindowsPath

    from beatneat.application.metadata_mutation import capture_source_identity
    from beatneat.application.mutation_plan import (
        build_mutation_manifest,
        deserialize_mutation_manifest,
        serialize_mutation_manifest,
    )

    source = tmp_path / "library" / "song.mp2"
    source.parent.mkdir()
    _file(source)
    params = dict(
        decision_id="review",
        source=capture_source_identity(source),
        library_root=source.parent,
        target_relative_path=PureWindowsPath(source.name),
        backup_root=tmp_path / "backup",
    )
    old = build_mutation_manifest(managed_values=replace(_values(), disc_title=None), **params)
    assert '"disc_title":' not in serialize_mutation_manifest(old)
    planned = build_mutation_manifest(managed_values=_values(), **params)
    assert old.manifest_id != planned.manifest_id
    document = serialize_mutation_manifest(planned)
    assert deserialize_mutation_manifest(document) == planned
    with pytest.raises(ValueError):
        deserialize_mutation_manifest(document.replace("Night Takes", "Sunrise"))
    with pytest.raises(ValueError):
        replace(_values(), lyrics="Other fields must be untouched.")


@pytest.mark.parametrize("enabled", [True, False])
def test_an_existing_disc_title_does_not_change_the_ordinary_output_version(tmp_path, enabled):
    from dataclasses import replace

    from beatneat.audio.id3_writer import stage_id3_copy
    from beatneat.domain.disc_titles import DiscTitlePlan

    source = tmp_path / "song.mp3"
    _, reader = _file(source)
    filled = tmp_path / "filled.mp3"
    stage_id3_copy(source, filled, _values())
    target = tmp_path / "target.mp3"
    skip = DiscTitlePlan("present") if enabled else None
    stage_id3_copy(filled, target, replace(_values(), title="New title", disc_title=skip))
    assert reader(filled).version == (2, 4, 0)  # Only this write added the disc title.
    assert reader(target).version == (2, 3, 0)
    assert reader(target)["TSST"].text == [_TITLE]


def test_unsupported_native_writers_do_not_silently_ignore_a_requested_title(tmp_path):
    from beatneat.audio.asf_media import stage_asf_metadata_copy
    from beatneat.audio.id3_writer import ID3WriteError
    from beatneat.audio.matroska_media import MatroskaWriteError, _refuse_unsupported

    with pytest.raises(ID3WriteError, match="disc title"):
        stage_asf_metadata_copy(tmp_path / "track.wma", tmp_path / "new.wma", _values())
    with pytest.raises(MatroskaWriteError, match="disc title"):
        _refuse_unsupported(_values(), "MKA")


@pytest.mark.parametrize(
    "action", ["apply", "cover", "with_cover", "editor", "lyrics", "gain", "bpm"]
)
def test_an_existing_tsst_has_no_effect_on_other_writes(tmp_path, action, monkeypatch):
    from dataclasses import replace

    from tests.unit.audio.test_native_audio_formats import _PNG

    from beatneat.audio import id3_writer as writer
    from beatneat.audio import loudness_tags, musical_tags
    from beatneat.domain.loudness import LoudnessTags
    from beatneat.domain.musical_tag_values import MusicalTagValues
    from beatneat.domain.tag_editor import TagPatch

    source = tmp_path / "song.mp3"
    _, reader = _file(source)
    existing = reader(source)
    existing.add(TSST(encoding=1, text=[_TITLE]))
    existing.save(source, v2_version=4)
    cover = writer.EmbeddedArtwork(_PNG, "image/png")
    empty = writer.ManagedID3Values(*([None] * 10))
    values = {
        "editor": replace(empty, tag_patch=TagPatch.from_mapping({"title": ("Edited",)})),
        "lyrics": replace(empty, lyrics="Words"),
        "gain": replace(empty, loudness_tags=LoudnessTags.measured(-18, 0.8, reference_lufs=-18)),
        "bpm": replace(empty, musical_tags=MusicalTagValues(bpm=112)),
    }.get(action, replace(_values(), disc_title=None))

    def write(target):
        if action == "cover":
            writer.stage_artwork_copy(source, target, cover)
        else:
            writer.stage_id3_copy(
                source, target, values, artwork=cover if action == "with_cover" else None
            )
        return target.read_bytes()

    actual = write(tmp_path / "actual.mp3")
    # The ordinary ID3 policy for a file without mood or unknown frames is v2.3.
    for module in (writer, loudness_tags, musical_tags):
        monkeypatch.setattr(module, "_safe_output_version", lambda _tags: 3)
    expected = write(tmp_path / "ordinary.mp3")
    assert actual == expected
    assert reader(tmp_path / "actual.mp3")["TSST"].text == [_TITLE]


@pytest.mark.parametrize("ext", [".mp2", ".mp3"])
@pytest.mark.parametrize("field", ["DISCSUBTITLE", "Disc Title", "SET SUBTITLE", "TSST"])
def test_an_ape_title_on_an_mpeg_stream_blocks_the_id3_addition(tmp_path, ext, field):
    from mutagen.apev2 import APEv2

    from beatneat.audio.id3_writer import ID3WriteError, rehearse_id3_write, stage_id3_copy

    source = tmp_path / ("song" + ext)
    _file(source)
    ape = APEv2()
    ape[field] = "My disc title"
    ape.save(source)
    before = source.read_bytes()
    with pytest.raises(ID3WriteError, match="disc title"):
        rehearse_id3_write(source, _values())
    output = tmp_path / ("new" + ext)
    with pytest.raises(ID3WriteError, match="disc title"):
        stage_id3_copy(source, output, _values())
    assert not output.exists() and source.read_bytes() == before


@pytest.mark.parametrize("ext,layer", [(".mp2", 2), (".mp3", 3)])
def test_a_new_tag_gets_the_ordinary_version_and_preserves_an_unrelated_trailer(
    tmp_path, ext, layer
):
    from dataclasses import replace

    from mutagen.apev2 import APEv2

    from beatneat.audio.disc_titles import read_disc_title
    from beatneat.audio.id3_writer import rehearse_id3_write, stage_id3_copy

    source = write_mp2(tmp_path / ("bare" + ext), layer=layer)
    trailer = APEv2()
    trailer["Note"] = "Personal"
    trailer.save(source)
    before = source.read_bytes()
    reference = tmp_path / ("plain" + ext)
    output = tmp_path / ("filled" + ext)
    stage_id3_copy(source, reference, replace(_values(), disc_title=None))
    assert rehearse_id3_write(source, _values())
    stage_id3_copy(source, output, _values())
    tags = ID3(output, translate=False)
    assert tags.version == ID3(reference, translate=False).version == (2, 3, 0)
    assert "TXXX:DISCSUBTITLE" in tags and "TSST" not in tags
    assert read_disc_title(tags, kind="id3") == _TITLE
    assert str(APEv2(output)["Note"]) == "Personal"
    assert source.read_bytes() == before
