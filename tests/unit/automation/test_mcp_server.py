import asyncio
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp import Client

from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback


def test_mcp_lists_typed_tools_and_calls_status(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            descriptions = {tool.name: tool.description or "" for tool in tools.tools}
            for name in ("review_approve", "review_approve_values", "review_decisions_record"):
                assert "a person must have listened" in descriptions[name].lower()
                assert "recording_accepted" in descriptions[name]
            assert "system_status" in names
            assert "library_list_inventory" in names
            assert "library_pipeline_summary" in names
            assert "review_apply_execute" in names
            assert "artwork_embed_execute" in names
            assert "library_process" in names
            assert "library_full_auto_preview" in names
            assert "library_full_auto_execute" in names
            assert "library_full_auto_item_undo_preview" in names
            assert "library_full_auto_item_undo_execute" in names
            assert "library_provider_retries_status" in names
            assert "library_provider_retries_run_due" in names
            assert "library_provider_retries_preview_prune" in names
            assert "library_provider_retries_prune" in names
            assert "library_source_recovery_review" in names
            assert "library_rename_preview" in names
            assert "library_rename_execute" in names
            assert "library_rename_undo" in names
            assert "review_approve_all" in names
            assert "review_approve_values" in names
            assert "review_recheck_original_albums" in names
            assert "duplicates_auto_deduplicate_preview" in names
            assert "duplicates_auto_deduplicate_execute" in names
            assert "maintenance_backups_status" in names
            assert "maintenance_backups_preview_clear" in names
            assert "maintenance_backups_clear" in names
            assert "plex_status" in names
            assert "plex_list_libraries" in names
            assert "plex_compare" in names
            assert "plex_misfiled_list" in names
            assert "plex_sync_preview" in names
            assert "plex_sync_execute" in names
            assert "plex_folder_sync_preview" in names
            assert "plex_folder_sync_execute" in names
            assert "operation_call" in names
            descriptions = {tool.name: tool.description or "" for tool in tools.tools}
            approve_tool = next(tool for tool in tools.tools if tool.name == "review_approve")
            assert "lock_filename" in approve_tool.input_schema["properties"]
            assert "lock_publisher" in approve_tool.input_schema["properties"]
            values_tool = next(tool for tool in tools.tools if tool.name == "review_approve_values")
            assert {"path", "evidence_note"} == set(values_tool.input_schema["required"])
            assert {"album", "album_artist", "date", "track_number", "lock_filename"}.issubset(
                values_tool.input_schema["properties"]
            )
            assert "evidence_note is required" in values_tool.description
            assert "rescan" in descriptions["library_scan"].lower()
            assert (
                "scanning alone does not prove" in descriptions["library_integrity_audit"].lower()
            )
            assert "original album release date" in descriptions["library_deep_research"].lower()
            assert "compilation-only results remain unresolved" in (
                descriptions["library_deep_research"].lower()
            )
            assert "album date" in descriptions["review_apply_preview"].lower()
            assert "track zero" in descriptions["review_apply_preview"].lower()
            assert (
                "exact companion moves, skipping conflicting destinations"
                in descriptions["library_rename_preview"].lower()
            )
            assert "legacy track positions" in descriptions["library_rename_preview"].lower()
            assert (
                "flat naming keeps the current folder"
                in descriptions["review_apply_preview"].lower()
            )
            result = await client.call_tool("system_status", {})
            assert result.is_error is False
            assert result.structured_content["status"] == "ready"
            catalog = await client.call_tool("system_capabilities", {})
            desktop_only = {
                item["name"] for item in catalog.structured_content["desktop_only_interactions"]
            }
            assert "settings.search_navigation" in desktop_only
            assert "library.audio.open_default_player" in desktop_only
            assert "review.current_artwork.open_viewer" in desktop_only
            assert "review.selection.atomic_refresh" in desktop_only
            assert "library.process.restart_checkpoint" in desktop_only
            generic = await client.call_tool(
                "operation_call",
                {"operation": "library.inventory.list", "arguments": {"limit": 5}},
            )
            assert generic.is_error is False
            assert generic.structured_content["limit"] == 5

    try:
        asyncio.run(exercise())
    finally:
        service.close()


def test_mcp_convenience_tools_delegate_to_shared_facade() -> None:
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
        "backup_status",
        "preview_backup_clear",
        "clear_backups",
        "scan",
        "fingerprint",
        "identify",
        "provider_retry_status",
        "run_due_provider_retries",
        "preview_provider_retry_prune",
        "prune_provider_retries",
        "integrity_audit",
        "preview_truncated_frame_repair",
        "execute_truncated_frame_repair",
        "undo_truncated_frame_repair",
        "source_recovery_review",
        "lookup_written_twins",
        "process_library",
        "preview_full_auto",
        "execute_full_auto",
        "preview_full_auto_item_undo",
        "execute_full_auto_item_undo",
        "preview_filename_rename",
        "execute_filename_rename",
        "undo_filename_rename",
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
        "preview_review_apply",
        "execute_review_apply",
        "discover_artwork",
        "preview_artwork_embed",
        "execute_artwork_embed",
        "undo_artwork",
    ):
        getattr(service, name).return_value = {}
    server = create_mcp_server(service)
    digest = "a" * 64
    calls = {
        "library_list_roots": {},
        "library_add_root": {"path": "."},
        "library_remove_root": {"path": "."},
        "library_list_inventory": {},
        "library_get_inventory": {"path": "track.mp3"},
        "library_pipeline_summary": {},
        "review_list": {},
        "review_list_damaged_sources": {"limit": 5},
        "review_list_candidates": {"path": "track.mp3"},
        "review_get_dossier": {"candidate_id": "candidate"},
        "review_proposal_quality_audit": {},
        "review_proposal_quality_recheck": {},
        "review_approve": {"path": "track.mp3", "candidate_id": "candidate"},
        "review_approve_values": {
            "path": "track.mp3",
            "album": "Album",
            "evidence_note": "Liner notes.",
        },
        "review_approve_all": {},
        "review_recheck_original_albums": {},
        "review_reject": {
            "path": "track.mp3",
            "candidate_id": "candidate",
            "reason": "test",
        },
        "settings_get": {},
        "settings_update": {"changes": {"theme": "system"}},
        "plex_status": {},
        "plex_list_libraries": {},
        "plex_compare": {"paths": ["track.mp3"]},
        "plex_misfiled_list": {"roots": ["."], "limit": 5},
        "plex_sync_preview": {"paths": ["track.mp3"], "refresh_catalog": True},
        "plex_sync_execute": {
            "paths": ["track.mp3"],
            "leave_out": {"track.mp3": ["album_merge"]},
            "confirmation_id": "confirm",
        },
        "plex_folder_sync_preview": {"roots": ["."]},
        "plex_folder_sync_execute": {
            "roots": ["."],
            "leave_out": {"track.mp3": ["album_merge"]},
            "confirmation_id": "confirm",
        },
        "maintenance_backups_status": {},
        "maintenance_backups_preview_clear": {"destination": "permanent"},
        "maintenance_backups_clear": {
            "destination": "permanent",
            "confirmation_id": "confirm",
        },
        "library_scan": {"roots": [], "selected_files": ["track.mp3"]},
        "library_fingerprint": {"paths": ["track.mp3"]},
        "library_identify": {"paths": ["track.mp3"]},
        "library_provider_retries_status": {},
        "library_provider_retries_run_due": {"limit": 5},
        "library_provider_retries_preview_prune": {},
        "library_provider_retries_prune": {"confirmation_id": "confirm"},
        "library_deep_research": {"paths": ["track.mp3"]},
        "library_integrity_audit": {"paths": ["track.mp3"]},
        "audio_repair_truncated_frames_preview": {"paths": ["track.mp3"]},
        "audio_repair_truncated_frames_execute": {"paths": ["track.mp3"], "preview_id": "p"},
        "audio_repair_undo": {"operation_id": "operation"},
        "library_source_recovery_review": {"paths": ["track.mp3"]},
        "library_written_twins_lookup": {"paths": ["track.mp3"]},
        "library_process": {"paths": ["track.mp3"]},
        "library_full_auto_preview": {
            "paths": ["track.mp3"],
            "naming_template": "{artist} - {title}.mp3",
            "path_update_mode": "standardized",
        },
        "library_full_auto_execute": {
            "paths": ["track.mp3"],
            "confirmation_id": "confirm",
            "naming_template": "{artist} - {title}.mp3",
            "path_update_mode": "standardized",
        },
        "library_full_auto_item_undo_preview": {
            "metadata_operation_id": "metadata-operation",
            "filename_operation_id": "filename-operation",
            "artwork_operation_ids": ["artwork-operation"],
        },
        "library_full_auto_item_undo_execute": {
            "confirmation_id": "confirm",
            "metadata_operation_id": "metadata-operation",
            "filename_operation_id": "filename-operation",
            "artwork_operation_ids": ["artwork-operation"],
        },
        "library_rename_preview": {"paths": ["track.mp3"]},
        "library_rename_execute": {
            "paths": ["track.mp3"],
            "confirmation_id": "confirm",
        },
        "library_rename_undo": {"operation_id": "operation"},
        "duplicates_list": {},
        "duplicates_verify": {"fingerprint_digest": digest},
        "duplicates_recycle_preview": {
            "fingerprint_digest": digest,
            "path": "track.mp3",
        },
        "duplicates_recycle_execute": {
            "fingerprint_digest": digest,
            "path": "track.mp3",
            "confirmation_id": "confirm",
        },
        "duplicates_auto_deduplicate_preview": {},
        "duplicates_auto_deduplicate_execute": {"confirmation_id": "confirm"},
        "duplicates_restore": {"operation_id": "operation"},
        "history_list": {},
        "history_recovery_attention": {},
        "history_recovery_attention_reconcile": {"operation_ids": ["operation"]},
        "review_apply_preview": {"path": "track.mp3", "candidate_id": "candidate"},
        "review_apply_execute": {
            "path": "track.mp3",
            "candidate_id": "candidate",
            "confirmation_id": "confirm",
        },
        "artwork_discover": {"path": "track.mp3", "candidate_id": "candidate"},
        "artwork_embed_preview": {
            "path": "track.mp3",
            "candidate_id": "candidate",
            "image_id": 1,
            "provider_key": "apple",
        },
        "artwork_embed_execute": {
            "path": "track.mp3",
            "candidate_id": "candidate",
            "image_id": 1,
            "provider_key": "apple",
            "confirmation_id": "confirm",
        },
        "artwork_undo": {"operation_id": "operation"},
    }

    async def exercise() -> None:
        async with Client(server) as client:
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())


def test_mcp_review_approve_values_forwards_every_argument() -> None:
    service = Mock(spec=AutomationService)
    service.approve_values.return_value = {"approved": True}
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            result = await client.call_tool(
                "review_approve_values",
                {
                    "path": "track.mp3",
                    "evidence_note": "Liner notes.",
                    "album": "Album",
                    "date": "1985",
                    "producer": "Test producer",
                    "publisher": "Test publisher",
                    "track_number": 3,
                    "lock_filename": True,
                    "lock_album_artist": True,
                    "lock_disc": True,
                    "release_candidate_id": "research-candidate",
                    "bind_proposal": True,
                },
            )
            assert result.is_error is False
            assert result.structured_content == {"approved": True}

    asyncio.run(exercise())
    service.approve_values.assert_called_once_with(
        Path("track.mp3"),
        evidence_note="Liner notes.",
        title=None,
        artist=None,
        album="Album",
        album_artist=None,
        date="1985",
        genre=None,
        composer=None,
        producer="Test producer",
        publisher="Test publisher",
        track_number=3,
        track_total=None,
        disc_number=None,
        disc_total=None,
        lock_filename=True,
        lock_title=False,
        lock_artist=False,
        lock_album=False,
        lock_date=False,
        lock_genre=False,
        lock_composer=False,
        lock_album_artist=True,
        lock_track=False,
        lock_disc=True,
        release_candidate_id="research-candidate",
        bind_proposal=True,
        clear=None,  # 0.7.96 (part B)
    )
