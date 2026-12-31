from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback


def test_api_requires_token_and_exposes_openapi(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    app = create_api_app(service, api_token="test-token")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/v1/capabilities").status_code == 401
        response = client.get("/v1/capabilities", headers={"Authorization": "Bearer test-token"})
        assert response.status_code == 200
        assert response.json()["interface_version"] == "v1"
        desktop_only = {item["name"] for item in response.json()["desktop_only_interactions"]}
        assert "settings.search_navigation" in desktop_only
        assert "library.audio.open_default_player" in desktop_only
        assert "review.current_artwork.open_viewer" in desktop_only
        assert "review.selection.atomic_refresh" in desktop_only
        schema = client.get("/openapi.json").json()
        assert "/v1/library/inventory" in schema["paths"]
        assert "rescan" in schema["paths"]["/v1/library/scan"]["post"]["description"].lower()
        assert (
            "scanning alone does not prove"
            in schema["paths"]["/v1/library/integrity-audit"]["post"]["description"].lower()
        )
        assert (
            "original album release date"
            in schema["paths"]["/v1/library/deep-research"]["post"]["description"].lower()
        )
        assert (
            "collection-only fallbacks"
            in schema["paths"]["/v1/library/deep-research"]["post"]["description"].lower()
        )
        assert (
            "album date"
            in schema["paths"]["/v1/review/apply/preview"]["post"]["description"].lower()
        )
        assert (
            "track zero"
            in schema["paths"]["/v1/review/apply/preview"]["post"]["description"].lower()
        )
        assert "/v1/review/apply/execute" in schema["paths"]
        assert "/v1/library/process" in schema["paths"]
        assert "/v1/library/full-auto/preview" in schema["paths"]
        assert "/v1/library/full-auto/execute" in schema["paths"]
        assert "/v1/library/full-auto/item-undo/preview" in schema["paths"]
        assert "/v1/library/full-auto/item-undo/execute" in schema["paths"]
        full_auto_schema = schema["components"]["schemas"]["FullAutoRequest"]["properties"]
        assert {"naming_template", "path_update_mode"}.issubset(full_auto_schema)
        item_undo_schema = schema["components"]["schemas"]["FullAutoItemUndoRequest"]["properties"]
        assert "filename_operation_id" in item_undo_schema
        assert "/v1/library/provider-retries" in schema["paths"]
        assert "/v1/library/provider-retries/run-due" in schema["paths"]
        assert "/v1/library/provider-retries/prune/preview" in schema["paths"]
        assert "/v1/library/provider-retries/prune/execute" in schema["paths"]
        assert "/v1/library/rename/preview" in schema["paths"]
        assert "/v1/library/rename/execute" in schema["paths"]
        assert "/v1/library/rename/undo/{operation_id}" in schema["paths"]
        assert (
            "exact companion moves, skipping conflicting destinations"
            in schema["paths"]["/v1/library/rename/preview"]["post"]["description"].lower()
        )
        assert (
            "legacy track positions"
            in schema["paths"]["/v1/library/rename/preview"]["post"]["description"].lower()
        )
        assert (
            "flat naming keeps the current folder"
            in schema["paths"]["/v1/review/apply/preview"]["post"]["description"].lower()
        )
        assert "/v1/review/approve-all" in schema["paths"]
        assert "/v1/review/original-albums/recheck" in schema["paths"]
        assert "/v1/duplicates/auto-deduplicate/preview" in schema["paths"]
        assert "/v1/duplicates/auto-deduplicate/execute" in schema["paths"]
        assert "/v1/plex/status" in schema["paths"]
        assert "/v1/plex/libraries" in schema["paths"]
        assert "/v1/plex/compare" in schema["paths"]
        assert "/v1/plex/sync/preview" in schema["paths"]
        assert "/v1/plex/sync/execute" in schema["paths"]
        assert "/v1/plex/folder-sync/preview" in schema["paths"]
        assert "/v1/plex/folder-sync/execute" in schema["paths"]
        approval_schema = schema["components"]["schemas"]["ReviewDecisionRequest"]["properties"]
        assert {
            "lock_filename",
            "lock_title",
            "lock_artist",
            "lock_album",
            "lock_date",
            "lock_genre",
            "lock_composer",
            "lock_producer",
            "lock_publisher",
        }.issubset(approval_schema)
        assert "/v1/artwork/embed/execute" in schema["paths"]
        generic = client.post(
            "/v1/operations/library.inventory.list",
            json={"arguments": {"limit": 5}},
            headers={"Authorization": "Bearer test-token"},
        )
        assert generic.status_code == 200
        assert generic.json()["limit"] == 5
    service.close()


def test_api_root_crud_uses_same_service(tmp_path: Path) -> None:
    library = tmp_path / "music"
    library.mkdir()
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        response = client.post(
            "/v1/library/roots",
            json={"path": str(library), "recursive": True},
            headers=headers,
        )
        assert response.status_code == 200
        assert client.get("/v1/library/roots", headers=headers).json()["count"] == 1
        assert (
            client.delete(
                "/v1/library/roots", params={"path": str(library)}, headers=headers
            ).json()["removed"]
            is True
        )
    service.close()


def test_full_auto_api_forwards_explicit_naming_overrides_and_filename_undo() -> None:
    service = Mock(spec=AutomationService)
    service.preview_full_auto.return_value = {"confirmation_id": "preview"}
    service.execute_full_auto.return_value = {"count": 1}
    service.preview_full_auto_item_undo.return_value = {"confirmation_id": "undo-preview"}
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    body = {
        "paths": ["track.mp3"],
        "naming_template": "{artist} - {title}.mp3",
        "path_update_mode": "standardized",
    }
    with TestClient(app) as client:
        assert (
            client.post("/v1/library/full-auto/preview", json=body, headers=headers).status_code
            == 200
        )
        assert (
            client.post(
                "/v1/library/full-auto/execute",
                json={**body, "confirmation_id": "preview"},
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/v1/library/full-auto/item-undo/preview",
                json={"filename_operation_id": "filename-operation"},
                headers=headers,
            ).status_code
            == 200
        )

    service.preview_full_auto.assert_called_once_with(
        [Path("track.mp3")],
        naming_template="{artist} - {title}.mp3",
        path_update_mode="standardized",
    )
    service.execute_full_auto.assert_called_once_with(
        [Path("track.mp3")],
        confirmation_id="preview",
        naming_template="{artist} - {title}.mp3",
        path_update_mode="standardized",
    )
    service.preview_full_auto_item_undo.assert_called_once_with(
        metadata_operation_id=None,
        filename_operation_id="filename-operation",
        artwork_operation_ids=[],
    )


def test_every_convenience_route_delegates_to_the_shared_facade() -> None:
    service = Mock(spec=AutomationService)
    service.system_status.return_value = {"status": "ready"}
    service.capabilities.return_value = {"operations": []}
    for name in (
        "invoke",
        "list_roots",
        "add_root",
        "remove_root",
        "list_inventory",
        "get_inventory",
        "pipeline_summary",
        "scan",
        "list_jobs",
        "resume_job",
        "fingerprint",
        "identify",
        "provider_retry_status",
        "run_due_provider_retries",
        "preview_provider_retry_prune",
        "prune_provider_retries",
        "integrity_audit",
        "source_recovery_review",
        "lookup_written_twins",
        "process_library",
        "preview_filename_rename",
        "execute_filename_rename",
        "undo_filename_rename",
        "export_library",
        "list_review",
        "list_damaged_sources",
        "list_candidates",
        "get_dossier",
        "approve",
        "approve_values",
        "approve_all",
        "recheck_original_albums",
        "audit_proposal_quality",
        "recheck_proposal_quality",
        "reject",
        "preview_review_apply",
        "execute_review_apply",
        "undo_review_apply",
        "discover_artwork",
        "preview_artwork_embed",
        "execute_artwork_embed",
        "undo_artwork",
        "list_duplicates",
        "verify_duplicates",
        "preview_duplicate_recycle",
        "execute_duplicate_recycle",
        "preview_auto_deduplicate",
        "execute_auto_deduplicate",
        "restore_duplicate",
        "history",
        "recovery_attention",
        "reconcile_recovery_attention",
        "get_settings",
        "update_settings",
        "plex_status",
        "list_plex_libraries",
        "compare_plex",
        "list_plex_misfiled",
        "preview_plex_sync",
        "execute_plex_sync",
        "preview_plex_folder_sync",
        "execute_plex_folder_sync",
    ):
        getattr(service, name).return_value = {}
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    digest = "a" * 64
    candidate = {"path": "track.mp3", "candidate_id": "candidate"}
    decision = {**candidate, "reason": "test"}
    apply = {**candidate, "confirmation_id": "confirm"}
    artwork = {
        "path": "track.mp3",
        "candidate_id": "candidate",
        "image_id": 1,
        "provider_key": "apple",
        "confirmation_id": "confirm",
    }
    recycle = {
        "fingerprint_digest": digest,
        "path": "track.mp3",
        "confirmation_id": "confirm",
    }
    calls = (
        ("GET", "/health", None),
        ("GET", "/v1/capabilities", None),
        ("POST", "/v1/operations/system.status", {"arguments": {}}),
        ("GET", "/v1/library/roots", None),
        ("POST", "/v1/library/roots", {"path": ".", "recursive": True}),
        ("DELETE", "/v1/library/roots?path=.", None),
        ("GET", "/v1/library/inventory", None),
        ("GET", "/v1/library/inventory/item?path=track.mp3", None),
        ("GET", "/v1/library/pipeline-summary", None),
        ("POST", "/v1/library/scan", {"selected_files": ["track.mp3"]}),
        ("GET", "/v1/library/jobs", None),
        ("POST", "/v1/library/jobs/job/resume", None),
        ("POST", "/v1/library/fingerprint", {"paths": ["track.mp3"]}),
        ("POST", "/v1/library/identify", {"paths": ["track.mp3"]}),
        ("GET", "/v1/library/provider-retries", None),
        ("POST", "/v1/library/provider-retries/run-due?limit=5", None),
        ("POST", "/v1/library/provider-retries/prune/preview", None),
        (
            "POST",
            "/v1/library/provider-retries/prune/execute",
            {"confirmation_id": "confirm"},
        ),
        ("POST", "/v1/library/deep-research", {"paths": ["track.mp3"]}),
        ("POST", "/v1/library/integrity-audit", {"paths": ["track.mp3"]}),
        ("POST", "/v1/library/source-recovery/review", {"paths": ["track.mp3"]}),
        ("POST", "/v1/library/written-twins/lookup", {"paths": ["track.mp3"]}),
        ("POST", "/v1/library/process", {"paths": ["track.mp3"]}),
        ("POST", "/v1/library/rename/preview", {"paths": ["track.mp3"]}),
        (
            "POST",
            "/v1/library/rename/execute",
            {"paths": ["track.mp3"], "confirmation_id": "confirm"},
        ),
        ("POST", "/v1/library/rename/undo/operation", None),
        (
            "POST",
            "/v1/library/export",
            {"target": "out.json", "export_format": "json"},
        ),
        ("GET", "/v1/review", None),
        ("GET", "/v1/review?damaged_only=true", None),
        ("GET", "/v1/review/damaged-sources?limit=5", None),
        ("GET", "/v1/library/inventory?pipeline=damaged_source", None),
        ("GET", "/v1/review/candidates?path=track.mp3", None),
        ("GET", "/v1/review/dossier/candidate", None),
        # 0.7.69: a reason is the reject route's; the approve route refuses it (422).
        ("POST", "/v1/review/approve", candidate),
        (
            "POST",
            "/v1/review/approve-values",
            {"path": "track.mp3", "album": "Album", "evidence_note": "Liner notes."},
        ),
        ("POST", "/v1/review/approve-all", None),
        ("POST", "/v1/review/original-albums/recheck", None),
        ("GET", "/v1/review/proposal-quality", None),
        ("POST", "/v1/review/proposal-quality/recheck", None),
        ("POST", "/v1/review/reject", decision),
        ("POST", "/v1/review/apply/preview", candidate),
        ("POST", "/v1/review/apply/execute", apply),
        ("POST", "/v1/review/undo/operation", None),
        ("POST", "/v1/artwork/discover", candidate),
        # 0.7.69: a preview takes no confirmation_id (422).
        (
            "POST",
            "/v1/artwork/embed/preview",
            {k: v for k, v in artwork.items() if k != "confirmation_id"},
        ),
        ("POST", "/v1/artwork/embed/execute", artwork),
        ("POST", "/v1/artwork/undo/operation", None),
        ("GET", "/v1/duplicates", None),
        ("POST", f"/v1/duplicates/verify/{digest}", None),
        (
            "POST",
            "/v1/duplicates/recycle/preview",
            {k: v for k, v in recycle.items() if k != "confirmation_id"},
        ),
        ("POST", "/v1/duplicates/recycle/execute", recycle),
        ("POST", "/v1/duplicates/auto-deduplicate/preview", {"limit": 5}),
        (
            "POST",
            "/v1/duplicates/auto-deduplicate/execute",
            {"limit": 5, "confirmation_id": "confirm"},
        ),
        ("POST", "/v1/duplicates/restore/operation", None),
        ("GET", "/v1/history", None),
        ("GET", "/v1/history/recovery-attention", None),
        (
            "POST",
            "/v1/history/recovery-attention/reconcile",
            {"operation_ids": ["operation"]},
        ),
        ("GET", "/v1/settings", None),
        ("PATCH", "/v1/settings", {"changes": {"theme": "system"}}),
        ("GET", "/v1/plex/status", None),
        ("GET", "/v1/plex/libraries", None),
        ("POST", "/v1/plex/compare", {"paths": ["track.mp3"]}),
        ("POST", "/v1/plex/misfiled", {}),
        ("POST", "/v1/plex/misfiled", {"roots": ["."], "limit": 5}),
        ("POST", "/v1/plex/sync/preview", {"paths": ["track.mp3"], "refresh_catalog": True}),
        (
            "POST",
            "/v1/plex/sync/execute",
            {
                "paths": ["track.mp3"],
                "confirmation_id": "confirm",
                "leave_out": {"track.mp3": ["album_merge"]},
            },
        ),
        ("POST", "/v1/plex/folder-sync/preview", {"roots": ["."]}),
        (
            "POST",
            "/v1/plex/folder-sync/execute",
            {
                "roots": ["."],
                "confirmation_id": "confirm",
                "leave_out": {"track.mp3": ["album_merge"]},
            },
        ),
    )
    with TestClient(app) as client:
        for method, url, payload in calls:
            response = client.request(method, url, json=payload, headers=headers)
            assert response.status_code == 200, (method, url, response.text)


def test_truncated_frame_repair_routes_forward_to_the_service() -> None:
    service = Mock(spec=AutomationService)
    service.preview_truncated_frame_repair.return_value = {"preview_id": "p", "items": []}
    service.execute_truncated_frame_repair.return_value = {"repaired_count": 1}
    service.undo_truncated_frame_repair.return_value = {"outcome": "undone"}
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        preview = client.post(
            "/v1/audio/repair-truncated-frames/preview",
            json={"paths": ["track.mp3"]},
            headers=headers,
        )
        execute = client.post(
            "/v1/audio/repair-truncated-frames/execute",
            json={"paths": ["track.mp3"], "preview_id": "p"},
            headers=headers,
        )
        undo = client.post("/v1/audio/repair/undo", json={"operation_id": "op"}, headers=headers)
    assert (preview.status_code, execute.status_code, undo.status_code) == (200, 200, 200)
    service.execute_truncated_frame_repair.assert_called_once_with([Path("track.mp3")], "p")
    service.undo_truncated_frame_repair.assert_called_once_with("op")


def test_review_approve_values_route_records_a_manual_value_approval(tmp_path: Path) -> None:
    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-api-approve-values")
    service = AutomationService.open(seeded.app_paths)
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    note = "Label discography: the 1942 78 rpm single."
    try:
        with TestClient(app) as client:
            schema = client.get("/openapi.json").json()
            request_schema = schema["components"]["schemas"]["ReviewApproveValuesRequest"]
            assert set(request_schema["required"]) == {"path", "evidence_note"}
            assert "lock_filename" in request_schema["properties"]
            missing_note = client.post(
                "/v1/review/approve-values",
                json={"path": str(seeded.source_path), "album": "White Christmas"},
                headers=headers,
            )
            assert missing_note.status_code == 422
            bad_date = client.post(
                "/v1/review/approve-values",
                json={"path": str(seeded.source_path), "date": "1942/05/29", "evidence_note": note},
                headers=headers,
            )
            assert bad_date.status_code == 422
            nothing = client.post(
                "/v1/review/approve-values",
                json={"path": str(seeded.source_path), "evidence_note": note},
                headers=headers,
            )
            assert nothing.status_code == 400
            assert "at least one value" in nothing.json()["detail"]
            response = client.post(
                "/v1/review/approve-values",
                json={
                    "path": str(seeded.source_path),
                    "album": "White Christmas",
                    "date": "1942-05-29",
                    "evidence_note": note,
                },
                headers=headers,
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["approved"] is True
            assert body["provider"] == "manual-values"
            assert body["values"]["album"] == "White Christmas"
            history = client.get("/v1/history", headers=headers).json()
            assert history["decisions"][0]["reason"] == note
            assert history["decisions"][0]["origin"] == "manual"
    finally:
        service.close()
