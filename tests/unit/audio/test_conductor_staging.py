"""Confirmed conductor additions on the existing metadata and release-fill paths."""

import json
from dataclasses import replace
from pathlib import PureWindowsPath

import pytest
from mutagen.id3 import ID3, TPE3
from tests.unit.audio.test_native_song_artist_tags import _FILES, _song, _values

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import (
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.conductor import read_conductor
from beatneat.audio.id3_writer import ID3WriteError, rehearse_id3_write, stage_id3_copy
from beatneat.audio.song_artists import read_song_artists
from beatneat.domain.conductor import ConductorPlan
from beatneat.domain.tag_editor import TagPatch


def _ready(native):
    return ConductorPlan(
        "ready",
        native,
        recording_id="11111111-0000-4000-8000-000000000000",
        decision_id="test-decision",
        evidence_digest="c" * 64,
        has_work=True,
        artist_id="33333333-3333-4333-8333-333333333333",
        canonical_name="Mira Dahl",
        credited_name="M. Dahl",
        value="Mira Dahl",
        source="canonical",
    )


def _patch(value="Mira Dahl"):
    return TagPatch.from_document({"release_fill": {"conductor": [value]}})


@pytest.mark.parametrize(("suffix", "native"), _FILES)
@pytest.mark.parametrize("fill", [True, False])
def test_conductor_uses_existing_stage_and_preserves_other_names(tmp_path, suffix, native, fill):
    source = _song(tmp_path / ("original" + suffix), native, with_list=True)
    original = source.read_bytes()
    artists = read_song_artists(source)
    destination = tmp_path / "stage"
    values = _values(
        conductor=_ready(native),
        tag_patch=_patch() if fill else None,
        keep_artist_list_version=True,
    )
    if native.startswith("id3"):
        assert rehearse_id3_write(source, values)
    stage_id3_copy(source, destination, values)
    assert source.read_bytes() == original
    final = destination.with_suffix(suffix)
    destination.rename(final)
    result = read_conductor(final)
    assert result.value == "Mira Dahl" and result.native == native and not result.protected
    assert read_song_artists(final) == artists
    with pytest.raises(ID3WriteError):
        stage_id3_copy(final, destination, values)
    assert not destination.exists()


def test_conductor_off_keeps_the_legacy_write_and_the_existing_credit(tmp_path):
    from mutagen.id3 import TCON

    source = _song(tmp_path / "original.mp3", "id3v24")
    tags = ID3(source)
    tags.add(TPE3(encoding=3, text=["Personal spelling"]))
    tags.save(source, v2_version=4)
    reference = tmp_path / "reference.mp3"
    reference.write_bytes(source.read_bytes())
    tags = ID3(reference, translate=False)
    tags.add(TCON(encoding=1, text=["Jazz"]))
    tags.save(reference, v1=0, v2_version=3, v23_sep=None)
    destination = tmp_path / "staged"
    values = _values(tag_patch=TagPatch.from_mapping({"genre": ("Jazz",)}))
    assert rehearse_id3_write(source, values)
    stage_id3_copy(source, destination, values)
    assert destination.read_bytes() == reference.read_bytes()
    assert read_conductor(destination, suffix=".mp3").value == "Personal spelling"


@pytest.mark.parametrize("artists", [False, True])
@pytest.mark.parametrize("planned", [False, True])
def test_artist_option_controls_edits_with_existing_tpe3(tmp_path, artists, planned):
    source = _song(tmp_path / "original.mp3", "id3v24")
    tags = ID3(source)
    tags.add(TPE3(encoding=3, text=["Personal spelling"]))
    tags.save(source, v2_version=4)
    destination = tmp_path / "staged"
    existing = ConductorPlan("present", "id3v24", existing="Personal spelling")
    values = _values(conductor=existing if planned else None, keep_artist_list_version=artists)
    assert rehearse_id3_write(source, values)
    stage_id3_copy(source, destination, values)
    assert read_conductor(destination, suffix=".mp3").value == "Personal spelling"
    assert ID3(destination, translate=False).version[1] == (4 if artists else 3)


def test_conductor_cannot_escape_a_bound_fill_or_become_a_general_edit():
    proof = _ready("id3v23")
    with pytest.raises(ValueError):
        _values(tag_patch=_patch())
    with pytest.raises(ValueError):
        _values(tag_patch=_patch("Other"), conductor=proof)
    with pytest.raises(ValueError):
        _values(tag_patch=TagPatch.from_mapping({"genre": ["Folk"]}), conductor=proof)
    with pytest.raises(ValueError):
        _values(tag_patch=_patch(), conductor=ConductorPlan("needs_research"))
    with pytest.raises(ValueError):
        _values(lyrics="Lyrics", conductor=proof)


def test_only_a_conductor_plan_bound_to_the_source_version_can_be_written(tmp_path):
    source = _song(tmp_path / "original.mp3", "id3v24")
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, tmp_path / "stage", _values(conductor=_ready("id3v23")))
    assert not (tmp_path / "stage").exists()


def test_manifest_binds_the_recording_credit_and_omits_disabled_conductor(tmp_path):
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
    assert "conductor" not in json.loads(serialize_mutation_manifest(legacy))["managed_values"]
    proof = _ready("id3v24")
    planned = build_mutation_manifest(managed_values=_values(conductor=proof), **spec)
    refreshed = build_mutation_manifest(
        managed_values=_values(conductor=replace(proof, evidence_digest="a" * 64)), **spec
    )
    assert len({legacy.manifest_id, planned.manifest_id, refreshed.manifest_id}) == 3
    assert deserialize_mutation_manifest(serialize_mutation_manifest(planned)) == planned
    with pytest.raises(ValueError, match="conductor"):
        build_mutation_manifest(
            managed_values=_values(conductor=replace(proof, decision_id="another")), **spec
        )
