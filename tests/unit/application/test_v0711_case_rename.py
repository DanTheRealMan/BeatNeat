"""v0.7.11: an in-place write whose standardized name differs only in letter case is renamed."""

import os
from pathlib import Path

from beatneat.application.metadata_mutation import _apply_case_only_rename, capture_file_identity


def test_case_only_rename_changes_the_directory_entry(tmp_path: Path) -> None:
    current = tmp_path / "50 Cent - In Da Club.mp3"
    current.write_bytes(b"audio")
    target = tmp_path / "50 Cent - In da Club.mp3"

    assert _apply_case_only_rename(target, capture_file_identity(current))

    assert os.listdir(tmp_path) == ["50 Cent - In da Club.mp3"]
    assert target.read_bytes() == b"audio"


def test_matching_case_and_missing_files_are_left_alone(tmp_path: Path) -> None:
    current = tmp_path / "Yes - Roundabout.mp3"
    current.write_bytes(b"audio")

    assert not _apply_case_only_rename(current, capture_file_identity(current))
    assert not _apply_case_only_rename(tmp_path / "Missing.mp3", capture_file_identity(current))
    assert os.listdir(tmp_path) == ["Yes - Roundabout.mp3"]
