"""Recovery proofs at a verified active root retain every journal path and digest."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from beatneat import platform_paths
from beatneat.application import interrupted_stage, library_history
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.automation import recovery_transaction
from beatneat.automation.recovery_transaction import CannotSee, Swap, give_back


def _locations(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    former, active = root / "former", root / "active"
    former.write_text("Current folder in use", encoding="utf-8")
    active.mkdir()

    def translate(path: Path) -> Path:
        return active / path.relative_to(former) if path.is_relative_to(former) else path

    monkeypatch.setattr(platform_paths, "managed_path", translate)
    return former, active


def test_interrupted_receipt_keeps_literal_paths_and_checks_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    former, active = _locations(tmp_path, monkeypatch)
    operation = "c" * 32
    prior = interrupted_stage.interrupted_stage_folder(former, operation)
    folder = interrupted_stage.interrupted_stage_folder(active, operation)
    folder.mkdir(parents=True)
    contents = b"staged copy"
    copy = folder / "item.bin"
    copy.write_bytes(contents)
    receipt = interrupted_stage.InterruptedStageDisposal(
        staged=str(tmp_path / "item.stage"),
        recovery_path=str(prior / copy.name),
        receipt_path=str(prior / interrupted_stage.RECEIPT_NAME),
        size_bytes=len(contents),
        sha256_hex=hashlib.sha256(contents).hexdigest(),
        reason="partial_backup",
        set_aside_at="2026-01-02T03:04:05Z",
    )
    document = json.dumps({"disposal": receipt.document()}).encode()
    proof = folder / interrupted_stage.RECEIPT_NAME
    proof.write_bytes(document)
    for root in (former, active):
        assert interrupted_stage.recorded_disposal(root, operation) == receipt
    assert interrupted_stage.recorded_disposal(active, "a" * 32) is None
    copy.write_bytes(b"?" * len(contents))
    assert interrupted_stage.recorded_disposal(active, operation) is None
    assert proof.read_bytes() == document


def test_history_checks_physical_copy_but_preserves_recorded_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    former, active = _locations(tmp_path, monkeypatch)
    removal = library_history.Removal(
        operation_id="d" * 32,
        sequence=1,
        kind="library_delete",
        path=str(tmp_path / "song.mp3"),
        reason="duplicate",
        detail=None,
        destination="managed_recovery",
        recovery_path=str(former / "song.mp3"),
        size_bytes=4,
        kept_path=None,
        run_id=None,
        occurred_at="2026-01-02T03:04:05Z",
    )
    assert library_history.recovery_state(removal) == "missing"
    (active / "song.mp3").write_bytes(b"123")
    assert library_history.recovery_state(removal) == "changed"
    (active / "song.mp3").write_bytes(b"1234")
    assert library_history.recovery_state(removal) == "present"
    assert removal.document()["recovery_path"] == str(former / "song.mp3")


def test_restore_still_requires_matching_bytes_and_an_unoccupied_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    former, active = _locations(tmp_path, monkeypatch)
    monkeypatch.setattr(recovery_transaction, "managed_path", platform_paths.managed_path)
    original = tmp_path / "song.mp3"
    recorded = former / "saved.mp3"
    physical = active / recorded.name
    digest = hashlib.sha256(b"good").hexdigest()
    physical.write_bytes(b"nope")
    swap = Swap(original, digest, "the new file's")
    with pytest.raises(CannotSee, match="does not hold"):
        give_back(swap, recorded)
    assert not original.exists()
    physical.write_bytes(b"good")
    original.write_bytes(b"owned")
    with pytest.raises((OSError, MetadataMutationError)):  # the second on Linux and macOS
        give_back(swap, recorded)
    assert original.read_bytes() == b"owned"
    original.unlink()
    give_back(swap, recorded)
    assert original.read_bytes() == physical.read_bytes() == b"good"
    assert former.is_file()
