"""The orchestra and soloists shown in manual Apply are the only ones the write may add."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.unit.automation.test_classical_review_apply import _execute, _preview
from tests.unit.providers.test_musicbrainz_classical_credits import orchestra, player
from tests.unit.providers.test_musicbrainz_performance_roles import (
    _SECOND_ARTIST,
    _work,
    cache_performance,
)

from beatneat.application import uat_seed
from beatneat.application.activity_feed import FieldChange, field_changes
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.audio.classical_credits import read_credit
from beatneat.automation.browser_review.apply_preview import PreviewPaths, _project
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import ProviderCacheRepository

_BAND = "Lumen Harbor Orchestra"
_RELATIONS = [
    _work(),
    orchestra(),
    player("instrument", "violin"),
    player("vocal", "soprano vocals", artist_id=_SECOND_ARTIST, name="Ben Ode"),
]


@pytest.fixture
def approved(tmp_path):
    seed = uat_seed.seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-credits-apply")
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
                cache, uat_seed._RECORDING_ID, now=datetime.now(UTC), relations=_RELATIONS
            )


def test_preview_browser_activity_and_undo_show_the_orchestra(approved):
    service, seed = approved
    original = seed.source_path.read_bytes()
    off = _preview(service, seed)
    assert "orchestras" not in off and "soloists" not in off
    managed = off["confirmation_manifests"][0]["managed_values"]
    assert "orchestra" not in managed and "soloists" not in managed
    service.update_settings({"fill_missing_orchestra": True, "fill_missing_soloists": True})
    missing = _preview(service, seed)
    assert missing["orchestras"][0]["status"] == "needs_research"
    _save(service)
    preview = _preview(service, seed)
    assert preview["confirmation_id"] not in {off["confirmation_id"], missing["confirmation_id"]}
    (band,) = preview["orchestras"]
    assert band["values"] == [_BAND] and band["recording_id"] == uat_seed._RECORDING_ID
    assert preview["orchestra_counts"]["ready"] == 1
    # The seeded MP3 has an ID3v2.3 tag: it has no musician-credits frame.
    (solo,) = preview["soloists"]
    assert solo["status"] == "id3v23" and "ID3v2.3" in solo["reason"]
    assert preview["backup_note"]
    encoded = json.dumps(
        preview["confirmation_manifests"][0], sort_keys=True, separators=(",", ":")
    )
    manifest = deserialize_mutation_manifest(encoded)
    row = _project(manifest, PreviewPaths((seed.source_path.parent,), full_paths=False), "track")
    assert {"field": "Orchestra", "before": None, "after": _BAND} in row["tags"]
    assert band["recording_id"] in row["orchestra_note"]
    assert "ID3v2.3" in row["soloists_note"]
    assert field_changes(json.dumps({"manifest_document": encoded})) == (
        FieldChange("orchestra", "Orchestra", None, _BAND),
    )
    assert not read_credit("orchestra", seed.source_path).values
    result = _execute(service, seed, preview)
    assert result["orchestras"] == preview["orchestras"]
    assert read_credit("orchestra", Path(result["target_path"])).values == (_BAND,)
    service.undo_review_apply(result["operation_id"])
    assert seed.source_path.read_bytes() == original


@pytest.mark.parametrize("change", ["disable", "expire", "during_confirmation"])
def test_changed_credit_fails_closed_before_any_write(approved, change):
    service, seed = approved
    original = seed.source_path.read_bytes()
    _save(service)
    service.update_settings({"fill_missing_orchestra": True})
    preview = _preview(service, seed)
    assert preview["orchestras"][0]["values"] == [_BAND]

    def changed(_):
        _save(service, expired=True)
        return True

    if change == "disable":
        service.update_settings({"fill_missing_orchestra": False})
    elif change == "expire":
        changed(None)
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


def test_unattended_plan_and_values_approvals_never_add_credits(approved):
    service, seed = approved
    _save(service)
    service.update_settings({"fill_missing_orchestra": True})
    original = seed.source_path.read_bytes()
    assert "orchestras" not in service.preview_review_apply(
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
    by_path = {row["path"]: row for row in preview["orchestras"]}
    assert by_path[str(seed.source_path)]["values"] == [_BAND]
    assert by_path[str(second)]["conflict"] == "exact_values"
    result = service.execute_bulk_review_apply(rows, confirmation_id=preview["confirmation_id"])
    assert result["orchestras"] == preview["orchestras"]
    assert read_credit("orchestra", seed.source_path).values == (_BAND,)
    assert not read_credit("orchestra", second).values
    service.undo_bulk_review_apply(result["operation_id"])
    assert seed.source_path.read_bytes() == original
