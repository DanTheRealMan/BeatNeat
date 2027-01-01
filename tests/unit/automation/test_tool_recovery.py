"""The room response never changes a confirmed destination or authorizes a retry."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_repair_files import _checksum
from tests.unit.automation.test_repair_files import opened as opened
from tests.unit.automation.test_v0920_folder_rest_everywhere import approved

from beatneat.application.recovery_capacity import assess_recovery_capacity_for
from beatneat.application.run_capacity import allowed_for_run, offer
from beatneat.config import UserSettings


@pytest.mark.skipif(not fx.has_lame(), reason="Needs FFmpeg with libmp3lame")
@pytest.mark.parametrize("combined", [False, True])
def test_repair_recovers_the_actual_copy(tmp_path, opened, combined):
    song = _checksum(tmp_path / "Music" / "track.mp3")
    before = song.read_bytes()
    service = opened(backup_strategy="full_file")
    primary = Path(service._settings().backup_directory)
    primary.mkdir(exist_ok=True)
    (primary / "copy").write_bytes(b"kept")
    second = tmp_path / "Second"
    second.mkdir()
    service.update_settings(
        {
            "recovery_max_file_count": 1,
            "full_auto_recovery_response": "secondary",
            "secondary_recovery_directory": str(second),
        }
    )
    if combined:
        preview = service.preview_repair_files([song])
    else:
        preview = service.preview_duration_header_repair([song])
    assert str(second) in preview["recovery_notice"]
    assert song.read_bytes() == before
    if combined:
        result = service.execute_repair_files([song], confirmation_id=preview["confirmation_id"])
        undo = result["undo"]
        service.invoke(undo["operation"], undo["arguments"])
    else:
        result = service.execute_duration_header_repair(
            [song], confirmation_id=preview["confirmation_id"]
        )
        assert service.undo_lossless_repairs(run_id=result["run_id"])["undone_count"] == 1
    assert song.read_bytes() == before


@pytest.mark.parametrize("tool", ["rename", "apply", "bulk"])
def test_rebuild_confirm_recheck_and_undo(tmp_path: Path, tool: str) -> None:
    with named_library(tmp_path, naming_template="{title}.mp3", move_folder_rest=False) as library:
        service = library.service
        songs = library.album("Incoming", 2)
        selections = approved(library, songs) if tool != "rename" else []
        original = [path.read_bytes() for path in songs]
        main, second = tmp_path / "backups", tmp_path / "Other"
        main.mkdir(exist_ok=True)
        second.mkdir()
        (main / "one").write_bytes(b"one")
        (main / "two").write_bytes(b"two")
        service.update_settings(
            {
                "backup_strategy": "full_file",
                "recovery_max_file_count": 2,
                "full_auto_recovery_response": "secondary",
                "secondary_recovery_directory": str(second),
            }
        )

        def preview():
            if tool == "rename":
                return service.preview_filename_rename(songs)
            if tool == "apply":
                return service.preview_review_apply(songs[0], selections[0]["candidate_id"])
            return service.preview_bulk_review_apply(selections)

        def execute(plan):
            token = plan["confirmation_id"]
            if tool == "rename":
                return service.execute_filename_rename(songs, confirmation_id=token)
            removal = plan["source_removal_confirmation_id"]
            if tool == "apply":
                return service.execute_review_apply(
                    songs[0],
                    selections[0]["candidate_id"],
                    confirmation_id=token,
                    source_removal_confirmation_id=removal,
                )
            return service.execute_bulk_review_apply(
                selections, confirmation_id=token, source_removal_confirmation_id=removal
            )

        plan = preview()
        assert str(second) in plan["recovery_notice"]
        assert plan["recovery_capacity"]["allowed"]
        assert not list(second.iterdir())
        second.rename(tmp_path / "Previous")
        second.mkdir()
        with pytest.raises(ValueError):
            execute(plan)
        assert [path.read_bytes() for path in songs] == original
        fresh = preview()
        assert fresh["confirmation_id"] != plan["confirmation_id"]
        result = execute(fresh)
        assert service._settings().backup_directory == str(main)
        assert {p.name for p in main.iterdir()} == {"one", "two"}
        assert any(p.read_bytes() == original[0] for p in second.rglob("*") if p.is_file())
        undo = {
            "rename": service.undo_filename_rename,
            "apply": service.undo_review_apply,
            "bulk": service.undo_bulk_review_apply,
        }[tool]
        undo(result["operation_id"])
        assert [path.read_bytes() for path in songs] == original


@pytest.mark.parametrize("mode", ["pause", "cleanup", "secondary"])
def test_fixed_folder_message_and_no_one_run_bypass(tmp_path: Path, mode: str) -> None:
    root = tmp_path / "copies"
    root.mkdir()
    settings = UserSettings(
        backup_directory=str(root), recovery_max_file_count=1, full_auto_recovery_response=mode
    )

    def check():
        return assess_recovery_capacity_for(
            settings, root, planned_file_count=2, planned_bytes=321, reserve=False
        )

    assessment = check()
    assert not assessment.allowed
    assert "321" in assessment.message and "available" in assessment.message
    assert ("cleanup" in assessment.message) == (mode == "cleanup")
    assert ("usual folder only" in assessment.message) == (mode == "secondary")
    with allowed_for_run(offer(root, assessment)):
        assert not check().allowed
    assert not list(root.iterdir())


def test_a_fixed_tool_reports_its_destination_even_if_the_first_preview_fits(tmp_path: Path):
    settings = UserSettings(backup_directory=str(tmp_path), full_auto_recovery_response="secondary")
    assessment = assess_recovery_capacity_for(
        settings, tmp_path, planned_file_count=1, planned_bytes=1, reserve=False
    )
    assert assessment.allowed
    assert "second folder" in assessment.message


def test_a_full_folder_after_an_early_count_is_rechecked_near_the_limit(tmp_path: Path):
    settings = UserSettings(
        backup_directory=str(tmp_path),
        recovery_max_file_count=1,
        full_auto_recovery_response="pause",
    )
    assess_recovery_capacity_for(settings, tmp_path, planned_file_count=0, planned_bytes=0)
    (tmp_path / "saved").write_bytes(b"already here")
    assessment = assess_recovery_capacity_for(
        settings, tmp_path, planned_file_count=1, planned_bytes=1, reserve=False
    )
    assert not assessment.allowed
