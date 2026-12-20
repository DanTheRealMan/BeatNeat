"""Post-commit backup strategy safety behavior."""

from pathlib import Path

import pytest

from beatneat.application.backup_policy import BackupPolicyError, release_committed_backup


def test_database_history_policy_releases_only_exact_backup_and_empty_operation_folder(
    tmp_path: Path,
) -> None:
    root = tmp_path / "backups"
    operation = root / "operation"
    operation.mkdir(parents=True)
    backup = operation / "source.mp3"
    backup.write_bytes(b"verified backup")

    assert not release_committed_backup(backup, root, still=lambda: False)
    assert backup.read_bytes() == b"verified backup"
    assert release_committed_backup(backup, root, still=lambda: True)

    assert not backup.exists()
    assert not operation.exists()
    assert root.is_dir()


def test_database_history_policy_refuses_path_outside_recovery_root(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"must remain")

    with pytest.raises(BackupPolicyError, match="escaped"):
        release_committed_backup(outside, root, still=lambda: True)

    assert outside.read_bytes() == b"must remain"
