"""Confirmed conversion and removal plans must never consume later edits."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0911_changed_plans import _edit

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


def test_recycle_never_hands_an_edited_file_to_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = seed_synthetic_uat(tmp_path / "beatneat-uat-removals")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "external_edit_response": "ask",
                "local_removal_destination": "windows_recycle_bin",
            }
        )
        sent: list[str] = []
        monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", sent.append)
        path = seed.source_path
        plan = service.preview_library_delete([path])
        assert plan["removal_destinations"][str(path)] == "windows_recycle_bin"
        edited = _edit(path)
        result = service.execute_library_delete([path], confirmation_id=plan["confirmation_id"])
        assert not sent and path.read_bytes() == edited
        assert result["failed"][0]["external_edit"]["response"] == "ask"


def test_remove_checks_the_confirmed_bytes_even_when_size_and_date_match(tmp_path: Path) -> None:
    from tests.unit.automation.test_v08xp2_genre_repair import _copy

    seed = seed_synthetic_uat(tmp_path / "beatneat-uat-removals")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "external_edit_response": "rescan",
                "local_removal_destination": "managed_recovery",
                "backup_directory": str(seed.backup_directory),
            }
        )
        first = _copy(service, seed, "Sand", "Rock")
        second = _copy(service, seed, "Waves", "Jazz")
        paths = [first, second]
        plan = service.preview_library_delete(paths)
        edited, original = _edit(first), second.read_bytes()
        result = service.execute_library_delete(paths, confirmation_id=plan["confirmation_id"])
        assert result["completed_count"] == result["failed_count"] == 1
        assert result["failed"][0]["external_edit"]["differences"]["contents"] == "changed"
        assert first.read_bytes() == edited and not second.exists()
        runs = [result["run_id"]]
        restore = service.preview_recovery_restore(run_ids=runs)
        service.execute_recovery_restore(run_ids=runs, confirmation_id=restore["confirmation_id"])
        assert first.read_bytes() == edited and second.read_bytes() == original
