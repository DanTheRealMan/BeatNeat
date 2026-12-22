"""Only an absent conductor can receive the approved, single recording credit."""

from __future__ import annotations

from pathlib import Path

import mutagen
import pytest
from mutagen.apev2 import APEv2
from mutagen.id3 import ID3, IPLS, TIPL, TMCL, TPE3, TXXX
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm
from tests.unit.audio.test_native_song_artist_tags import _FILES, _song
from tests.unit.audio.test_sort_names import _source

from beatneat.audio import synthetic_media
from beatneat.audio.id3_writer import ID3WriteError, _safe_output_version, read_id3v2_tag_bytes
from beatneat.audio.song_artists import keep_id3_version, read_song_artists

_NAME = "Été / 木星; Alba"
_MP4 = "----:com.apple.iTunes:CONDUCTOR"
_FORMATS = _FILES


@pytest.mark.parametrize(("suffix", "native"), _FORMATS)
def test_only_adds_one_native_conductor_and_rechecks_staged_copy(
    tmp_path: Path, suffix: str, native: str
) -> None:
    from beatneat.audio import conductor

    source = _song(tmp_path / ("source" + suffix), native, with_list=True)
    before = source.read_bytes()
    credit = read_song_artists(source)
    assert conductor.supports_conductor(source)
    assert conductor.read_conductor(source) == conductor.StoredConductor(native)
    expected = conductor.prepare_conductor(source, _NAME)
    assert expected == conductor.StoredConductor(native, _NAME)
    stage = tmp_path / "stage"
    stage.write_bytes(before)
    kind = "id3" if native.startswith("id3") else native
    if kind == "id3":
        version = 4 if native == "id3v24" else 3
        tags = ID3(stage, translate=False)
        pair = TIPL if version == 4 else IPLS
        people = [["producer", "Sunrise"], ["engineer", "Twilight"]]
        tags.add(pair(encoding=1, people=people))
        if version == 4:
            tags.add(TMCL(encoding=1, people=[["harp", "Snow"]]))
        keep_id3_version(tags, True)
        conductor.apply_conductor(tags, _NAME, kind=kind)
        assert _safe_output_version(tags) == version
        tags.save(stage, v2_version=version, v23_sep=None)
        tags = ID3(stage, translate=False)
        assert tags.version[1] == version
        assert tags["TPE3"].text == [_NAME]
        assert tags[pair.__name__].people == people
        if version == 4:
            assert tags["TMCL"].people == [["harp", "Snow"]]
        conductor.verify_rendered_conductor(expected, read_id3v2_tag_bytes(stage))
    else:
        audio = mutagen.File(stage)
        conductor.apply_conductor(audio.tags, _NAME, kind=kind)
        audio.save()
        tags = mutagen.File(stage).tags
        if native == "mp4":
            assert tags[_MP4] == [_NAME.encode()]
            assert tags[_MP4][0].dataformat == AtomDataType.UTF8
        else:
            assert tags["CONDUCTOR"] == [_NAME]
    conductor.require_conductor_written(tags, _NAME, kind=kind)
    conductor.verify_conductor(expected, stage, suffix=suffix)
    assert conductor.read_conductor(stage, suffix=suffix) == expected
    assert read_song_artists(stage, suffix=suffix) == credit
    assert source.read_bytes() == before
    with pytest.raises(ID3WriteError):
        conductor.apply_conductor(tags, _NAME, kind=kind)
    with pytest.raises(ID3WriteError):
        conductor.require_conductor_written(tags, "Other", kind=kind)
    with pytest.raises(ID3WriteError):
        conductor.verify_conductor(expected, source, suffix=suffix)
    stage = stage.rename(stage.with_suffix(suffix))
    with pytest.raises(ID3WriteError):
        conductor.prepare_conductor(stage, _NAME)


def _protected(path: Path) -> None:
    from beatneat.audio import conductor

    before = path.read_bytes()
    stored = conductor.read_conductor(path)
    assert stored.protected and stored.value is None
    with pytest.raises(ID3WriteError):
        conductor.prepare_conductor(path, _NAME)
    assert path.read_bytes() == before


@pytest.mark.parametrize("version", [None, 3, 4])
def test_new_and_existing_id3_tags_keep_the_expected_version(tmp_path: Path, version):
    from beatneat.audio import conductor

    song = tmp_path / "plain.mp3"
    if version:
        _source(song, version=version)
        tags = ID3(song, translate=False)
    else:
        song.write_bytes(synthetic_media.mpeg_frames(layer=3))
        tags = ID3()
    expected = conductor.prepare_conductor(song, _NAME)
    keep_id3_version(tags, True)
    conductor.apply_conductor(tags, _NAME, kind="id3")
    assert _safe_output_version(tags) == (version or 3)
    tags.save(song, v2_version=_safe_output_version(tags))
    conductor.verify_conductor(expected, song, suffix=".mp3")
    tags.save(song, v2_version=3 if version == 4 else 4)
    with pytest.raises(ID3WriteError):
        conductor.verify_conductor(expected, song, suffix=".mp3")
    with pytest.raises(ID3WriteError):
        conductor.verify_rendered_conductor(expected, read_id3v2_tag_bytes(song))


@pytest.mark.parametrize("pair", [IPLS, TIPL, TMCL])
def test_an_alternate_people_list_credit_blocks_in_memory_fill(pair):
    from beatneat.audio import conductor

    tags = ID3()
    tags.add(pair(encoding=1, people=[["harp", "Dawn"], ["conductor", "Sunset"]]))
    with pytest.raises(ID3WriteError):
        conductor.apply_conductor(tags, _NAME, kind="id3")
    assert tags[pair.__name__].people == [["harp", "Dawn"], ["conductor", "Sunset"]]
    assert "TPE3" not in tags


def test_conflicting_native_and_alternate_frames_do_not_pass_verification(tmp_path: Path):
    from beatneat.audio import conductor

    song = _source(tmp_path / "song.mp3", version=4)
    tags = ID3(song, translate=False)
    tags.add(TPE3(encoding=3, text=[_NAME]))
    tags.add(TXXX(encoding=3, desc="CONDUCTOR", text=[_NAME]))
    tags.save(song, v2_version=4)
    _protected(song)
    with pytest.raises(ID3WriteError):
        conductor.require_conductor_written(tags, _NAME, kind="id3")


def test_two_flac_comment_blocks_or_a_leading_id3_tag_are_ambiguous(tmp_path: Path):
    from mutagen.flac import FLAC, VCFLACDict

    song = _source(tmp_path / "song.flac")
    raw = song.read_bytes()
    tags = ID3()
    tags.add(TPE3(encoding=1, text=["Personal"]))
    tags.save(song, v2_version=3)
    _protected(song)
    song.write_bytes(raw)
    audio = FLAC(song)
    extra = VCFLACDict()
    extra["CONDUCTOR"] = ["Other"]
    audio.metadata_blocks.append(extra)
    audio.save()
    _protected(song)


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize("role", ["custom", "pair", "ape", "duplicate", "unreadable", "zero"])
def test_raw_frames_and_personal_credits_are_occupied(tmp_path: Path, version: int, role: str):
    song = _song(tmp_path / "song.mp3", f"id3v2{version}")
    if role == "ape":
        extra = APEv2()
        extra["Conductor"] = "Other"
        extra.save(song)
    elif role in {"pair", "custom"}:
        tags = ID3(song, translate=False)
        if role == "pair":
            factory = TIPL if version == 4 else IPLS
            tags.add(factory(encoding=1, people=[["Conductor", "Other"]]))
        else:
            tags.add(TXXX(encoding=1, desc="Conductor Name", text=["Other"]))
        tags.save(song, v2_version=version)
    else:
        # Mutagen normally merges identical frames and drops invalid text frames.
        payload = {"duplicate": b"\x00Other", "unreadable": b"\x01", "zero": b""}[role]
        frame = b"TPE3" + len(payload).to_bytes(4, "big") + b"\0\0" + payload
        extra = frame * (2 if role == "duplicate" else 1)
        data = song.read_bytes()
        end = len(read_id3v2_tag_bytes(song))
        assert data[end - len(extra) : end] == bytes(len(extra))
        song.write_bytes(data[:10] + extra + data[10 : end - len(extra)] + data[end:])
    _protected(song)
    if role == "ape":
        from beatneat.audio.conductor import read_conductor

        assert read_conductor(song).conflict == "apev2"


@pytest.mark.parametrize("issue", ["double", "v22", "extended", "truncated", "malformed", "flags"])
def test_unsafe_or_ambiguous_headers_do_not_authorize_an_addition(tmp_path: Path, issue: str):
    song = _song(tmp_path / "source.mp2", "id3v24")
    data = song.read_bytes()
    song.write_bytes(
        {
            "double": read_id3v2_tag_bytes(song) + data,
            "v22": b"ID3\x02" + data[4:],
            "extended": data[:5] + b"\x40" + data[6:],
            "truncated": data[:23],
            "malformed": data[:6] + b"\x80" + data[7:],
            "flags": data[:5] + b"\x10" + data[6:],
        }[issue]
    )
    _protected(song)


@pytest.mark.parametrize("suffix", [".flac", ".ogg", ".opus", ".mp4", ".m4a"])
@pytest.mark.parametrize("issue", ["alias", "list", "empty", "role"])
def test_alternate_or_multiple_credits_survive(tmp_path: Path, suffix: str, issue: str):
    mp4 = suffix in {".mp4", ".m4a"}
    song = _song(tmp_path / ("source" + suffix), "mp4" if mp4 else "vorbis")
    audio = mutagen.File(song)
    key, values = {
        "alias": ("Conductor_Name", ["Custom"]),
        "list": ("CONDUCTOR", ["Other", "Other"]),
        "empty": ("CONDUCTOR", [""]),
        "role": ("PERFORMER", ["Other (conductor)"]),
    }[issue]
    if mp4:
        audio["----:com.apple.iTunes:" + key] = [MP4FreeForm(v.encode()) for v in values]
    else:
        audio[key] = values
    audio.save()
    _protected(song)
    if issue == "role":
        from beatneat.audio.conductor import read_conductor

        assert read_conductor(song).conflict == "performer"


@pytest.mark.parametrize(
    ("suffix", "native", "field"),
    [
        (".flac", "vorbis", "CONDUCTEDBY"),
        (".ogg", "vorbis", "CONDUCTEDBY"),
        (".opus", "vorbis", "CONDUCTEDBY"),
        (".m4a", "mp4", "----:com.apple.iTunes:conductor"),
    ],
)
def test_alternate_conductor_field_is_named_without_exposing_its_value(
    tmp_path: Path, suffix: str, native: str, field: str
) -> None:
    from beatneat.audio.conductor import read_conductor
    from beatneat.domain.conductor import ConductorPlan

    song = _song(tmp_path / ("source" + suffix), native)
    audio = mutagen.File(song)
    audio[field] = [MP4FreeForm(b"Other")] if native == "mp4" else ["Other"]
    audio.save()
    _protected(song)
    stored = read_conductor(song)
    plan = ConductorPlan("conflict", stored.native, conflict=stored.conflict)
    assert plan.other_field == field and f"({field})" in plan.reason
    assert "Other" not in plan.reason


@pytest.mark.parametrize(
    "issue", ["alias", "binary", "bad_text", "version", "duplicate", "empty_duplicate", "damaged"]
)
def test_mp4_needs_a_single_readable_freeform_tag(tmp_path: Path, issue: str):
    song = _song(tmp_path / "source.m4a", "mp4")
    audio = MP4(song)
    key = _MP4.lower() if issue == "alias" else _MP4
    data = b"\xff" if issue == "bad_text" else b"Other"
    flags = AtomDataType.IMPLICIT if issue == "binary" else AtomDataType.UTF8
    audio[key] = [MP4FreeForm(data, dataformat=flags, version=int(issue == "version"))]
    if "duplicate" in issue:
        extra = [] if issue == "empty_duplicate" else [MP4FreeForm(data)]
        audio[_MP4.replace("CONDUCTOR", "DUPLICATE")] = extra
    audio.save()
    if "duplicate" in issue:
        song.write_bytes(song.read_bytes().replace(b"DUPLICATE", b"CONDUCTOR"))
    if issue == "damaged":
        # Mutagen accepts this freeform tag even though its name atom is missing.
        marker = b"name" + bytes(4) + b"CONDUCTOR"
        song.write_bytes(song.read_bytes().replace(marker, b"junk" + marker[4:]))
    _protected(song)


@pytest.mark.parametrize("bad", ["", " Other", "A\0B", "A\nB", "\ufffd", "\ud800", "X" * 501])
def test_invalid_names_never_change_the_tag(tmp_path: Path, bad: str) -> None:
    from beatneat.audio import conductor

    song = _song(tmp_path / "source.mp3", "id3v23")
    tags = ID3(song, translate=False)
    with pytest.raises(ID3WriteError):
        conductor.prepare_conductor(song, bad)
    with pytest.raises(ID3WriteError):
        conductor.apply_conductor(tags, bad, kind="id3")
    assert "TPE3" not in tags


def test_unsupported_media_and_bad_rehearsal_are_refused(tmp_path: Path) -> None:
    from beatneat.audio import conductor

    path = tmp_path / "none.wav"
    assert not conductor.supports_conductor(path)
    assert conductor.read_conductor(path).native == "unsupported"
    assert conductor.read_conductor(tmp_path / "missing.mp3").protected
    with pytest.raises(ID3WriteError):
        conductor.prepare_conductor(path, _NAME)
    with pytest.raises(ID3WriteError):
        conductor.apply_conductor({}, _NAME, kind="apev2")
    assert conductor.prepare_conductor(path, None) is None
    conductor.verify_conductor(None, path, suffix=".wav")
    conductor.verify_rendered_conductor(None, b"")
    with pytest.raises(ID3WriteError):
        conductor.verify_rendered_conductor(conductor.StoredConductor("id3v23", _NAME), b"")


def test_generic_preservation_allows_only_the_exact_native_keys():
    from beatneat.audio.conductor import conductor_key

    for key in (
        "ID3:TPE3",
        "MP4:" + _MP4,
        "FLAC:VORBIS:CONDUCTOR",
        "OGG:VORBIS:Conductor",
        "OGG:OPUS:conductor",
    ):
        assert conductor_key(key)
    for key in (
        "ID3:TXXX:CONDUCTOR",
        "ID3:TIPL",
        "APE:CONDUCTOR",
        "MP4:" + _MP4.lower(),
        "OGG:OPUS:Conductor Name",
    ):
        assert not conductor_key(key)
