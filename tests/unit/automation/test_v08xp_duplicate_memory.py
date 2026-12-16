"""0.8.15: the Duplicates comparison remembers what it already checked.

A page compared again returns the remembered result while nothing it read changed (the change
generations, the journal, the settings, and the identity of every file it read); the library
read is shared; the files' hashes, fingerprints and integrity verdicts are remembered by file
identity across processes (``file_check_memory``) by a process that may write, never by a
read-only one or Safe Mode, and never used by a removal plan. Outcomes are identical either way.
Synthetic files in temporary folders only.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from sqlalchemy import text

from beatneat.application import duplicate_copies
from beatneat.application.file_checks import FileCheckMemory
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.duplicate_audit_memory import AUDIT_MEMORY, clear_audit_memory
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _mp3(path: Path, *, title: str, marker: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["The B-52's"]))
    tags.add(TALB(encoding=3, text=["Cosmic Thing"]))
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=400, kbps=128))
    audio[200 : 200 + len(marker)] = marker
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    first = _mp3(music / "A" / "Love Shack.mp3", title="Love Shack", marker=b"LOVE")
    shutil.copy2(first, music / "A" / "Love Shack-Copy(1).mp3")
    roam = _mp3(music / "B" / "Roam.mp3", title="Roam", marker=b"ROAM")
    (music / "C").mkdir()
    shutil.copy2(roam, music / "C" / "Roam.mp3")
    service.add_root(music)
    service.scan(roots=[music])
    clear_audit_memory()
    try:
        yield service, music
    finally:
        service.close()


def _audit(service: AutomationService) -> dict[str, Any]:
    return service.invoke("library.duplicates.audit", {"statuses": ["copies"], "limit": 50})


def _outcome(result: dict[str, Any]) -> list[Any]:
    return [
        {key: value for key, value in item.items() if key != "members"}
        | {
            "members": [
                {k: v for k, v in member.items() if k != "integrity_checked"}
                for member in item["members"]
            ]
        }
        for item in result["items"]
    ]


def _hash_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    reads: list[str] = []
    real = duplicate_copies.FileReader._hash_file

    def counting(self: Any, path: str, span: Any) -> Any:
        reads.append(path)
        return real(self, path, span)

    monkeypatch.setattr(duplicate_copies.FileReader, "_hash_file", counting)
    return reads


def test_a_page_compared_again_is_remembered_while_nothing_it_read_changed(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    reads = _hash_reads(monkeypatch)
    first = _audit(service)
    assert first["items"] and first["performance"]["library_remembered"] is False
    assert reads  # the identical copies were hashed
    hashed = len(reads)

    again = _audit(service)
    assert again["performance"]["remembered"] is True
    assert _outcome(again) == _outcome(first)
    assert len(reads) == hashed  # nothing read again
    # A caller's change never reaches the memory.
    again["items"].clear()
    assert _outcome(_audit(service)) == _outcome(first)

    # A file the page read changes (another tool wrote it): compared again.
    copy = music / "A" / "Love Shack-Copy(1).mp3"
    info = os.stat(copy)
    os.utime(copy, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
    changed = _audit(service)
    assert "remembered" not in changed["performance"]
    assert changed["performance"]["library_remembered"] is True  # the inventory did not move


def test_an_inventory_or_settings_change_compares_again(
    library: tuple[AutomationService, Path],
) -> None:
    service, _music = library
    first = _audit(service)
    assert "remembered" not in first["performance"]
    assert _audit(service)["performance"]["remembered"] is True
    service.update_settings({"duplicate_copies_duration_tolerance_seconds": 2.5})
    assert "remembered" not in _audit(service)["performance"]
    with service.session_factory.begin() as session:
        session.execute(text("UPDATE inventory_records SET genre = 'Rock' WHERE id = 1"))
    result = _audit(service)
    assert "remembered" not in result["performance"]
    assert result["performance"]["library_remembered"] is False
    assert AUDIT_MEMORY.loads >= 2


def test_checks_are_remembered_by_file_identity_across_a_restart(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    reads = _hash_reads(monkeypatch)
    first = _audit(service)
    assert first["file_checks"]["may_store"] is True
    assert first["file_checks"]["stored"] >= 2
    with service.session_factory() as session:
        kinds = {
            str(row[0]) for row in session.execute(text("SELECT check_kind FROM file_check_memory"))
        }
    assert "file_sha256" in kinds
    hashed = len(reads)

    clear_audit_memory()  # as after a restart: only the database remembers
    second = _audit(service)
    assert "remembered" not in second["performance"]
    assert second["file_checks"]["recalled"] >= 2
    assert len(reads) == hashed  # no file hashed again
    assert _outcome(second) == _outcome(first)

    # A changed file is measured again and its row replaced.
    copy = music / "A" / "Love Shack-Copy(1).mp3"
    info = os.stat(copy)
    os.utime(copy, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
    clear_audit_memory()
    _audit(service)
    assert len(reads) > hashed


@pytest.mark.parametrize("reason", ["read_only_window", "safe_mode"])
def test_a_read_only_or_safe_mode_comparison_stores_nothing(
    library: tuple[AutomationService, Path], reason: str
) -> None:
    service, _music = library
    # The desktop's gate: its writer lease, outside Safe Mode (both refuse here).
    service.derived_writes_gate = lambda: False
    result = _audit(service)
    assert result["items"]
    assert result["file_checks"] == {"recalled": 0, "stored": 0, "may_store": False}
    with service.session_factory() as session:
        assert session.execute(text("SELECT count(*) FROM file_check_memory")).scalar() == 0
    assert result["read_only"] is True


def test_a_removal_plan_never_uses_the_remembered_checks(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    _audit(service)  # stores the checks
    asked: list[str] = []
    real = FileCheckMemory.recall

    def recall(self: FileCheckMemory, path: str, kind: Any) -> Any:
        asked.append(path)
        return real(self, path, kind)

    monkeypatch.setattr(FileCheckMemory, "recall", recall)
    preview = service.invoke(
        "library.duplicates.remove.preview",
        {
            "paths": [
                str(music / "A" / "Love Shack.mp3"),
                str(music / "A" / "Love Shack-Copy(1).mp3"),
            ]
        },
    )
    assert preview
    assert asked == []
