from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from beatneat.application.recovery_capacity import assess_recovery_capacity_for
from beatneat.automation.full_auto_recovery import CapacityPause
from beatneat.config import UserSettings
from beatneat.installer.mood_transfer import ModelProgress
from beatneat.ui.incomplete_move_backup import IncompleteBackupDialog
from beatneat.ui.storage_sizes import two_sizes
from beatneat.ui.write_cover_page import picture_bytes


def test_cover_preview_uses_readable_sizes() -> None:
    assert picture_bytes("Cover", 4_200_000) == "Cover · 4.20 MB"


def test_full_auto_explains_the_space_but_keeps_the_exact_amount(tmp_path: Path) -> None:
    settings = UserSettings(
        backup_directory=str(tmp_path),
        recovery_max_file_count=1,
        full_auto_recovery_response="pause",
    )
    assessment = assess_recovery_capacity_for(
        settings, tmp_path, planned_file_count=2, planned_bytes=12_500_001, reserve=False
    )
    pause = CapacityPause(assessment, "pause")
    assert not assessment.allowed
    assert pause.details["planned_bytes"] == assessment.planned_bytes == 12_500_001
    assert "12.5 MB" in str(pause)
    assert "12.5 MB" in assessment.message


def test_sizes_for_the_person_keep_the_numbers_for_the_program() -> None:
    copy = SimpleNamespace(path="Backup", size=2_500_000_000, count=50)
    dialog = Mock(_items=[copy])
    IncompleteBackupDialog._show_copy(dialog, 0)
    detail = dialog.details.setPlainText.call_args.args[0]
    assert "2.50 GB" in detail and "50 files" in detail
    transfer = ModelProgress(250_000_000, 1_000_000_000, 0, 0)
    assert "250 MB of 1.00 GB" in transfer.detail()
    assert transfer.done == 250_000_000


def test_two_sizes_that_round_to_the_same_label_are_given_exactly() -> None:
    assert two_sizes(4_200_000, 5_000_000) == ("4.20 MB", "5.00 MB")
    assert two_sizes(4_200_000, 4_200_417) == ("4,200,000 bytes", "4,200,417 bytes")
    assert two_sizes(4_200_000, 4_200_000) == ("4.20 MB", "4.20 MB")
