"""v0.7.60: a file whose write would create a too-long path never rolls back a batch.

Example: ``library.artist_names.unify.execute`` renamed two DJ-mix tracks of
Club Style to valid names whose staged copies the NAS refused (262 bytes); each failure rolled
back the 24 files written before it and isolation wrote the batch again without the file.

Now the preview refuses such a file (``not_writable_path``, every path its write would create),
the batch writer's own round check leaves one out before a round starts (nothing is rolled
back), and a write that still fails reports what the file system said
(``failed_files[].detail``). Synthetic media only; Plex is the in-process fake of the 0.7.46
tests.
"""

from __future__ import annotations

import errno
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0746_artist_names import _library, write_mp3

import beatneat.application.metadata_mutation as metadata_mutation
import beatneat.automation.artist_name_operations as artist_name_operations
import beatneat.automation.isolated_writes as isolated_writes
from beatneat.application.write_readiness import manifest_path_refusal
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.service import AutomationService

pytestmark = pytest.mark.allow_loopback

SLASH = "\u2044"
LOOKALIKE = f"AC{SLASH}DC"
TITLES = ("Shoot to Thrill", "What Do You Do for Money Honey", "Given the Dog a Bone")


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))


def _add_acdc(service: AutomationService, library: Path) -> list[Path]:
    paths = [
        write_mp3(
            library / "AC" / f"{LOOKALIKE} - {title}.mp3",
            title=title,
            artist=LOOKALIKE,
            album_artist=LOOKALIKE,
            album="Back in Black",
        )
        for title in TITLES
    ]
    service.scan(roots=[library])
    invalidate_artist_name_model_cache()
    return paths


def test_the_preview_refuses_a_file_a_path_of_whose_write_would_be_too_long(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    paths = _add_acdc(service, library)
    originals = {path: path.read_bytes() for path in paths}
    long_name = next(path for path in paths if "Money Honey" in path.name)
    # A platform whose full paths are bounded just below this file's backup path: only the
    # files with the longest names are refused.
    backup_root = (tmp_path / "backups").resolve()
    limit = len(str(backup_root / ("0" * 64) / long_name.name)) - 1
    monkeypatch.setattr(artist_name_operations, "settings_max_path", lambda _settings: limit)
    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
    finally:
        service.close()

    refused = {Path(item["path"]).name: item for item in preview["refused"]}
    item = refused[long_name.name]
    assert item["reason"] == "not_writable_path"
    assert item["predicted"] is True and item["cause"] == "path_too_long"
    roles = {limit_item["role"] for limit_item in item["path_limits"]}
    assert "backup" in roles
    assert all(limit_item["maximum"] == limit for limit_item in item["path_limits"])
    assert "Nothing was written" in item["message"]
    assert preview["refused_by_reason"]["not_writable_path"] >= 1
    planned = {Path(entry["path"]).name for entry in preview["files"]}
    assert long_name.name not in planned
    assert {path: path.read_bytes() for path in paths} == originals


def test_the_round_check_leaves_a_file_out_before_the_batch_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    paths = _add_acdc(service, library)
    refused_name = next(path for path in paths if "Money Honey" in path.name)
    original = refused_name.read_bytes()
    real = manifest_path_refusal

    def refuse_one(manifest: Any, *, max_path: int | None) -> Any:
        if manifest.source.path.name == refused_name.name:
            return real(manifest, max_path=len(str(manifest.staging_path)) - 1)
        return real(manifest, max_path=max_path)

    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        monkeypatch.setattr(isolated_writes, "manifest_path_refusal", refuse_one)
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
        )
    finally:
        service.close()

    (failure,) = result["failed_files"]
    assert Path(failure["path"]).name == refused_name.name
    assert failure["reason"] == "not_writable_path" and failure["round"] == 0
    assert failure["recovery_required"] is False
    assert any(item["role"] == "staged_copy" for item in failure["path_limits"])
    # Left out before the round: nothing was written and rolled back for it.
    assert result["isolated_failures"] == [] and result["isolation_rounds"] == 0
    assert result["status"] == "partial" and result["file_count"] == len(preview["files"]) - 1
    assert refused_name.read_bytes() == original


def test_a_write_time_os_error_is_reported_with_its_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    paths = _add_acdc(service, library)
    poison = next(path for path in paths if "Money Honey" in path.name)
    original_stage = metadata_mutation.stage_id3_copy

    def stage(source: Any, destination: Any, values: ManagedID3Values, **kwargs: Any) -> Path:
        if values.title == "What Do You Do for Money Honey":
            raise OSError(errno.EINVAL, "Invalid argument", str(destination))
        return original_stage(source, destination, values, **kwargs)

    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        monkeypatch.setattr(metadata_mutation, "stage_id3_copy", stage)
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
        )
    finally:
        service.close()

    (failure,) = result["failed_files"]
    assert Path(failure["path"]).name == poison.name
    assert failure["reason"] == "filesystem_error"
    detail = failure["detail"]
    assert detail["step"] == "write_staged_copy"
    os_error = detail["os_error"]
    assert (os_error["errno"], os_error["errno_name"]) == (errno.EINVAL, "EINVAL")
    assert os_error["strerror"] == "Invalid argument"
    assert os_error["path_role"] == "staged_copy"
    assert os_error["name_utf8_bytes"] > 0 and os_error["path_utf16_units"] > 0
    (isolated,) = result["isolated_failures"]
    assert isolated["detail"] == detail
    assert "The file system refused the staged copy" in failure["message"]
