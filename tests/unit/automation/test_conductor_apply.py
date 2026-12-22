"""The conductor shown in manual Apply is the only one the write may add."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.unit.automation.test_classical_review_apply import _execute, _preview
from tests.unit.providers.test_musicbrainz_performance_roles import cache_performance

from beatneat.application import uat_seed
from beatneat.application.activity_feed import FieldChange, field_changes
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.audio.conductor import read_conductor
from beatneat.automation.browser_review.apply_preview import PreviewPaths, _project
from beatneat.automation.service import AutomationService
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.domain.artist_names import artist_spelling_key


@pytest.fixture
def approved(tmp_path):
    seed = uat_seed.seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conductor-apply")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.approve(seed.source_path, seed.candidate_id)
        yield service, seed


def _save(service, *, expired=False):
    with service.session_factory.begin() as session:
        cache = ProviderCacheRepository(session)
        if expired:
            now = datetime.now(UTC)
            cache.upsert(
                provider="musicbrainz",
                key=f"recording-work-credits:v1:{uat_seed._RECORDING_ID}",
                payload={},
                retrieved_at=now - timedelta(days=2),
                expires_at=now - timedelta(days=1),
            )
        else:
            cache_performance(
                cache, uat_seed._RECORDING_ID, now=datetime.now(UTC), credited_name="M. Dahl"
            )


def test_preview_browser_activity_and_undo_show_one_recording(approved):
    service, seed = approved
    original = seed.source_path.read_bytes()
    off = _preview(service, seed)
    assert "conductors" not in off
    assert "conductor" not in off["confirmation_manifests"][0]["managed_values"]
    service.update_settings({"fill_missing_conductor": True})
    missing = _preview(service, seed)
    assert missing["conductors"][0]["status"] == "needs_research"
    _save(service)
    preview = _preview(service, seed)
    assert preview["confirmation_id"] not in {off["confirmation_id"], missing["confirmation_id"]}
    (credit,) = preview["conductors"]
    assert credit["value"] == "Mira Dahl" and "credited as M. Dahl" in credit["reason"]
    assert credit["recording_id"] == uat_seed._RECORDING_ID
    assert preview["backup_note"]
    encoded = json.dumps(
        preview["confirmation_manifests"][0], sort_keys=True, separators=(",", ":")
    )
    manifest = deserialize_mutation_manifest(encoded)
    row = _project(manifest, PreviewPaths((seed.source_path.parent,), full_paths=False), "track")
    assert {"field": "Conductor", "before": None, "after": "Mira Dahl"} in row["tags"]
    assert "credited as M. Dahl" in row["conductor_note"]
    assert credit["recording_id"] in row["conductor_note"]
    assert field_changes(json.dumps({"manifest_document": encoded})) == (
        FieldChange("conductor", "Conductor", None, "Mira Dahl"),
    )
    assert not read_conductor(seed.source_path).value
    result = _execute(service, seed, preview)
    assert result["conductors"] == preview["conductors"]
    assert read_conductor(Path(result["target_path"])).value == "Mira Dahl"
    service.undo_review_apply(result["operation_id"])
    assert seed.source_path.read_bytes() == original


@pytest.mark.parametrize("change", ["disable", "expire", "spelling", "during_confirmation"])
def test_changed_credit_fails_closed_before_any_write(approved, change):
    service, seed = approved
    original = seed.source_path.read_bytes()
    _save(service)
    service.update_settings({"fill_missing_conductor": True})
    preview = _preview(service, seed)

    def changed(_):
        _save(service, expired=True)
        return True

    if change == "disable":
        service.update_settings({"fill_missing_conductor": False})
    elif change == "expire":
        changed(None)
    elif change == "spelling":
        ArtistNameAuthorityStore(service.session_factory).set_override(
            artist_spelling_key("Mira Dahl"), "Mira DAHL"
        )
    with pytest.raises(ValueError, match="changed"):
        service.execute_review_apply(
            seed.source_path,
            seed.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            begin_write=changed if change == "during_confirmation" else None,
        )
    assert seed.source_path.read_bytes() == original
    assert not Path(preview["manifest"]["backup_path"]).exists()


def test_album_plan_binds_its_credit_and_unattended_plan_omits_it(approved):
    service, seed = approved
    _save(service)
    service.update_settings({"fill_missing_conductor": True})
    original = seed.source_path.read_bytes()
    assert "conductors" not in service.preview_review_apply(
        seed.source_path, seed.candidate_id, include_classical_tags=False
    )
    second = seed.source_path.with_name("Other.mp3")
    second.write_bytes(original)
    service.scan(selected_files=[second])
    manual = service.approve_values(
        second,
        title="Other",
        artist="Another artist",
        album="Another album",
        evidence_note="Synthetic.",
    )
    rows = [
        {"path": str(seed.source_path), "candidate_id": seed.candidate_id},
        {"path": str(second), "candidate_id": manual["candidate_id"]},
    ]
    preview = service.preview_bulk_review_apply(rows)
    by_path = {row["path"]: row for row in preview["conductors"]}
    assert set(by_path) == {str(seed.source_path), str(second)}
    assert by_path[str(seed.source_path)]["value"] == "Mira Dahl"
    assert by_path[str(second)]["conflict"] == "exact_values"
    assert by_path[str(second)]["value"] is None
    result = service.execute_bulk_review_apply(rows, confirmation_id=preview["confirmation_id"])
    assert result["conductors"] == preview["conductors"]
    assert read_conductor(seed.source_path).value == "Mira Dahl"
    assert not read_conductor(second).value
    service.undo_bulk_review_apply(result["operation_id"])
    assert seed.source_path.read_bytes() == original
