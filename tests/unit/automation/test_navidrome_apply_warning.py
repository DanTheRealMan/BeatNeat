"""Navidrome's combined-change warning appears in the existing Apply preview."""

from contextlib import closing
from types import SimpleNamespace

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def test_navidrome_warning_counts_a_change_in_capitals(tmp_path):
    from beatneat.application.media_server_settings import (
        NavidromeConnection,
        navidrome_apply_warning,
    )

    manifest = SimpleNamespace(
        requires_source_removal=False,
        source=SimpleNamespace(path=tmp_path / "Artist" / "Track.mp3"),
        target_path=tmp_path / "ARTIST" / "Track.mp3",
    )
    warning = navidrome_apply_warning(NavidromeConnection(enabled=True), [manifest])
    assert warning and "release-track" in warning
    assert "recording ID" in warning


def test_apply_previews_warn_about_navidrome_without_changing_confirmations(tmp_path):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-navidrome")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "standardized",
                "naming_template": "{artist}/{title}.mp3",
            }
        )
        path, candidate = seeded.source_path, seeded.candidate_id
        service.approve(path, candidate)
        second_path, second_candidate = _second_track(service, seeded, "another.mp3", "Another")
        source_bytes = path.read_bytes()
        selections = [
            {"path": str(path), "candidate_id": candidate},
            {"path": str(second_path), "candidate_id": second_candidate},
        ]
        single = service.preview_review_apply(path, candidate)
        bulk = service.preview_bulk_review_apply(selections)
        assert single["path_change_kind"] == "move" and bulk["path_changes"]
        assert single.get("navidrome_warning") is None
        assert bulk.get("navidrome_warning") is None

        def connect(folder):
            service.update_settings(
                {
                    "media_server_navidrome": {
                        "enabled": True,
                        "url": "https://media.example.invalid",
                        "username": "fixture",
                        "mappings": [{"local_root": str(folder), "library_id": 1}],
                    }
                }
            )

        connect(tmp_path / "Elsewhere")
        enabled_single = service.preview_review_apply(path, candidate)
        enabled_bulk = service.preview_bulk_review_apply(selections)
        warning = enabled_single["navidrome_warning"]
        assert "MusicBrainz ID" in warning and "plays, ratings and playlist places" in warning
        assert warning == enabled_bulk["navidrome_warning"]
        assert enabled_single["confirmation_id"] == single["confirmation_id"]
        assert enabled_bulk["confirmation_id"] == bulk["confirmation_id"]
        assert (
            service.preview_review_apply(path, candidate, path_update_mode="keep_current")[
                "navidrome_warning"
            ]
            is None
        )
        # 0.8.67: in a mapped folder the tags go first, so nothing is lost and nothing warns.
        connect(seeded.media_directory)
        for mapped, before in (
            (service.preview_review_apply(path, candidate), single),
            (service.preview_bulk_review_apply(selections), bulk),
        ):
            assert mapped["navidrome_warning"] is None
            assert "after Navidrome has read" in mapped["navidrome_note"]
            assert mapped["confirmation_id"] != before["confirmation_id"]
        assert path.read_bytes() == source_bytes


def test_navidrome_settings_refuse_a_credential_before_saving_or_queuing(tmp_path):
    fake_key = "synthetic-credential-supplied-in-settings"
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        changes = {"media_server_navidrome": {"api_key": fake_key}}
        for update in (
            lambda: service.update_settings(changes),
            lambda: service.submit_operation_run("settings.update", {"changes": changes}),
        ):
            with pytest.raises(ValueError, match="Store the Navidrome API key") as rejected:
                update()
            assert fake_key not in str(rejected.value)
        assert service.get_settings()["media_server_navidrome"]["enabled"] is False
