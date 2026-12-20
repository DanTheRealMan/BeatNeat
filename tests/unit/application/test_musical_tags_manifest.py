"""An isolated musical-tag write uses the immutable file-transaction manifest."""

from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from beatneat.application.mutation_plan import (
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.domain.musical_tag_values import MusicalTagValues


def _values(tags: MusicalTagValues | None) -> ManagedID3Values:
    return ManagedID3Values(
        title="Synthetic title",
        artist="Synthetic artist",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        musical_tags=tags,
    )


def _manifest(
    tmp_path: Path, values: ManagedID3Values, filename: str = "clip.mp3"
) -> MutationManifest:
    library = tmp_path / "library"
    return build_mutation_manifest(
        decision_id="synthetic-confirmation",
        source=SourceIdentity(library / "clip.mp3", 42, 98765, "a" * 64),
        managed_values=values,
        library_root=library,
        target_relative_path=PureWindowsPath(filename),
        backup_root=tmp_path / "recovery",
    )


def test_optional_musical_values_bind_the_exact_receipt_identity(tmp_path: Path) -> None:
    original = _manifest(tmp_path, _values(None))
    assert '"musical_tags"' not in serialize_mutation_manifest(original)
    manifest = _manifest(tmp_path, _values(MusicalTagValues(bpm=128, initial_key="F#m")))
    encoded = serialize_mutation_manifest(manifest)
    assert deserialize_mutation_manifest(encoded) == manifest
    assert manifest.manifest_id != original.manifest_id
    assert manifest.target_path == manifest.source.path
    assert not manifest.requires_source_removal
    with pytest.raises(ValueError, match="tampered"):
        deserialize_mutation_manifest(encoded.replace('"bpm":128', '"bpm":129'))


def test_musical_write_refuses_a_rename_or_combined_tag_edit(tmp_path: Path) -> None:
    values = _values(MusicalTagValues(bpm=125))
    with pytest.raises(ValueError, match="exact source path"):
        _manifest(tmp_path, values, "different.mp3")
    with pytest.raises(ValueError, match=r"only.*BPM"):
        replace(values, genre="Synthetic genre")


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"bpm": True},
        {"bpm": 128.5},
        {"bpm": -1},
        {"initial_key": "8A"},
        {"initial_key": " F#m "},
        {"bpm": 130, "mood": "calm"},
        {"bpm": None},
    ],
)
def test_musical_confirmation_refuses_noncanonical_values(payload: object) -> None:
    with pytest.raises(ValueError):
        MusicalTagValues.from_document(payload)
