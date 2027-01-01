"""0.8.61 (part repair-on-apply): an approved damaged file is repaired first, or skipped.

Through the shared automation service (the HTTP API, MCP and
the command line call the same operations): an approved file whose stored integrity audit found
damage is repaired first when one of the app's lossless repairs fixes every finding (the
final-frame trim, the duration header repair, the FLAC repair), each through its own verified
transaction and Undo; the file is audited again and its tags are written only when the audit
passes. Otherwise, or under "Skip it", the file is skipped with its reason and nothing changes.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.application.audio_integrity import AUDIT_VERSION
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.audio.media import inspect_media
from beatneat.automation import apply_repairs
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.apply_damage import stored_skip_reason
from beatneat.domain.identification import CandidateProposal

needs_lame = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")
needs_ffmpeg = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")
# MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417-byte frames.
_FRAME = bytes.fromhex("fffb9000") + bytes(413)
_PARTIAL = 150
TRUNCATED = [
    {
        "code": "truncated_final_frame",
        "severity": "fail",
        "summary": "A final MPEG frame header declares bytes beyond the available audio tail.",
    }
]
HEADER = [
    {
        "code": "duration_header_wrong",
        "severity": "fail",
        "summary": "The file's header gives a playing time of 2.0 s; its frames play 4.0 s.",
    }
]
FLAC_STRUCTURE = [
    {
        "code": "flac_structure_invalid",
        "severity": "fail",
        "summary": "The first FLAC audio frame header is invalid.",
    }
]
UNREPAIRABLE = [
    {
        "code": "mpeg_header_missing",
        "severity": "fail",
        "summary": "No consecutive MPEG Layer III audio frames were found near the start.",
    }
]


# ---- fixtures ------------------------------------------------------------------------------------


def _store_audit(service: AutomationService, path: Path, findings: list[dict[str, str]]) -> None:
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state="fail",
            summary=f"Fail · {len(findings)} audit finding(s)",
            findings_document=json.dumps(findings, separators=(",", ":"), sort_keys=True),
            audit_version=AUDIT_VERSION,
            checked_at=datetime(2026, 11, 27, tzinfo=UTC),
        )


def _rewrite(service: AutomationService, path: Path, data: bytes) -> None:
    """Replace a scanned file's bytes, keeping its research and approval bound to it."""

    prior = path.stat()
    path.write_bytes(data)
    current = path.stat()
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        repository.project_artwork_source_identity(
            path=path,
            size_bytes=current.st_size,
            modified_time_ns=current.st_mtime_ns,
            status="ok",
        )
        IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
            inventory_record_id=record.id,
            previous_size_bytes=prior.st_size,
            previous_modified_time_ns=prior.st_mtime_ns,
            size_bytes=current.st_size,
            modified_time_ns=current.st_mtime_ns,
        )


def _truncated(tagged: bytes) -> bytes:
    """Keep the ID3v2 tag, then 400 whole frames and a 150-byte partial final frame."""

    size = (tagged[6] << 21) | (tagged[7] << 14) | (tagged[8] << 7) | tagged[9]
    tag_end = 10 + size + (10 if tagged[5] & 0x10 else 0)
    return tagged[:tag_end] + _FRAME * 400 + _FRAME[:_PARTIAL]


def _seeded(tmp_path: Path, name: str, **settings: Any) -> tuple[UatSeedResult, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings({"backup_directory": str(seeded.backup_directory), **settings})
    service.approve(seeded.source_path, seeded.candidate_id)
    return seeded, service


def _truncate_seeded(service: AutomationService, seeded: UatSeedResult) -> bytes:
    _rewrite(service, seeded.source_path, _truncated(seeded.source_path.read_bytes()))
    _store_audit(service, seeded.source_path, TRUNCATED)
    return seeded.source_path.read_bytes()


def _second_track(
    service: AutomationService, seeded: UatSeedResult, name: str, title: str
) -> tuple[Path, str]:
    second = seeded.source_path.with_name(name)
    copyfile(seeded.source_path, second)
    service.scan(selected_files=[second])
    candidate = _candidate(service, second, title)
    return second, candidate


def _candidate(service: AutomationService, path: Path, title: str) -> str:
    with service.session_factory.begin() as session:
        # This proposal belongs to no research run. A written song still has its last one.
        song = InventoryRepository(session).get_by_path(path)
        assert song is not None
        session.get_one(InventoryRecordModel, song.id).current_identification_run_id = None
        candidate = IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                CandidateProposal(
                    provider="musicbrainz",
                    provider_recording_id="12345678-1234-4234-9234-1234567890ab",
                    provider_release_id=None,
                    title=title,
                    artist="Synthetic Artist",
                    album="Synthetic Repairs",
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
    service.approve(path, candidate.id)
    return str(candidate.id)


def _apply(service: AutomationService, path: Path, candidate_id: str) -> dict[str, Any]:
    preview = service.preview_review_apply(path, candidate_id)
    return service.execute_review_apply(
        path,
        candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )


def _library_service(tmp_path: Path, **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    (tmp_path / "backups").mkdir()
    service.add_root(library)
    service.scan(roots=[library])
    service.update_settings({"backup_directory": str(tmp_path / "backups"), **settings})
    return service


def _state(service: AutomationService, path: Path) -> str | None:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    return None if record is None else record.audio_integrity_state


# ---- repair first, then apply: each repair kind -------------------------------------------------


def test_a_truncated_final_frame_is_trimmed_audited_and_then_tagged(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "trim")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert preview["writable"] is True
        (step,) = preview["repairs"]["steps"]
        assert step["text"] == f"Repair: trim 1 truncated final frame ({_PARTIAL} bytes)"
        assert step["kind"] == "final_frames" and step["undo_operation"] == "audio.repair.undo"
        # The confirmation binds the repair: the manifest's own id is no longer enough.
        assert preview["confirmation_id"] != preview["manifest"]["manifest_id"]
        with pytest.raises(ValueError, match="confirmation does not match"):
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["manifest"]["manifest_id"]),
            )
        assert seeded.source_path.read_bytes() == original

        result = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        target = Path(result["target_path"])
        (repair,) = result["repairs"]
        assert repair["kind"] == "final_frames"
        assert repair["undo"]["operation"] == "audio.repair.undo"
        assert locate_truncated_final_frame(target.read_bytes()) is None
        assert inspect_media(target).metadata.title == "Synthetic Verified Title"
        # The audit after the trim: a write of tags alone keeps what is known of the sound.
        assert _state(service, target) == "pass"
        # The trim's own receipt keeps the exact original for its Undo.
        assert repair["before_sha256"] != repair["after_sha256"]


@needs_lame
def test_a_wrong_duration_header_is_rewritten_then_tagged(tmp_path: Path) -> None:
    song = fx.zero_frames_mp3(tmp_path / "Music" / "Dave Matthews Band - Satellite.mp3")
    original = song.read_bytes()
    service = _library_service(tmp_path)
    with closing(service):
        candidate = _candidate(service, song, "Satellite (repaired)")
        _store_audit(service, song, HEADER)
        preview = service.preview_review_apply(song, candidate)
        (step,) = preview["repairs"]["steps"]
        assert step["kind"] == "duration_header"
        assert step["text"].startswith("Repair: rewrite the wrong duration header")
        result = _apply(service, song, candidate)
        (repair,) = result["repairs"]
        assert repair["undo"]["operation"] == "audio.lossless_repairs.undo"
        target = Path(result["target_path"])
        assert target.read_bytes() != original
        assert inspect_media(target).metadata.title == "Satellite (repaired)"
        # The repaired header needs no repair any more.
        again = service.preview_duration_header_repair([target])["items"][0]
        assert again["status"] == "not_needed"


@needs_ffmpeg
def test_a_flac_with_a_forgotten_padding_block_is_repaired_then_tagged(tmp_path: Path) -> None:
    track = fx.stray_padding_flac(
        tmp_path / "Music" / "John Coltrane" / "01. Part I- Acknowledgement.flac"
    )
    service = _library_service(tmp_path)
    with closing(service):
        candidate = _candidate(service, track, "Part I: Acknowledgement")
        _store_audit(service, track, FLAC_STRUCTURE)
        preview = service.preview_review_apply(track, candidate)
        (step,) = preview["repairs"]["steps"]
        assert step["kind"] == "flac_rebuild"
        assert step["plan"]["method"] == "metadata_block_repair"
        assert "metadata chain" in step["text"]
        result = _apply(service, track, candidate)
        (repair,) = result["repairs"]
        assert repair["kind"] == "flac_rebuild"
        target = Path(result["target_path"])
        assert inspect_media(target).metadata.title == "Part I: Acknowledgement"
        assert service.preview_flac_rebuild([target])["items"][0]["status"] == "not_needed"


# ---- refusals: everything goes back ----------------------------------------------------------


def test_a_repair_that_fails_skips_the_file_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "trim-fails")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        def refuse(source: Path, **_kwargs: Any) -> tuple[dict[str, Any], None]:
            return {"path": str(source), "outcome": "failed", "message": "disk said no"}, None

        monkeypatch.setattr(service, "_repair_truncated_frame_with_result", refuse)
        with pytest.raises(WriteRefusedError) as refused:
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        assert refused.value.refusal.reason == "damaged_source"
        assert "disk said no" in refused.value.refusal.message
        assert seeded.source_path.read_bytes() == original
        assert inspect_media(seeded.source_path).metadata.title != "Synthetic Verified Title"


def test_a_second_repair_that_fails_puts_the_first_one_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "two-steps")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        _store_audit(service, seeded.source_path, [*TRUNCATED, *HEADER])
        header = apply_repairs.RepairStep(
            "duration_header", "Repair: rewrite the wrong duration header", {"action": "x"}
        )
        planned = apply_repairs._plan_step

        def plan(ops: Any, kind: Any, path: Path, *, first: bool) -> Any:
            return (
                (header, None)
                if kind == "duration_header"
                else planned(ops, kind, path, first=first)
            )

        def run(*_args: Any, **_kwargs: Any) -> Any:
            raise apply_repairs.RepairRefused("the header repair was refused")

        monkeypatch.setattr(apply_repairs, "_plan_step", plan)
        monkeypatch.setattr(apply_repairs, "_run_lossless", run)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert [step["kind"] for step in preview["repairs"]["steps"]] == [
            "final_frames",
            "duration_header",
        ]
        with pytest.raises(WriteRefusedError, match="header repair was refused") as refused:
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        assert "Every repair of the file was put back" in refused.value.refusal.message
        # The trim ran and was undone: the exact original bytes are back.
        assert seeded.source_path.read_bytes() == original


def test_damage_no_repair_fixes_is_skipped_with_its_reason(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "unrepairable")
    with closing(service):
        _store_audit(service, seeded.source_path, UNREPAIRABLE)
        original = seeded.source_path.read_bytes()
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert preview["writable"] is False
        assert preview["write_refusal"]["reason"] == "damaged_source"
        assert "No repair in BeatNeat fixes this" in preview["write_refusal"]["message"]
        assert preview["repairs"]["skipped"] is True and preview["repairs"]["steps"] == []
        with pytest.raises(WriteRefusedError, match="No repair in BeatNeat"):
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        assert seeded.source_path.read_bytes() == original


def test_an_audit_that_still_fails_after_the_repair_puts_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "still-damaged")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        monkeypatch.setattr(
            apply_repairs, "recheck", lambda _service, _path: "Unexpected bytes follow the frames."
        )
        with pytest.raises(WriteRefusedError, match="still finds damage") as refused:
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        assert "Every repair of the file was put back" in refused.value.refusal.message
        assert seeded.source_path.read_bytes() == original
        assert inspect_media(seeded.source_path).metadata.title != "Synthetic Verified Title"


def test_a_tag_write_that_fails_after_the_repair_puts_the_repair_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.automation.service as automation_module

    seeded, service = _seeded(tmp_path, "write-fails")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        class Failing:
            def __init__(self, **_kwargs: Any) -> None:
                pass

            def apply(self, **_kwargs: Any) -> Any:
                raise MetadataMutationError("the staged copy failed its check")

        monkeypatch.setattr(automation_module, "MetadataMutationExecutor", Failing)
        with pytest.raises(MetadataMutationError, match="staged copy failed"):
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        assert seeded.source_path.read_bytes() == original


# ---- Skip it ---------------------------------------------------------------------------------


def test_skip_it_leaves_a_repairable_file_as_it_is(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "skip", approved_damage_handling="skip")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert preview["writable"] is False
        message = preview["write_refusal"]["message"]
        assert "When an approved file is damaged is set to Skip it" in message
        assert "approved_damage_handling" not in message
        with pytest.raises(WriteRefusedError, match="Skip it"):
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
            )
        assert seeded.source_path.read_bytes() == original


def test_album_mode_holds_only_the_tracks_apply_would_skip() -> None:
    truncated = json.dumps(TRUNCATED)
    flac = json.dumps(FLAC_STRUCTURE)
    unrepairable = json.dumps(UNREPAIRABLE)
    assert stored_skip_reason("fail", truncated, "repair_first") is None
    assert stored_skip_reason("fail", flac, "repair_first") is None
    assert "No repair" in str(stored_skip_reason("fail", unrepairable, "repair_first"))
    assert "Skip it" in str(stored_skip_reason("fail", truncated, "skip"))
    assert stored_skip_reason("pass", "[]", "skip") is None
    attention = json.dumps([{"code": "low_bitrate", "severity": "attention", "summary": "x"}])
    assert stored_skip_reason("attention", attention, "skip") is None


# ---- Undo order --------------------------------------------------------------------------------


def test_undo_takes_the_tags_alone_or_the_change_and_its_repair_together(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "undo")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        result = _apply(service, seeded.source_path, seeded.candidate_id)
        (repair,) = result["repairs"]
        # The repair's own Undo refuses while the tag change sits on the file.
        with pytest.raises(Exception, match="changed after the repair"):
            service.undo_truncated_frame_repair(repair["operation_id"])
        # Undo of the tag change alone keeps the repair.
        service.undo_review_apply(str(result["operation_id"]))
        assert seeded.source_path.read_bytes() == original[:-_PARTIAL]
        # Then the repair's own Undo puts the original back.
        service.undo_truncated_frame_repair(repair["operation_id"])
        assert seeded.source_path.read_bytes() == original


def test_undo_together_restores_the_exact_original_in_one_step(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "undo-together")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        result = _apply(service, seeded.source_path, seeded.candidate_id)
        undone = service.invoke(
            "review.undo", {"operation_id": result["operation_id"], "with_repairs": True}
        )
        assert undone["repairs_found"] == 1
        assert undone["repairs_undo_problems"] == []
        assert [item["kind"] for item in undone["repairs_undone"]] == ["final_frames"]
        assert seeded.source_path.read_bytes() == original


# ---- Bulk Apply ------------------------------------------------------------------------------


def _mixed_batch(
    tmp_path: Path, name: str, **settings: Any
) -> tuple[UatSeedResult, AutomationService, list[dict[str, str]], dict[str, bytes]]:
    seeded, service = _seeded(tmp_path, name, **settings)
    healthy, healthy_candidate = _second_track(service, seeded, "Healthy.mp3", "Healthy Title")
    broken, broken_candidate = _second_track(service, seeded, "Broken.mp3", "Broken Title")
    _truncate_seeded(service, seeded)
    _store_audit(service, broken, UNREPAIRABLE)
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(healthy), "candidate_id": healthy_candidate},
        {"path": str(broken), "candidate_id": broken_candidate},
    ]
    originals = {item["path"]: Path(item["path"]).read_bytes() for item in selections}
    return seeded, service, selections, originals


def test_bulk_apply_repairs_one_skips_one_and_writes_the_rest(tmp_path: Path) -> None:
    seeded, service, selections, originals = _mixed_batch(tmp_path, "bulk")
    with closing(service):
        preview = service.preview_bulk_review_apply(selections)
        assert preview["repair_count"] == 1
        (planned,) = preview["repairs"]
        assert planned["path"] == str(seeded.source_path)
        (left_out,) = preview["refused"]
        assert left_out["reason"] == "damaged_source"
        assert left_out["path"].endswith("Broken.mp3")
        assert len(preview["plan"]["members"]) == 2
        result = service.execute_bulk_review_apply(
            selections, confirmation_id=str(preview["confirmation_id"])
        )
        (repair,) = result["repairs"]
        assert repair["path"] == str(seeded.source_path)
        assert [item["path"] for item in result["refused"]] == [selections[2]["path"]]
        assert locate_truncated_final_frame(seeded.source_path.read_bytes()) is None
        assert inspect_media(Path(selections[1]["path"])).metadata.title == "Healthy Title"
        assert Path(selections[2]["path"]).read_bytes() == originals[selections[2]["path"]]
        # Activity offers the batch's Undo together with its repair.
        from beatneat.application.activity_feed import read_activity, read_activity_detail

        (batch,) = [
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.journal == "bulk"
        ]
        (together,) = read_activity_detail(service.session_factory, batch).undo_items
        assert together.with_repairs and together.undo_operation == "review.bulk_undo"
        assert together.operation_id == result["operation_id"]
        # Undo of the batch with its repairs brings every file back exactly.
        undone = service.undo_bulk_review_apply(str(result["operation_id"]), with_repairs=True)
        assert undone["repairs_found"] == 1 and undone["repairs_undo_problems"] == []
        for item in selections:
            assert Path(item["path"]).read_bytes() == originals[item["path"]]


def test_bulk_apply_leaves_out_a_file_whose_repair_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, selections, originals = _mixed_batch(tmp_path, "bulk-fails")
    with closing(service):
        third, third_candidate = _second_track(service, seeded, "Third.mp3", "Third Title")
        selections.append({"path": str(third), "candidate_id": third_candidate})
        preview = service.preview_bulk_review_apply(selections)

        def refuse(source: Path, **_kwargs: Any) -> tuple[dict[str, Any], None]:
            return {"path": str(source), "outcome": "failed", "message": "no room"}, None

        monkeypatch.setattr(service, "_repair_truncated_frame_with_result", refuse)
        result = service.execute_bulk_review_apply(
            selections, confirmation_id=str(preview["confirmation_id"])
        )
        assert result["repairs"] == []
        refused = {Path(item["path"]).name: item for item in result["refused"]}
        assert set(refused) == {"Synthetic Source.mp3", "Broken.mp3"}
        assert "no room" in refused["Synthetic Source.mp3"]["message"]
        assert seeded.source_path.read_bytes() == originals[str(seeded.source_path)]
        assert inspect_media(third).metadata.title == "Third Title"


def test_cancel_during_the_repairs_keeps_the_finished_ones_and_writes_no_tags(
    tmp_path: Path,
) -> None:
    """0.8.61 (Pause, Continue and Cancel): a Cancel between files writes no tags; the file
    repaired before it stays repaired, with its Undo, and the next file is never touched."""

    _seeded_batch, service, selections, originals = _mixed_batch(tmp_path, "bulk-stop")
    with closing(service):
        # A second damaged file, so the Cancel comes after one repair.
        healthy = Path(selections[1]["path"])
        _rewrite(service, healthy, _truncated(healthy.read_bytes()))
        _store_audit(service, healthy, TRUNCATED)
        originals[str(healthy)] = healthy.read_bytes()
        titles = {
            item["path"]: inspect_media(Path(item["path"])).metadata.title for item in selections
        }
        preview = service.preview_bulk_review_apply(selections)
        assert preview["repair_count"] == 2
        # Request Stop only once the first trim is on disk, independent of preflight polls.
        first = Path(selections[0]["path"])
        result = service.execute_bulk_review_apply(
            selections,
            confirmation_id=str(preview["confirmation_id"]),
            is_cancelled=lambda: first.read_bytes() != originals[str(first)],
        )
        assert result["cancelled"] is True and result["media_changed"] is True
        assert result["repairs_put_back"] is False
        (kept,) = result["repairs_kept"]
        assert Path(kept["path"]) == first
        assert "stays repaired, with its Undo" in result["message"]
        # The finished repair stays; the next file and every tag are as they were.
        assert first.read_bytes() != originals[str(first)]
        assert locate_truncated_final_frame(first.read_bytes()) is None
        assert healthy.read_bytes() == originals[str(healthy)]
        for item in selections:
            assert inspect_media(Path(item["path"])).metadata.title == titles[item["path"]]
        # Its Undo puts the file back exactly.
        service.invoke(kept["undo"]["operation"], kept["undo"]["arguments"])
        assert first.read_bytes() == originals[str(first)]


def test_a_cancel_between_two_repairs_of_one_file_puts_that_file_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = apply_repairs.DamagePlan(
        path=Path("C:/Music/Two steps.flac"),
        findings=("cut short", "wrong length"),
        codes=("truncated_final_frame", "duration_header"),
        steps=(
            apply_repairs.RepairStep("final_frames", "Repair: trim", {}),
            apply_repairs.RepairStep("duration_header", "Repair: header", {}),
        ),
    )
    first = apply_repairs.DoneRepair(
        plan.path, "final_frames", "a" * 32, "Repair: trim", "1" * 64, "2" * 64
    )
    ran: list[str] = []
    put_back: list[tuple[Any, ...]] = []

    def fake_step(_service: Any, step: Any, _path: Path, *, first: bool, **_kwargs: Any) -> Any:
        ran.append(step.kind)
        return first_repair

    first_repair = first
    monkeypatch.setattr(apply_repairs, "_run_step", fake_step)
    # 0.8.64: this plan has no file and no audit (its verdict check has its own tests).
    monkeypatch.setattr(apply_repairs, "_require_confirmed_verdict", lambda *_args: None)
    # 0.8.64: the Cancel's put-back keeps the repairs still open and reads the file after it
    # (this plan has no file: it reads back as it was).
    monkeypatch.setattr(
        apply_repairs,
        "undo_open",
        lambda _service, done, **_kwargs: (put_back.append(tuple(done)) or (), ()),
    )
    monkeypatch.setattr(
        apply_repairs, "_after_put_back", lambda *_args, **_kwargs: (" put back.", True)
    )
    cancelled = iter((False, True))
    batch = apply_repairs.run_batch(
        object(),  # type: ignore[arg-type]
        [plan],
        expected={},
        is_cancelled=lambda: next(cancelled, True),
    )
    # The first repair ran, the Cancel came before the second: the first was put back.
    assert ran == ["final_frames"]
    assert put_back == [(first,)]
    assert batch.stopped is True and batch.interrupted is not None
    assert batch.all_done() == () and batch.unrestored == {}


def test_repairs_pause_at_the_next_file_boundary() -> None:
    plans = [
        apply_repairs.DamagePlan(
            path=Path(f"C:/Music/{index}.mp3"),
            findings=("cut short",),
            codes=("truncated_final_frame",),
            steps=(apply_repairs.RepairStep("final_frames", "Repair: trim", {}),),
        )
        for index in range(3)
    ]
    ran: list[str] = []
    waits: list[int] = []

    def fake_run(
        _service: Any, plan: Any, *, expected: Any, is_cancelled: Any = None
    ) -> tuple[Any, ...]:
        ran.append(plan.path.name)
        return ()

    original = apply_repairs.run_repairs
    apply_repairs.run_repairs = fake_run  # type: ignore[assignment]
    try:
        batch = apply_repairs.run_batch(
            object(),  # type: ignore[arg-type]
            plans,
            expected={},
            wait_while_paused=lambda: waits.append(len(ran)) is None and len(ran) < 2,
        )
    finally:
        apply_repairs.run_repairs = original  # type: ignore[assignment]
    # Each file waited at its boundary; the wait that ended with a Cancel ended the batch.
    assert ran == ["0.mp3", "1.mp3"] and waits == [0, 1, 2]
    assert batch.stopped is True


# ---- parity and cost ---------------------------------------------------------------------------


@pytest.mark.allow_loopback
def test_http_mcp_and_cli_previews_list_the_same_repairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "parity")
    try:
        _truncate_seeded(service, seeded)
        arguments = {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}
        direct = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        invoked = service.invoke("review.apply.preview", arguments)
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            http = client.post(
                "/v1/review/apply/preview",
                json=arguments,
                headers={"Authorization": "Bearer test-token"},
            )
        assert http.status_code == 200

        async def call_mcp() -> dict[str, Any]:
            async with Client(create_mcp_server(service)) as mcp:
                result = await mcp.call_tool("review_apply_preview", arguments)
                assert result.is_error is False
                return dict(result.structured_content or {})

        mcp_preview = asyncio.run(call_mcp())
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    assert (
        main(["automation", "call", "review.apply.preview", "--input", json.dumps(arguments)]) == 0
    )
    cli = json.loads(capsys.readouterr().out)
    for result in (invoked, http.json(), mcp_preview, cli):
        assert result["repairs"] == direct["repairs"]
        assert result["confirmation_id"] == direct["confirmation_id"]
    assert direct["repairs"]["steps"][0]["kind"] == "final_frames"


def test_undamaged_files_cost_one_read_and_no_file_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "cost")
    with closing(service):
        second, candidate = _second_track(service, seeded, "Second.mp3", "Second Title")
        reads: list[int] = []
        stored = apply_repairs.stored_damage

        def counted(session_factory: Any, paths: Any) -> Any:
            found = stored(session_factory, list(paths))
            reads.append(len(found))
            return found

        def never(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("an undamaged file was planned or read")

        monkeypatch.setattr(apply_repairs, "stored_damage", counted)
        monkeypatch.setattr(apply_repairs, "plan_damage", never)
        monkeypatch.setattr(apply_repairs, "_read_tail", never)
        selections = [
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
            {"path": str(second), "candidate_id": candidate},
        ]
        preview = service.preview_bulk_review_apply(selections)
        assert preview["repairs"] == [] and preview["repair_count"] == 0
        assert preview["confirmation_id"] == preview["bulk_plan_id"]
        # One batched database read for the whole batch, nothing found.
        assert reads == [0]
        single = service.preview_review_apply(second, candidate)
        assert single["repairs"] is None
        assert single["confirmation_id"] == single["manifest"]["manifest_id"]


def test_the_catalog_names_the_setting_and_the_undo_argument(tmp_path: Path) -> None:
    _seeded_result, service = _seeded(tmp_path, "catalog")
    with closing(service):
        capabilities = {item["name"]: item for item in service.capabilities()["operations"]}
        for name in ("review.apply.preview", "review.apply.bulk_preview"):
            assert "When an approved file is damaged" in capabilities[name]["summary"]
        assert "with_repairs" in capabilities["review.undo"]["summary"]
        assert "with_repairs" in capabilities["review.bulk_undo"]["summary"]
        assert service._settings().approved_damage_handling == "repair_first"


# ---- Activity and the server confirmation --------------------------------------------------------


def test_activity_offers_the_change_and_its_repair_together(tmp_path: Path) -> None:
    from beatneat.application.activity_feed import read_activity, read_activity_detail

    seeded, service = _seeded(tmp_path, "activity")
    with closing(service):
        _truncate_seeded(service, seeded)
        result = _apply(service, seeded.source_path, seeded.candidate_id)
        feed = read_activity(service.session_factory)
        (write,) = [entry for entry in feed.entries if entry.journal == "file"]
        # The tag change's own Undo stays the tag change alone.
        assert write.undo_operation == "review.undo"
        detail = read_activity_detail(service.session_factory, write)
        (together,) = detail.undo_items
        assert together.with_repairs is True
        assert together.undo_operation == "review.undo"
        assert together.operation_id == result["operation_id"]
        assert together.title == "The tag change and the repair Apply ran first"
        # The trim is its own row with its own Undo.
        assert any(entry.journal == "audio_repair" for entry in feed.entries)


def test_the_details_open_without_reading_the_song_or_its_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Old backups are cleaned up in time; a write's details must still open (0.8.65)."""

    from beatneat.application import metadata_mutation
    from beatneat.application.activity_feed import read_activity, read_activity_detail

    seeded, service = _seeded(tmp_path, "activity-backup-gone")
    with closing(service):
        _truncate_seeded(service, seeded)
        result = _apply(service, seeded.source_path, seeded.candidate_id)
        (write,) = [
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.journal == "file"
        ]
        before = read_activity_detail(service.session_factory, write)
        Path(result["backup_path"]).unlink()

        def no_read(path: Path, *_args: object, **_kwargs: object) -> None:
            raise AssertionError(f"the details read a whole file: {path.name}")

        with monkeypatch.context() as patch:
            patch.setattr(metadata_mutation, "_identity", no_read)
            assert read_activity_detail(service.session_factory, write) == before
        # The Undo it offers still checks: nothing is changed without the backup.
        written = seeded.source_path.read_bytes()
        with pytest.raises(Exception, match="backup"):
            service.invoke("review.undo", {"operation_id": result["operation_id"]})
        assert seeded.source_path.read_bytes() == written


def test_a_write_without_a_repair_offers_no_undo_together(tmp_path: Path) -> None:
    from beatneat.application.activity_feed import read_activity, read_activity_detail

    seeded, service = _seeded(tmp_path, "activity-plain")
    with closing(service):
        _apply(service, seeded.source_path, seeded.candidate_id)
        (write,) = [
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.journal == "file"
        ]
        assert read_activity_detail(service.session_factory, write).undo_items == ()


def test_the_server_route_confirmation_lists_the_repair_before_the_tags(tmp_path: Path) -> None:
    from beatneat.application.mutation_plan import deserialize_mutation_manifest
    from beatneat.ui.server_review_apply import _review_confirmation

    seeded, service = _seeded(tmp_path, "server-confirmation")
    with closing(service):
        _truncate_seeded(service, seeded)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        manifests = [
            deserialize_mutation_manifest(
                json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            for item in preview["confirmation_manifests"]
        ]
        spec = _review_confirmation(preview, manifests, {}, keeping_current_cover=False)
    assert spec.rows[0].field == "Repair first"
    assert spec.rows[0].after == f"Repair: trim 1 truncated final frame ({_PARTIAL} bytes)"
    assert spec.steps[0].startswith("Repair the file first")
    assert "First, 1 repair of the damaged file" in spec.summary


def test_the_desktop_makes_no_service_for_undamaged_files(tmp_path: Path) -> None:
    from beatneat.ui.review_apply_repairs import plan_repairs

    seeded, service = _seeded(tmp_path, "desktop-cost")
    with closing(service):
        made: list[int] = []

        def factory() -> AutomationService:
            made.append(1)
            return service

        assert plan_repairs(service.session_factory, factory, [seeded.source_path]) == {}
        assert made == []
        _truncate_seeded(service, seeded)
        plans = plan_repairs(service.session_factory, factory, [seeded.source_path])
        assert made == [1] and len(plans) == 1


def test_bulk_apply_stop_keeps_the_first_committed_member_with_one_undo(tmp_path: Path) -> None:
    seeded, service = _seeded(
        tmp_path, "bulk-cancel-between-members", path_update_mode="keep_current"
    )
    other, candidate = _second_track(service, seeded, "Second Harbour.mp3", "New second title")
    choices = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(other), "candidate_id": candidate},
    ]
    started = {path: path.read_bytes() for path in (seeded.source_path, other)}
    let_stop = False

    def progress(done: int, _total: int, message: str) -> None:
        nonlocal let_stop
        if (
            done == 1
            and message.endswith(".mp3")
            and any(path.read_bytes() != before for path, before in started.items())
        ):
            let_stop = True

    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_bulk_review_apply(choices)
        result = service.execute_bulk_review_apply(
            choices,
            confirmation_id=preview["confirmation_id"],
            progress=progress,
            is_cancelled=lambda: let_stop,
        )
        assert result["cancelled"]
        (kept,) = result["stopped"]["kept"]
        written = Path(kept["source"])
        assert written.read_bytes() != started[written]
        (unwritten,) = [path for path in started if path != written]
        assert unwritten.read_bytes() == started[unwritten]
        undo = service.preview_stopped_batch_undo(result["operation_id"])
        assert undo["offered"] and len(undo["files"]) == 1
        restored = service.execute_stopped_batch_undo(
            result["operation_id"], confirmation_id=undo["confirmation_id"]
        )
        assert restored["undone_count"] == 1
        assert {path: path.read_bytes() for path in started} == started
    finally:
        service.close()
