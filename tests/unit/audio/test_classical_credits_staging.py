"""Confirmed orchestra and soloist additions on the metadata and release-fill paths."""

import json
from dataclasses import replace
from pathlib import PureWindowsPath

import pytest
from mutagen.id3 import ID3, TIPL
from tests.unit.audio.test_native_song_artist_tags import _FILES, _song, _values

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import (
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.classical_credits import read_credit
from beatneat.audio.conductor import read_conductor
from beatneat.audio.id3_writer import ID3WriteError, rehearse_id3_write, stage_id3_copy
from beatneat.audio.song_artists import read_song_artists
from beatneat.domain.classical_credits import CreditPlan
from beatneat.domain.tag_editor import TagPatch

_ORCHESTRA = ("Lumen Harbor Orchestra",)
_SOLOISTS = ("Ana Vale (violin)", "Ben Ode (soprano vocals)")
_IDS = ("66666666-6666-4666-8666-666666666666",)
_PEOPLE = ("44444444-4444-4444-8444-444444444444", "55555555-5555-4555-8555-555555555555")


def ready(role, native, values=None):
    values = values or (_ORCHESTRA if role == "orchestra" else _SOLOISTS)
    return CreditPlan(
        role,
        "ready",
        native,
        recording_id="11111111-0000-4000-8000-000000000000",
        decision_id="test-decision",
        evidence_digest="c" * 64,
        has_work=True,
        artist_ids=_IDS if role == "orchestra" else _PEOPLE,
        values=values,
        approval="manual",
    )


def _patch(**fields):
    return TagPatch.from_document({"release_fill": {k: list(v) for k, v in fields.items()}})


@pytest.mark.parametrize(("suffix", "native"), [f for f in _FILES if f[1] != "id3v23"])
@pytest.mark.parametrize("fill", [True, False])
def test_both_credits_use_the_existing_stage_and_keep_other_names(tmp_path, suffix, native, fill):
    source = _song(tmp_path / ("original" + suffix), native, with_list=True)
    if native.startswith("id3"):
        tags = ID3(source, translate=False)
        tags.add(TIPL(encoding=1, people=[["producer", "Sunrise"]]))
        tags.save(source, v2_version=4)
    original = source.read_bytes()
    artists = read_song_artists(source)
    destination = tmp_path / "stage"
    values = _values(
        orchestra=ready("orchestra", native),
        soloists=ready("soloists", native),
        tag_patch=_patch(orchestra=_ORCHESTRA, soloists=_SOLOISTS) if fill else None,
    )
    if native.startswith("id3"):
        assert rehearse_id3_write(source, values)
    stage_id3_copy(source, destination, values)
    assert source.read_bytes() == original
    final = destination.with_suffix(suffix)
    destination.rename(final)
    assert read_credit("orchestra", final).values == _ORCHESTRA
    assert read_credit("soloists", final).values == _SOLOISTS
    assert read_credit("soloists", final).native == native
    assert read_song_artists(final) == artists
    assert read_conductor(final).value is None
    if native.startswith("id3"):
        tags = ID3(final, translate=False)
        assert tags.version[1] == 4
        assert tags["TIPL"].people == [["producer", "Sunrise"]]
    with pytest.raises(ID3WriteError):
        stage_id3_copy(final, destination, values)
    assert not destination.exists()


@pytest.mark.parametrize("suffix", [".mp3", ".mp2"])
def test_id3v23_gets_the_orchestra_but_never_soloists(tmp_path, suffix):
    source = _song(tmp_path / ("original" + suffix), "id3v23")
    with pytest.raises(ValueError):
        ready("soloists", "id3v23")
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, tmp_path / "s1", _values(soloists=ready("soloists", "id3v24")))
    assert not (tmp_path / "s1").exists()
    values = _values(orchestra=ready("orchestra", "id3v23"))
    assert rehearse_id3_write(source, values)
    stage_id3_copy(source, tmp_path / "s2", values)
    final = (tmp_path / "s2").rename(tmp_path / ("final" + suffix))
    assert read_credit("orchestra", final).values == _ORCHESTRA
    assert ID3(final, translate=False).version[1] == 3


def test_credits_cannot_escape_a_bound_fill_or_become_a_general_edit():
    band = ready("orchestra", "id3v24")
    with pytest.raises(ValueError):
        _values(tag_patch=_patch(orchestra=_ORCHESTRA))
    with pytest.raises(ValueError):
        _values(tag_patch=_patch(orchestra=("Other",)), orchestra=band)
    with pytest.raises(ValueError):
        _values(tag_patch=TagPatch.from_mapping({"genre": ["Folk"]}), orchestra=band)
    with pytest.raises(ValueError):
        _values(
            tag_patch=_patch(orchestra=_ORCHESTRA), orchestra=CreditPlan("orchestra", "unknown")
        )
    with pytest.raises(ValueError):
        _values(lyrics="Lyrics", soloists=ready("soloists", "vorbis"))
    with pytest.raises(TypeError):
        _values(orchestra=ready("soloists", "vorbis"))
    with pytest.raises(ValueError):
        _patch(soloists=("No role",))
    with pytest.raises(ValueError):
        _patch(orchestra=("One", "Two"))


def test_only_a_plan_bound_to_the_source_version_can_be_written(tmp_path):
    source = _song(tmp_path / "original.mp3", "id3v24")
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, tmp_path / "stage", _values(orchestra=ready("orchestra", "id3v23")))
    assert not (tmp_path / "stage").exists()


def test_manifest_binds_the_recording_credits_and_omits_disabled_ones(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    source = _song(library / "original.mp3", "id3v24")
    spec = dict(
        decision_id="test-decision",
        source=capture_source_identity(source),
        library_root=library,
        target_relative_path=PureWindowsPath(source.name),
        backup_root=tmp_path / "backup",
    )
    legacy = build_mutation_manifest(managed_values=_values(), **spec)
    document = json.loads(serialize_mutation_manifest(legacy))["managed_values"]
    assert "orchestra" not in document and "soloists" not in document
    plan = ready("soloists", "id3v24")
    planned = build_mutation_manifest(managed_values=_values(soloists=plan), **spec)
    refreshed = build_mutation_manifest(
        managed_values=_values(soloists=replace(plan, evidence_digest="a" * 64)), **spec
    )
    assert len({legacy.manifest_id, planned.manifest_id, refreshed.manifest_id}) == 3
    assert deserialize_mutation_manifest(serialize_mutation_manifest(planned)) == planned
    with pytest.raises(ValueError, match="credits"):
        build_mutation_manifest(
            managed_values=_values(soloists=replace(plan, decision_id="another")), **spec
        )


def test_written_soloists_keep_id3v24_on_later_writes_with_the_option_off(tmp_path):
    """TMCL exists only in ID3v2.4: a later write never moves it into an ID3v2.3 tag."""
    from beatneat.audio.id3_writer import _safe_output_version

    source = _song(tmp_path / "original.mp3", "id3v24")
    stage_id3_copy(source, tmp_path / "s1", _values(soloists=ready("soloists", "id3v24")))
    written = (tmp_path / "s1").rename(tmp_path / "written.mp3")
    assert _safe_output_version(ID3(written)) == 4
    for keep in (True, False):
        target = tmp_path / f"edit-{keep}"
        stage_id3_copy(written, target, _values(keep_artist_list_version=keep))
        tags = ID3(target, translate=False)
        assert tags.version[1] == 4 and "TMCL" in tags and "IPLS" not in tags
        assert read_credit("soloists", target, suffix=".mp3").values == _SOLOISTS
    plain = _song(tmp_path / "plain.mp3", "id3v24")
    assert _safe_output_version(ID3(plain)) == 3
