"""Settings > Artwork > Web fallback policy governs reviewed web covers in Full Auto (0.7.17)."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import beatneat.automation.service as automation_module
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


def test_provider_gate_admits_web_covers_only_when_reviewed_and_allowed() -> None:
    allowed = automation_module._full_auto_artwork_provider_allowed
    for reviewed in (False, True):
        for policy in (False, True):
            assert allowed("itunes", reviewed=reviewed, allow_reviewed_web_artwork=policy)
            assert not allowed("local", reviewed=reviewed, allow_reviewed_web_artwork=policy)
            assert not allowed("plex", reviewed=reviewed, allow_reviewed_web_artwork=policy)
            assert allowed("brave", reviewed=reviewed, allow_reviewed_web_artwork=policy) is (
                reviewed and policy
            )
    # The original-release authority itself never extends to web search.
    assert not automation_module._full_auto_artwork_has_original_release_authority("brave")


def test_full_auto_preview_binds_the_web_fallback_policy(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-web-policy-preview")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        off = service.preview_full_auto([seeded.source_path])
        service.update_settings({"allow_web_artwork_in_full_auto": True})
        on = service.preview_full_auto([seeded.source_path])

        assert off["preview"]["settings"]["allow_web_artwork_in_full_auto"] is False
        assert on["preview"]["settings"]["allow_web_artwork_in_full_auto"] is True
        assert off["preview_id"] != on["preview_id"]
        with pytest.raises(ValueError, match="current exact batch"):
            service.execute_full_auto(
                [seeded.source_path], confirmation_id=str(off["confirmation_id"])
            )
    finally:
        service.close()


@pytest.mark.parametrize(
    ("policy", "reviewed", "embedded"),
    [
        (False, False, False),
        (False, True, False),
        (True, False, False),
        (True, True, True),
    ],
)
def test_full_auto_embeds_a_web_cover_only_when_reviewed_under_the_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy: bool,
    reviewed: bool,
    embedded: bool,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-web-policy-execute")
    service = AutomationService.open(seeded.app_paths)
    calls: list[str] = []
    embedded_providers: list[str] = []
    web_image = {"image_id": 7, "provider_key": "brave", "width": 600, "height": 600}
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
                "allow_web_artwork_in_full_auto": policy,
            }
        )
        review_item = service._review_queue_item(seeded.source_path)
        assert review_item is not None
        eligible = replace(
            review_item,
            review_state="required",
            reason="High-confidence provider evidence agrees with the explicit filename.",
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {"requested": 1})
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (eligible, False))
        monkeypatch.setattr(
            service, "approve", lambda _path, _candidate_id, **_kwargs: {"approved": True}
        )
        # Only the guarded web fallback offered a cover (every catalog was empty).
        monkeypatch.setattr(
            service,
            "discover_artwork",
            lambda _path, _candidate_id: {
                "candidates": [{"image": web_image}],
                "recommended_candidate": {"image": web_image},
            },
        )

        def artwork_preview(*_args: Any, **kwargs: Any) -> dict[str, Any]:
            embedded_providers.append(str(kwargs["provider_key"]))
            calls.append("artwork_preview")
            return {"confirmation_id": "art-plan"}

        monkeypatch.setattr(service, "_preview_artwork_embed", artwork_preview)
        monkeypatch.setattr(
            service,
            "execute_artwork_embed",
            lambda *_args, **_kwargs: (
                calls.append("artwork_execute")
                or {"receipts": [{"operation_id": "artwork-operation"}]}
            ),
        )
        monkeypatch.setattr(
            service,
            "preview_review_apply",
            lambda *_args, **_kwargs: {
                "confirmation_id": "apply-plan",
                "source_removal_confirmation_id": None,
            },
        )
        monkeypatch.setattr(
            service,
            "execute_review_apply",
            lambda *_args, **_kwargs: {"operation_id": "metadata-operation"},
        )
        monkeypatch.setattr(automation_module, "shared_provider_circuit_status", lambda: [])
        choices = (
            {str(seeded.source_path): {"provider_key": "brave", "image_id": 7}}
            if reviewed
            else None
        )
        options: dict[str, Any] = {} if choices is None else {"artwork_choices": choices}
        preview = service.preview_full_auto([seeded.source_path], **options)

        result = service.execute_full_auto(
            [seeded.source_path],
            confirmation_id=str(preview["confirmation_id"]),
            **options,
        )

        item = result["items"][0]
        if embedded:
            assert calls == ["artwork_preview", "artwork_execute"]
            assert embedded_providers == ["brave"]
            assert item["artwork_operation_ids"] == ["artwork-operation"]
            assert item.get("artwork_retry_required") is not True
        else:
            assert calls == []
            assert item["artwork_retry_required"] is True
            warning = next(text for text in item["warnings"] if "Artwork was not embedded" in text)
            if reviewed:
                assert "Web fallback policy" in warning
            else:
                assert "require manual review" in warning
    finally:
        service.close()
