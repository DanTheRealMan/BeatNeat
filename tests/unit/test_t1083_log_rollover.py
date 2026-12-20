"""Log rotation uses synthetic files exclusively and never opens a linked part."""

import logging
import os
from pathlib import Path

import pytest

from beatneat import logging as diagnostics


def _rotate(folder: Path) -> None:
    diagnostics.configure_logging(log_path=folder / "beatneat.jsonl")
    try:
        handler = logging.getLogger("beatneat").handlers[0]
        assert isinstance(handler, logging.handlers.RotatingFileHandler)
        handler.doRollover()
    finally:
        diagnostics.configure_logging()


def test_one_older_log_expires_per_successful_rotation(tmp_path: Path) -> None:
    before = [tmp_path / f"mp3-cleaner.jsonl{suffix}" for suffix in ("", ".1", ".2", ".3")]
    for part in before:
        part.write_bytes(b'{"event":"example"}\n')
    assert list(diagnostics.diagnostic_log_files(tmp_path)) == before
    for count in range(1, 5):
        _rotate(tmp_path)
        assert [item for item in before if item.exists()] == before[:-count]
        current = [tmp_path / "beatneat.jsonl"]
        current.extend(tmp_path / f"beatneat.jsonl.{i}" for i in range(1, min(count, 3) + 1))
        assert list(diagnostics.diagnostic_log_files(tmp_path)) == current + before[:-count]


def test_legacy_lookup_and_rotation_reject_foreign_and_shared_names(tmp_path: Path) -> None:
    source = tmp_path / "other"
    source.write_bytes(b"mine")
    foreign = tmp_path / "mp3-cleaner.jsonl.4"
    foreign.write_bytes(b"mine")
    shared = tmp_path / "mp3-cleaner.jsonl.3"
    os.link(source, shared)
    assert not diagnostics.diagnostic_log_files(tmp_path)
    _rotate(tmp_path)
    assert shared.samefile(source) and shared.read_bytes() == foreign.read_bytes() == b"mine"


def test_a_changed_legacy_file_survives_rollover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import filesystem_safety

    part = tmp_path / "mp3-cleaner.jsonl"
    part.write_bytes(b"previous")
    retire = filesystem_safety.remove_verified_file_by_handle

    def replace(path, verify):
        path.rename(tmp_path / "kept")
        path.write_bytes(b"new")
        return retire(path, verify)

    monkeypatch.setattr(filesystem_safety, "remove_verified_file_by_handle", replace)
    _rotate(tmp_path)
    assert part.read_bytes() == b"new"
