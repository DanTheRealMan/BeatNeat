"""0.7.51: the journal accepts the new recovery fields only in their exact shapes."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest

from beatneat.application.interrupted_stage import InterruptedStageDisposal
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    SourceIdentity,
    build_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.db.file_transaction_repository import validate_file_transaction_payload

OPERATION = "0123456789abcdef0123456789abcdef"


def _payload(tmp_path: Path, **extra: Any) -> str:
    library = (tmp_path / "library").resolve()
    source = SourceIdentity(
        path=library / "song.mp3", size_bytes=10, modified_time_ns=1, sha256_hex="a" * 64
    )
    manifest = build_mutation_manifest(
        decision_id="decision-1",
        source=source,
        managed_values=ManagedID3Values(
            title="Title",
            artist="Artist",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
        library_root=library,
        target_relative_path=PureWindowsPath("song.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    before = asdict(manifest.source)
    before["path"] = str(manifest.source.path)
    payload = {
        "manifest_document": serialize_mutation_manifest(manifest),
        "review_candidate_id": "candidate-1",
        "apply_authorized": True,
        "source_removal_authorized": manifest.requires_source_removal,
        "source": str(manifest.source.path),
        "target": str(manifest.target_path),
        "backup": str(manifest.backup_path),
        "staged": str(manifest.staging_path),
        "before": before,
        **extra,
    }
    return json.dumps(payload)


def _disposal() -> dict[str, object]:
    return InterruptedStageDisposal(
        staged="M:/Music/.song.x.stage.mp3",
        recovery_path="C:/backups/interrupted-stage/op/song.x.stage.mp3",
        receipt_path="C:/backups/interrupted-stage/op/receipt.json",
        size_bytes=5,
        sha256_hex="b" * 64,
        reason="not_larger_than_source",
        set_aside_at="2026-10-04T07:52:59+00:00",
    ).document()


def test_the_new_fields_in_their_shapes_are_accepted(tmp_path: Path) -> None:
    validate_file_transaction_payload(
        _payload(
            tmp_path,
            recovery_resolution="superseded",
            superseded_by_file_operation_id=OPERATION,
            superseded_by_chain=[OPERATION],
        ),
        "file_apply",
    )
    validate_file_transaction_payload(
        _payload(tmp_path, interrupted_stage=_disposal()), "file_apply"
    )


@pytest.mark.parametrize(
    "extra",
    [
        {"superseded_by_file_operation_id": OPERATION},
        {"recovery_resolution": "superseded", "superseded_by_file_operation_id": "short"},
        {"recovery_resolution": "superseded", "superseded_by_chain": "not a list"},
        {"recovery_resolution": "superseded", "superseded_by_chain": [7]},
        {"interrupted_stage": {**_disposal(), "sha256_hex": "not-a-digest"}},
        {"interrupted_stage": {**_disposal(), "size_bytes": -1}},
        {"interrupted_stage": {"staged": "M:/x"}},
        {"interrupted_stage_unknown": True},
    ],
)
def test_malformed_recovery_fields_are_refused(tmp_path: Path, extra: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        validate_file_transaction_payload(_payload(tmp_path, **extra), "file_apply")
