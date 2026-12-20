"""Classical fields join only confirmed manual Apply manifests."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import pytest

from beatneat.application import uat_seed
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.ui.review_apply_controller import ReviewApplyController

_FIELDS = {"work": "Invented Piano Suite", "movement_name": "Andante", "movement_number": 2}


def _cache_recording(service, *, movement=None, recording_id=uat_seed._RECORDING_ID, expired=False):
    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        ProviderCacheRepository(session).upsert(
            provider="musicbrainz",
            key=f"recording-work-credits:v1:{recording_id}",
            payload={
                "classical_movement": (
                    None
                    if movement is None
                    else {
                        "tags": movement,
                        "work_id": "12345678-1234-4234-9234-123456789001",
                        "movement_id": "12345678-1234-4234-9234-123456789002",
                    }
                )
            },
            retrieved_at=now - timedelta(days=2),
            expires_at=now + timedelta(days=-1 if expired else 1),
        )


def _preview(service, seeded):
    return service.preview_review_apply(seeded.source_path, seeded.candidate_id)


def _execute(service, seeded, preview):
    return service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )


def test_manual_preview_binds_classical_values_and_rejects_a_changed_plan(tmp_path: Path):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-classical")
    original = seeded.source_path.read_bytes()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.approve(seeded.source_path, seeded.candidate_id)
        _cache_recording(service, movement=_FIELDS)
        off = _preview(service, seeded)
        assert off["manifest"]["managed_values"].get("classical_tags") is None

        service.update_settings({"classical_work_tags": True})
        preview = _preview(service, seeded)
        assert preview["manifest"]["managed_values"]["classical_tags"] == _FIELDS
        assert preview["confirmation_id"] != off["confirmation_id"]

        _cache_recording(service, movement={**_FIELDS, "movement_number": 3})
        with pytest.raises(
            ValueError, match=r"what would be written for .* changed since the preview"
        ):
            _execute(service, seeded, preview)
        assert seeded.source_path.read_bytes() == original

        _cache_recording(service, movement=_FIELDS)
        result = _execute(service, seeded, preview)
        observed = inspect_media(Path(result["target_path"])).metadata
        assert (observed.work, observed.movement_name, observed.movement_number) == (
            "Invented Piano Suite",
            "Andante",
            "2",
        )
        service.undo_review_apply(result["operation_id"])
        assert seeded.source_path.read_bytes() == original


def test_review_apply_binds_classical_tags_and_the_companion_to_one_confirmation(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-classical-companion")
    source = seeded.source_path
    original_audio = source.read_bytes()
    companion = source.with_suffix(".lrc")
    lyrics = b"[00:00.00]Synthetic lyrics"
    companion.write_bytes(lyrics)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings(
            {
                "classical_work_tags": True,
                "path_update_mode": "standardized",
                "naming_template": "{artist} - {title}.mp3",
            }
        )
        service.approve(source, seeded.candidate_id)
        _cache_recording(service, movement=_FIELDS)
        preview = _preview(service, seeded)
        assert preview["manifest"]["managed_values"]["classical_tags"] == _FIELDS
        target = Path(preview["manifest"]["target_path"])
        companion_target = target.with_suffix(".lrc")
        assert [item["target_path"] for item in preview["companions"]] == [str(companion_target)]

        companion.write_bytes(lyrics + b" changed")
        with pytest.raises(
            ValueError, match=r"what would be written for .* changed since the preview"
        ):
            _execute(service, seeded, preview)
        assert source.read_bytes() == original_audio
        assert companion.read_bytes() == lyrics + b" changed"
        assert not target.exists() and not companion_target.exists()

        preview = _preview(service, seeded)
        result = _execute(service, seeded, preview)
        assert inspect_media(target).metadata.work == _FIELDS["work"]
        assert companion_target.read_bytes() == lyrics + b" changed"
        assert not source.exists() and not companion.exists()

        service.undo_review_apply(result["operation_id"])
        assert source.read_bytes() == original_audio
        assert companion.read_bytes() == lyrics + b" changed"
        assert not target.exists() and not companion_target.exists()


def test_desktop_and_automation_use_the_same_unambiguous_cached_recording(tmp_path: Path):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-classical-desktop")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"classical_work_tags": True})
        service.approve(seeded.source_path, seeded.candidate_id)
        _cache_recording(
            service, movement=_FIELDS, recording_id="12345678-1234-4234-9234-123456789003"
        )
        assert _preview(service, seeded)["manifest"]["managed_values"].get("classical_tags") is None
        _cache_recording(service, movement=_FIELDS, expired=True)
        assert _preview(service, seeded)["manifest"]["managed_values"].get("classical_tags") is None
        _cache_recording(service, movement={**_FIELDS, "movement_number": True})
        assert _preview(service, seeded)["manifest"]["managed_values"].get("classical_tags") is None
        _cache_recording(service, movement=_FIELDS)

        window = SimpleNamespace(
            _session_factory=service.session_factory,
            _user_settings=service._settings(),
            _library_spelling_cache=lambda: service._library_spellings,
            _library_album_cache=lambda: service._library_albums,
        )

        class DesktopManifest:
            _window = window
            _build_safe_manifest = ReviewApplyController._build_safe_manifest
            _build_file_manifest = ReviewApplyController._build_file_manifest

        desktop, _, _, path_hold = DesktopManifest()._build_file_manifest(
            path=seeded.source_path,
            candidate_id=seeded.candidate_id,
            lock_title=False,
            lock_artist=True,
            lock_album=True,
        )
        assert path_hold is None
        assert desktop.managed_values.classical_tags is not None
        assert desktop.managed_values.classical_tags.document() == _FIELDS
        assert _preview(service, seeded)["manifest"]["managed_values"]["classical_tags"] == _FIELDS

        automatic = service._build_file_manifest(
            path=seeded.source_path,
            candidate_id=seeded.candidate_id,
            lock_title=False,
            lock_artist=False,
            lock_album=False,
        ).manifest
        assert automatic.managed_values.classical_tags is None


def test_bulk_apply_shows_only_each_approved_recordings_work(tmp_path: Path):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-classical-bulk")
    second = seeded.source_path.with_name("Another source.mp3")
    original = seeded.source_path.read_bytes()
    copyfile(seeded.source_path, second)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(selected_files=[second])
        with service.session_factory.begin() as session:
            second_candidate = IdentificationReviewRepository(session).replace_candidates(
                second,
                (
                    CandidateProposal(
                        provider="musicbrainz",
                        provider_recording_id="12345678-1234-4234-9234-123456789003",
                        provider_release_id=None,
                        title="Another recording",
                        artist="Synthetic Artist",
                        album="Another work",
                        release_group_id=None,
                        release_date=None,
                        original_release_date=None,
                        edition=None,
                        source_url=None,
                        confidence_score=0.95,
                        rank=1,
                        query_summary="Synthetic candidate.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )[0]
        service.update_settings({"classical_work_tags": True})
        service.approve(seeded.source_path, seeded.candidate_id)
        service.approve(second, second_candidate.id)
        _cache_recording(service, movement=_FIELDS)
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(second), "candidate_id": second_candidate.id},
        ]
        preview = service.preview_bulk_review_apply(selections)
        managed = {
            row["manifest"]["source"]["path"]: row["manifest"]["managed_values"]["classical_tags"]
            for row in preview["plan"]["members"]
        }
        assert managed == {str(seeded.source_path): _FIELDS, str(second): None}
        receipt = service.execute_bulk_review_apply(
            selections, confirmation_id=preview["confirmation_id"]
        )
        assert inspect_media(seeded.source_path).metadata.work == _FIELDS["work"]
        assert inspect_media(second).metadata.work is None
        service.undo_bulk_review_apply(receipt["operation_id"])
        assert seeded.source_path.read_bytes() == second.read_bytes() == original
