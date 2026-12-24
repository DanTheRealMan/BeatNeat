"""Only an absent orchestra or soloist field can receive the approved recording's credits."""

from __future__ import annotations

from pathlib import Path

import mutagen
import pytest
from mutagen.apev2 import APEv2
from mutagen.id3 import ID3, IPLS, TIPL, TMCL, TXXX
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm
from tests.unit.audio.test_native_song_artist_tags import _FILES, _song

from beatneat.audio import classical_credits as credits
from beatneat.audio.id3_writer import ID3WriteError, _safe_output_version, read_id3v2_tag_bytes
from beatneat.audio.song_artists import keep_id3_version, read_song_artists
from beatneat.domain.classical_credits import CreditPlan

_BAND = ("Lumen Harbor Orchestra",)
_SOLO = ("Ana Vale (violin)", "Bo Ström / 木星 (soprano vocals)")
_FREEFORM = "----:com.apple.iTunes:"


def _kind(native: str) -> str:
    return "id3" if native.startswith("id3") else native


@pytest.mark.parametrize(("suffix", "native"), _FILES)
@pytest.mark.parametrize(("role", "values"), [("orchestra", _BAND), ("soloists", _SOLO)])
def test_only_adds_one_native_field_and_rechecks_the_staged_copy(
    tmp_path: Path, suffix: str, native: str, role: str, values: tuple[str, ...]
) -> None:
    source = _song(tmp_path / ("source" + suffix), native, with_list=True)
    before = source.read_bytes()
    artists = read_song_artists(source)
    assert credits.supports_credits(source)
    assert credits.read_credit(role, source) == credits.StoredCredit(role, native)
    if role == "soloists" and native == "id3v23":
        # ID3v2.3 has no musician-credits frame. Its IPLS list mixes in other people.
        with pytest.raises(ID3WriteError):
            credits.prepare_credit(source, role, values)
        tags = ID3(source, translate=False)
        with pytest.raises(ID3WriteError):
            credits.apply_credit(tags, role, values, kind="id3")
        assert source.read_bytes() == before
        return
    expected = credits.prepare_credit(source, role, values)
    assert expected == credits.StoredCredit(role, native, values)
    stage = tmp_path / "stage"
    stage.write_bytes(before)
    kind = _kind(native)
    if kind == "id3":
        version = 4 if native == "id3v24" else 3
        tags = ID3(stage, translate=False)
        pair = TIPL if version == 4 else IPLS
        tags.add(pair(encoding=1, people=[["producer", "Sunrise"]]))
        # The shared writer keeps v2.4 for a separate artist list or for soloists.
        keep_id3_version(tags, True)
        credits.apply_credit(tags, role, values, kind=kind)
        assert _safe_output_version(tags) == version
        tags.save(stage, v2_version=version, v23_sep=None)
        tags = ID3(stage, translate=False)
        assert tags.version[1] == version
        if role == "orchestra":
            assert tags["TXXX:ORCHESTRA"].text == list(values)
        else:
            assert tags["TMCL"].people == [
                ["violin", "Ana Vale"],
                ["soprano vocals", "Bo Ström / 木星"],
            ]
        assert tags[pair.__name__].people == [["producer", "Sunrise"]]
        credits.verify_rendered_credits((expected,), read_id3v2_tag_bytes(stage))
    else:
        audio = mutagen.File(stage)
        credits.apply_credit(audio.tags, role, values, kind=kind)
        audio.save()
        tags = mutagen.File(stage).tags
        name = "ORCHESTRA" if role == "orchestra" else "PERFORMER"
        if native == "mp4":
            assert tags[_FREEFORM + name] == [value.encode() for value in values]
            assert all(item.dataformat == AtomDataType.UTF8 for item in tags[_FREEFORM + name])
        else:
            assert tags[name] == list(values)
    credits.require_credit_written(tags, role, values, kind=kind)
    credits.verify_credits((expected,), stage, suffix=suffix)
    assert read_song_artists(stage, suffix=suffix) == artists
    assert source.read_bytes() == before
    with pytest.raises(ID3WriteError):
        credits.apply_credit(tags, role, values, kind=kind)
    with pytest.raises(ID3WriteError):
        credits.require_credit_written(tags, role, ("Other (cello)",), kind=kind)
    with pytest.raises(ID3WriteError):
        credits.verify_credits((expected,), source, suffix=suffix)
    stage = stage.rename(stage.with_suffix(suffix))
    with pytest.raises(ID3WriteError):
        credits.prepare_credit(stage, role, values)


def _blocked(path: Path, role: str, conflict: str | None) -> None:
    before = path.read_bytes()
    stored = credits.read_credit(role, path)
    assert stored.protected and not stored.values
    assert stored.conflict == conflict
    with pytest.raises(ID3WriteError):
        credits.prepare_credit(path, role, _BAND if role == "orchestra" else _SOLO)
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("frame", "role", "conflict", "field"),
    [
        (TMCL(encoding=1, people=[["orchestra", "Lumen"]]), "orchestra", "tmcl", "TMCL"),
        (TIPL(encoding=1, people=[["Ensemble", "Lumen"]]), "orchestra", "tipl", "TIPL"),
        (TXXX(encoding=1, desc="ENSEMBLE", text=["Lumen"]), "orchestra", "ensemble", "ENSEMBLE"),
        (
            TXXX(encoding=1, desc="Orchestra", text=["Lumen"]),
            "orchestra",
            "alias_orchestra",
            "TXXX:ORCHESTRA",
        ),
        (
            TXXX(encoding=1, desc="PERFORMER", text=["Lumen (orchestra)"]),
            "orchestra",
            "txxx_performer",
            "TXXX:PERFORMER",
        ),
        (
            TXXX(encoding=1, desc="PERFORMER", text=["Ana (violin)"]),
            "soloists",
            "alias_performer",
            "TXXX:PERFORMER",
        ),
        (
            TXXX(encoding=1, desc="Soloists", text=["Ana (violin)"]),
            "soloists",
            "alias_soloists",
            "TXXX:SOLOISTS",
        ),
        (
            TXXX(encoding=1, desc="MUSICIAN CREDITS", text=["Ana (violin)"]),
            "soloists",
            "alias_musiciancredits",
            "TXXX:MUSICIAN CREDITS",
        ),
        (IPLS(encoding=1, people=[["violin", "Ana"]]), "soloists", "ipls", "IPLS"),
    ],
)
def test_another_id3_credit_is_named_and_kept(tmp_path, frame, role, conflict, field) -> None:
    path = _song(tmp_path / "song.mp3", "id3v24")
    tags = ID3(path, translate=False)
    tags.add(frame)
    tags.save(path, v2_version=4)
    _blocked(path, role, conflict)
    plan = CreditPlan(role, "conflict", "id3v24", conflict=conflict)
    assert plan.other_field == field and field in plan.reason


@pytest.mark.parametrize(
    ("key", "value", "role", "conflict"),
    [
        ("ENSEMBLE", "Lumen", "orchestra", "ensemble"),
        ("PERFORMER", "Lumen (Orchestra)", "orchestra", "performer"),
        ("PERFORMING ORCHESTRA", "Lumen", "orchestra", "alias_performingorchestra"),
        ("SOLOISTS", "Ana", "soloists", "alias_soloists"),
    ],
)
def test_another_vorbis_credit_is_named_and_kept(tmp_path, key, value, role, conflict) -> None:
    path = _song(tmp_path / "song.flac", "vorbis")
    audio = mutagen.File(path)
    audio[key] = [value]
    audio.save()
    _blocked(path, role, conflict)
    # A Vorbis comment is named as a comment, never as an ID3 frame.
    assert CreditPlan(role, "conflict", "vorbis", conflict=conflict).other_field == key


def test_existing_values_stay_and_are_reported(tmp_path) -> None:
    path = _song(tmp_path / "song.flac", "vorbis")
    audio = mutagen.File(path)
    audio["ORCHESTRA"] = ["Personal Orchestra"]
    audio["PERFORMER"] = ["Ana (violin)", "Lumen (orchestra)"]
    audio.save()
    assert credits.read_credit("soloists", path).values == ("Ana (violin)", "Lumen (orchestra)")
    assert credits.read_credit("orchestra", path).conflict == "performer"
    audio["PERFORMER"] = ["Ana (violin)"]
    audio.save()
    assert credits.read_credit("orchestra", path).values == ("Personal Orchestra",)
    song = _song(tmp_path / "song.mp3", "id3v23")
    tags = ID3(song, translate=False)
    tags.add(TMCL(encoding=1, people=[["piano", "Cy"]]))
    tags.save(song, v2_version=3)
    assert credits.read_credit("soloists", song) == credits.StoredCredit(
        "soloists", "id3v23", ("Cy (piano)",)
    )


def test_duplicate_or_damaged_fields_are_never_written(tmp_path) -> None:
    flac = _song(tmp_path / "song.flac", "vorbis")
    audio = mutagen.File(flac)
    audio["ORCHESTRA"] = ["One", "Two"]
    audio.save()
    _blocked(flac, "orchestra", None)
    m4a = _song(tmp_path / "song.m4a", "mp4")
    audio = MP4(m4a)
    audio[_FREEFORM + "orchestra"] = [MP4FreeForm(b"Lumen")]
    audio.save()
    _blocked(m4a, "orchestra", "mp4_lowercase")
    mp3 = _song(tmp_path / "ape.mp3", "id3v24")
    ape = APEv2()
    ape["Performer"] = "Ana (violin)"
    ape.save(mp3)
    _blocked(mp3, "soloists", "apev2")
    two = _song(tmp_path / "two.mp3", "id3v24")
    tags = ID3(two, translate=False)
    tags.add(TXXX(encoding=1, desc="ORCHESTRA", text=["One", "Two"]))
    tags.save(two, v2_version=4)
    _blocked(two, "orchestra", None)


def test_planned_pairs_and_keys_cover_only_the_native_fields() -> None:
    assert credits.credit_key("orchestra", "ID3:TXXX:ORCHESTRA")
    assert credits.credit_key("orchestra", "FLAC:VORBIS:orchestra")
    assert credits.credit_key("soloists", "MP4:----:com.apple.iTunes:PERFORMER")
    assert credits.credit_key("soloists", "ID3:TMCL")
    assert not credits.credit_key("soloists", "ID3:TIPL")
    assert not credits.credit_key("orchestra", "ID3:TXXX:ENSEMBLE")
