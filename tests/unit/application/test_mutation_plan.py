"""Immutable mutation-manifest safety tests."""

import os
import posixpath
from dataclasses import replace
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace

import pytest

from beatneat.application import mutation_plan
from beatneat.application.metadata_mutation import build_collision_safe_mutation_manifest
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    mutation_path_change_kind,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.domain.naming import with_visible_filename

_DEFAULT_TARGET = PureWindowsPath("Canonical artist/Canonical album/01-01 - Canonical title.mp3")


def _managed_values() -> ManagedID3Values:
    return ManagedID3Values(
        title="Canonical title",
        artist="Canonical artist",
        album_artist="Canonical artist",
        album="Canonical album",
        track_number=1,
        track_total=10,
        disc_number=1,
        disc_total=1,
        date="1999-04-20",
        genre="Rock",
    )


def _build_manifest(
    tmp_path: Path,
    *,
    target_relative_path: PureWindowsPath = _DEFAULT_TARGET,
) -> MutationManifest:
    library_root = (tmp_path / "Library").absolute()
    return build_mutation_manifest(
        decision_id="candidate-123",
        source=SourceIdentity(
            path=library_root / "Incoming" / "source.mp3",
            size_bytes=123_456,
            modified_time_ns=987_654_321,
            sha256_hex="ab" * 32,
        ),
        managed_values=_managed_values(),
        library_root=library_root,
        target_relative_path=target_relative_path,
        backup_root=(tmp_path / "Backups").absolute(),
    )


def test_manifest_is_deterministic_complete_and_uses_exact_paths(tmp_path: Path) -> None:
    library_root = (tmp_path / "Library").absolute()
    first = _build_manifest(tmp_path)
    second = _build_manifest(tmp_path)

    assert first == second
    assert len(first.manifest_id) == 64
    assert first.source.path == library_root / "Incoming" / "source.mp3"
    assert first.artwork_action == "preserve_existing"
    assert first.target_path == library_root / Path(*first.target_relative_path.parts)
    assert first.backup_path.parent == (tmp_path / "Backups").absolute() / first.manifest_id
    assert first.staging_path.parent == first.target_path.parent
    assert first.manifest_id in first.staging_path.name
    assert first.operations == (
        "record_intent",
        "verify_source_identity",
        "create_verified_backup",
        "write_staged_copy",
        "verify_staged_copy",
        "promote_staged_copy",
        "verify_promoted_copy",
        "rollback_on_failure",
        "hold_original_source",
        "record_completion",
    )
    assert first.requires_source_removal


def test_manifest_preserves_m4a_container_extension_and_round_trips(tmp_path: Path) -> None:
    library_root = (tmp_path / "Library").absolute()
    manifest = build_mutation_manifest(
        decision_id="candidate-m4a",
        source=SourceIdentity(
            path=library_root / "Incoming" / "source.m4a",
            size_bytes=123_456,
            modified_time_ns=987_654_321,
            sha256_hex="cd" * 32,
        ),
        managed_values=_managed_values(),
        library_root=library_root,
        target_relative_path=PureWindowsPath("Artist/Album/01 - Title.m4a"),
        backup_root=(tmp_path / "Backups").absolute(),
    )

    assert manifest.schema_version == 4
    assert manifest.target_path.suffix == ".m4a"
    assert manifest.staging_path.name.endswith(".stage.m4a")
    assert deserialize_mutation_manifest(serialize_mutation_manifest(manifest)) == manifest


def test_manifest_represents_tag_only_apply_without_path_or_filename_change(tmp_path: Path) -> None:
    manifest = _build_manifest(
        tmp_path,
        target_relative_path=PureWindowsPath("Incoming/source.mp3"),
    )

    assert manifest.target_path == manifest.source.path
    assert not manifest.requires_source_removal
    assert mutation_path_change_kind(manifest) == "none"


@pytest.mark.parametrize(
    "relative", [r"Incoming/Album\Track.mp3", r"Incoming\Mixes/Track.mp3", r"Album\.Track.mp3"]
)
def test_manifest_refuses_an_aliased_keep_current_target_but_accepts_an_exact_move(
    monkeypatch: pytest.MonkeyPatch, relative: str
) -> None:
    # Simulate native POSIX path semantics, including absolute source identity and serialization,
    # without trying to create names the Windows test filesystem cannot represent.
    monkeypatch.setattr(mutation_plan, "Path", PurePosixPath)
    monkeypatch.setattr(mutation_plan, "os", SimpleNamespace(path=posixpath, fspath=os.fspath))
    root = PurePosixPath("/Library")
    source = SourceIdentity(
        path=root / relative, size_bytes=120, modified_time_ns=321, sha256_hex="ab" * 32
    )
    ambiguous = with_visible_filename(PureWindowsPath(*source.path.relative_to(root).parts))
    arguments = {
        "decision_id": "candidate-with-exact-posix-path",
        "source": source,
        "managed_values": _managed_values(),
        "library_root": root,
        "backup_root": PurePosixPath("/Recovery"),
    }
    with pytest.raises(ValueError, match="literal backslash"):
        build_mutation_manifest(**arguments, target_relative_path=ambiguous)

    deliberate = build_mutation_manifest(**arguments, target_relative_path=_DEFAULT_TARGET)
    assert deliberate.source.path == source.path
    assert deliberate.requires_source_removal
    assert deliberate.target_path == root.joinpath(*_DEFAULT_TARGET.parts)
    assert deserialize_mutation_manifest(serialize_mutation_manifest(deliberate)) == deliberate
    with pytest.raises(ValueError, match="invalid or inconsistent safety manifest"):
        replace(deliberate, requires_source_removal=False)


def test_manifest_distinguishes_filename_change_from_folder_move(tmp_path: Path) -> None:
    rename = _build_manifest(
        tmp_path,
        target_relative_path=PureWindowsPath("Incoming/renamed.mp3"),
    )
    move = _build_manifest(tmp_path)

    assert mutation_path_change_kind(rename) == "rename"
    assert mutation_path_change_kind(move) == "move"


def test_collision_safe_manifest_keeps_source_path_when_requested_destination_exists(
    tmp_path: Path,
) -> None:
    library_root = (tmp_path / "Library").absolute()
    source = library_root / "Incoming" / "source.mp3"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"source")
    occupied = library_root / Path(*_DEFAULT_TARGET.parts)
    occupied.parent.mkdir(parents=True)
    occupied.write_bytes(b"occupied")

    result = build_collision_safe_mutation_manifest(
        decision_id="candidate-123",
        source=SourceIdentity(
            path=source,
            size_bytes=6,
            modified_time_ns=source.stat().st_mtime_ns,
            sha256_hex="ab" * 32,
        ),
        managed_values=_managed_values(),
        library_root=library_root,
        target_relative_path=_DEFAULT_TARGET,
        backup_root=(tmp_path / "Backups").absolute(),
        intake_folders=(),
    )

    assert result.manifest.target_path == source
    assert not result.manifest.requires_source_removal
    assert result.skipped_occupied_destination == occupied
    assert occupied.read_bytes() == b"occupied"


def test_manifest_rejects_windows_reserved_target_names(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="safe Windows path"):
        _build_manifest(tmp_path, target_relative_path=PureWindowsPath("Artist/CON.mp3"))


def test_source_identity_rejects_noncanonical_absolute_paths(tmp_path: Path) -> None:
    library_root = (tmp_path / "Library").absolute()
    with pytest.raises(ValueError, match="canonical absolute"):
        SourceIdentity(
            path=library_root / "Album" / ".." / "Incoming" / "source.mp3",
            size_bytes=1,
            modified_time_ns=1,
            sha256_hex="ab" * 32,
        )


def test_manifest_rejects_tampered_operations(tmp_path: Path) -> None:
    manifest = _build_manifest(tmp_path)

    with pytest.raises(ValueError, match="invalid or inconsistent safety manifest"):
        replace(manifest, operations=("verify_source_identity",))


def test_authorization_requires_explicit_apply_and_valid_manifest_binding(tmp_path: Path) -> None:
    manifest = _build_manifest(tmp_path)

    assert (
        MutationAuthorization(manifest.manifest_id, True, False, "candidate-1").manifest_id
        == manifest.manifest_id
    )
    with pytest.raises(ValueError, match="authorization"):
        MutationAuthorization(manifest.manifest_id, False, False, "candidate-1")
    with pytest.raises(ValueError, match="authorization"):
        MutationAuthorization("0" * 63, True, False, "candidate-1")


def test_a_manifest_is_parsed_once_and_a_refused_text_is_refused_again(tmp_path: Path) -> None:
    document = serialize_mutation_manifest(_build_manifest(tmp_path))
    kept = deserialize_mutation_manifest(document)
    assert deserialize_mutation_manifest(document) is kept
    tampered = document.replace("Canonical title", "Another title")
    for refused in (tampered, tampered, "", None):
        with pytest.raises(ValueError, match="manifest"):
            deserialize_mutation_manifest(refused)  # type: ignore[arg-type]
    assert deserialize_mutation_manifest(document) is kept


def test_manifest_document_round_trip_and_tamper_rejection(tmp_path: Path) -> None:
    manifest = _build_manifest(tmp_path)
    document = serialize_mutation_manifest(manifest)

    assert deserialize_mutation_manifest(document) == manifest
    with pytest.raises(ValueError, match="manifest document"):
        deserialize_mutation_manifest(
            document.replace('"size_bytes":123456', '"size_bytes":123457')
        )
