"""0.8.59: the re-audit of past duplicate removals finds a removed copy that is no longer in the
recovery folder in the backup copies of the library (the mirror folders), and remembers the
fingerprints it measures so the next pass goes on.

A synthetic library (real MPEG frames, temporary folders) with a recovery folder and two mirror
folders reproduces a past removal: the Brothers Four "Greenfields" 192 kbps copy (a truncated
final frame) was removed for a clean 128 kbps copy, and the recovery folder was cleared since.

* a backup copy with the removal's recorded size and SHA-256 stands in for the recovery copy: the
  swap says "Restores from the backup copy in <mirror folder>", the execute copies it into the
  Library (verified, the backup copy never changed) and the Undo moves it to the recovery folder,
  after which the removal is re-audited again from its recovery copy;
* a backup copy of another size or another SHA-256 "exists but isn't proven to be the removed
  file" and is never used;
* no backup copy (or the setting off): the removal stays as it is (recovery_missing);
* the prints fpcalc measured, and the files it could not read, are remembered by file identity.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _network
from tests.unit.automation.test_v0836dq_reaudit import (
    OLD_SETTINGS,
    _Fpcalc,
    _greenfields,
    _remove,
    _today,
)

from beatneat.application import duplicate_copies as dc
from beatneat.application.audio_quality import clear_memo
from beatneat.application.backup_copies import (
    BackupCopyFinder,
    backup_mirror_roots,
    restore_note,
)
from beatneat.automation import duplicate_reaudit as reaudit
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.domain.chromaprint import compress_fingerprint
from beatneat.domain.genre_restore import parse_mirror_root
from beatneat.ui import duplicate_swaps_flow as flow


@pytest.fixture
def mirrored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Path, Path, Path]]:
    clear_memo()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    drive = tmp_path / "BackupDrive" / "Music"
    share = tmp_path / "OtherShare" / "Music"
    drive.mkdir(parents=True)
    share.mkdir(parents=True)
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "recovery"),
            "duplicate_copies_location_priority": [
                str(music / "Main Library"),
                "*",
                str(music / "Device Copies"),
            ],
            "duplicate_copies_analysis_on_preview": "off",
            "backup_compare_mirror_roots": [f"{music}={drive}", f"{music}={share}"],
            **OLD_SETTINGS,
        }
    )
    service.add_root(music)
    _network(monkeypatch)
    monkeypatch.setattr("beatneat.automation.service.ChromaprintAdapter", _Fpcalc)
    monkeypatch.setattr("beatneat.automation.duplicate_reaudit.ChromaprintAdapter", _Fpcalc)
    monkeypatch.setattr(dc.FileReader, "measured_fingerprint", lambda _self, _path: None)
    try:
        yield service, music, drive, share
    finally:
        service.close()
        clear_memo()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cleared_removal(service: AutomationService, music: Path) -> tuple[Path, Path, Path, bytes]:
    """The 192 kbps copy removed for the 128 kbps one, its recovery copy cleared since."""

    better, worse = _greenfields(service, music)
    removal = _remove(service, [better, worse])
    (removed,) = removal["groups"][0]["removed"]
    recovery = Path(removed["recovery_path"])
    original = recovery.read_bytes()
    shutil.rmtree(recovery.parent)
    _today(service)
    return better, worse, recovery, original


def _place(root: Path, music: Path, original: Path, data: bytes) -> Path:
    target = root / original.relative_to(music)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def test_a_matching_backup_copy_is_restored_verified_and_undone_to_recovery(
    mirrored: tuple[AutomationService, Path, Path, Path],
) -> None:
    service, music, drive, share = mirrored
    better, worse, _recovery, original = _cleared_removal(service, music)
    # The backup drive holds another edit of the same size; the other share the removed file.
    other = bytearray(original)
    other[-1] ^= 0xFF
    edited = _place(drive, music, better, bytes(other))
    copy = _place(share, music, better, original)
    os.utime(copy, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
    copy_before = (copy.read_bytes(), copy.stat().st_mtime_ns)

    preview = service.invoke("library.duplicates.reaudit.preview", {"require_analysis": False})

    assert preview["by_verdict"] == {"swap": 1}, preview
    assert preview["files_from_backup_copies"] == 1
    (item,) = preview["items"]
    note = restore_note(str(share))
    assert item["restore_notes"] == [note]
    assert note in item["reason"]
    (restore,) = item["restore"]
    assert restore["source"] == "backup_copy"
    assert restore["backup_copy"]["path"] == str(copy)
    assert restore["backup_copy"]["proof"] == "size_and_sha256"
    (kept,) = item["keep"]
    assert kept["path"] == str(better) and kept["note"] == note
    looked = item["album"]["backup_copies"]
    (checked,) = looked.values()
    assert [entry["outcome"] for entry in checked["checked"]] == ["sha256_differs", "proven"]
    assert preview["backup_copies"]["used"] is True
    assert preview["backup_copies"]["mirror_roots"] == [str(drive), str(share)]

    # The reviewed list says it too, and only an approved proposal is carried out.
    service.propose_duplicates_reaudit(require_analysis=False)
    (proposal,) = service.duplicates_reaudit_proposals()["proposals"]
    assert proposal["restore_notes"] == [note]
    service.decide_duplicates_reaudit(keys=[proposal["key"]], decision="approve")
    approved = service.preview_duplicates_reaudit(approved=True, require_analysis=False)
    done = service.execute_duplicates_reaudit(
        confirmation_id=str(approved["confirmation_id"]),
        group_keys=approved["group_keys"],
        require_analysis=False,
        synchronize_plex=False,
    )

    assert done["files_restored"] == 1 and done["files_from_backup_copies"] == 1, done
    assert done["files_removed"] == 1 and not worse.exists()
    (outcome,) = done["items"]
    (restored,) = outcome["restored"]
    assert restored["source"] == "backup_copy" and restored["backup_path"] == str(copy)
    # The removed file again, byte for byte (the repair trims its truncated frame afterwards,
    # so the restore's own journal proves the copy), and the backup copies are untouched.
    events = service.history(limit=50)["duplicate_recovery"]
    completed = [
        event
        for event in events
        if event["transaction_kind"] == "duplicate_restore" and event["event_type"] == "COMPLETED"
    ]
    assert any(
        (event["payload"].get("details") or {}).get("sha256")
        == hashlib.sha256(original).hexdigest()
        for event in completed
    )
    assert better.exists()
    assert (copy.read_bytes(), copy.stat().st_mtime_ns) == copy_before
    assert edited.read_bytes() == bytes(other)
    assert done["undo"]["available"] is True

    # Undo: the copy the swap removed comes back and the restored copy goes to recovery.
    undone = service.invoke("library.duplicates.restore", {"run_id": done["run_id"]})
    assert worse.exists()
    moved = undone["backup_restores_undone"]
    assert moved["count"] == 1, undone
    assert moved["moved_to_recovery"][0]["destination"] == "managed_recovery"
    assert not better.exists()
    assert Path(moved["moved_to_recovery"][0]["recovery_path"]).exists()
    assert (copy.read_bytes(), copy.stat().st_mtime_ns) == copy_before
    # The removal is found again, now from the recovery folder.
    again = service.invoke("library.duplicates.reaudit.preview", {"require_analysis": False})
    assert again["by_verdict"] == {"swap": 1}, again
    (item_again,) = again["items"]
    assert item_again["restore"][0].get("source") is None
    assert item_again["restore_notes"] == []


def test_a_backup_copy_of_another_size_or_hash_is_reported_and_never_used(
    mirrored: tuple[AutomationService, Path, Path, Path],
) -> None:
    service, music, drive, share = mirrored
    better, worse, _recovery, original = _cleared_removal(service, music)
    _place(drive, music, better, original + b"\x00")
    changed = bytearray(original)
    changed[200] ^= 0x01
    _place(share, music, better, bytes(changed))
    # Only exact copies: a backup original is not judged either.
    service.update_settings({"duplicate_reaudit_use_backup_copies": "exact_only"})

    preview = service.invoke("library.duplicates.reaudit.preview", {"require_analysis": False})

    assert preview["by_verdict"] == {"backup_copy_unproven": 1}, preview
    assert preview["not_listed"] == {"backup_copy_unproven": 1}
    assert preview["confirmation_id"] is None and preview["items"] == []
    message = preview["verdict_messages"]["backup_copy_unproven"]
    assert message.startswith("A backup copy exists but isn't proven to be the removed file")
    assert preview["backup_copies"]["unproven"] == 1
    assert worse.exists() and not better.exists()


def test_without_a_backup_copy_or_with_the_setting_off_the_removal_stays(
    mirrored: tuple[AutomationService, Path, Path, Path],
) -> None:
    service, music, _drive, share = mirrored
    better, _worse, _recovery, original = _cleared_removal(service, music)

    missing = service.invoke("library.duplicates.reaudit.preview", {"require_analysis": False})
    assert missing["by_verdict"] == {"recovery_missing": 1}, missing
    assert missing["backup_copies"]["absent"] == 1

    _place(share, music, better, original)
    service.update_settings({"duplicate_reaudit_use_backup_copies": "off"})
    off = service.invoke("library.duplicates.reaudit.preview", {"require_analysis": False})
    assert off["by_verdict"] == {"recovery_missing": 1}, off
    assert off["backup_copies"] == {
        "used": False,
        "mode": "off",
        "reason": "off in Settings",
        "mirror_roots": [],
    }
    assert not better.exists()


def test_the_past_removals_analysis_reads_the_proven_backup_copy(
    mirrored: tuple[AutomationService, Path, Path, Path],
) -> None:
    service, music, drive, share = mirrored
    better, worse, _recovery, original = _cleared_removal(service, music)
    copy = _place(share, music, better, original)
    _place(drive, music, better, original[:-3])

    counted = service.invoke(
        "library.audio_quality.missing", {"scope": "past_removals", "count_only": True}
    )

    assert str(copy) in counted["sample"], counted
    assert not any(str(drive) in path for path in counted["sample"])
    assert str(worse) in counted["sample"]


def test_measured_prints_and_failures_are_remembered_for_the_next_pass(
    mirrored: tuple[AutomationService, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, _drive, _share = mirrored
    better, worse = _greenfields(service, music)
    removal = _remove(service, [better, worse])
    recovery = Path(removal["groups"][0]["removed"][0]["recovery_path"])
    _today(service)
    song = compress_fingerprint([0x5A5A5A5A ^ index for index in range(900)])
    measured: list[str] = []

    def measure(_self: Any, path: str) -> str | None:
        measured.append(path)
        return song if Path(path) == recovery else None

    monkeypatch.setattr(dc.FileReader, "measured_fingerprint", measure)

    first = service.preview_duplicates_reaudit(require_analysis=False)
    assert sorted(measured) == sorted([str(recovery), str(worse)])
    assert first["proof_prints"]["measured"] == 2
    assert first["proof_prints"]["measure_failed"] == 1
    assert first["proof_prints"]["remembered"] is True

    measured.clear()
    second = service.preview_duplicates_reaudit(require_analysis=False)
    # Nothing is measured again: the print and the failure are reused while the files are
    # unchanged.
    assert measured == []
    assert second["proof_prints"].get("measured", 0) == 0
    assert second["proof_prints"]["measured_before"] == 1
    assert second["proof_prints"]["failed_before"] == 1
    # A pass from a process that may not write the database remembers nothing new.
    service.derived_writes_gate = lambda: False
    assert (
        service.preview_duplicates_reaudit(require_analysis=False)["proof_prints"]["remembered"]
        is False
    )


def test_the_finder_needs_size_and_print_when_no_hash_was_recorded(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    mirror = tmp_path / "Mirror"
    (mirror / "A").mkdir(parents=True)
    (mirror / "A" / "song.mp3").write_bytes(b"x" * 64)
    roots = [parse_mirror_root(f"{music}={mirror}")]
    agree: list[bool] = [True]
    finder = BackupCopyFinder(
        roots,
        hasher=lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest(),
        measure_print=lambda _path: (1, 2, 3),
        prints_agree=lambda _first, _second: agree[0],
    )
    original = str(music / "A" / "song.mp3")

    found = finder.find(original, size_bytes=64, sha256=None, removed_print=lambda: (1, 2, 3))
    assert found.copy is not None and found.copy.proof == "size_and_fingerprint"
    agree[0] = False
    refused = finder.find(original, size_bytes=64, sha256=None, removed_print=lambda: (1, 2, 3))
    assert refused.copy is None and refused.unproven
    assert refused.checked[0]["outcome"] == "fingerprint_differs"
    no_print = finder.find(original, size_bytes=64, sha256=None, removed_print=lambda: None)
    assert no_print.copy is None and no_print.checked[0]["outcome"] == "no_fingerprint"
    assert finder.find(original, size_bytes=65, sha256=None).checked[0]["outcome"] == (
        "size_differs"
    )


def test_the_mirror_folders_follow_compare_with_backup_copies_then_the_genre_repair() -> None:
    own = UserSettings(
        backup_compare_mirror_roots=["M:\\Music=D:\\Backup\\Music"],
        genre_restore_mirror_roots=["M:\\Music=N:\\Share\\Music"],
    )
    roots, origin = backup_mirror_roots(own)
    assert origin == "backup_compare_mirror_roots"
    assert [root.mirror_root for root in roots] == ["D:\\Backup\\Music"]
    shared = UserSettings(genre_restore_mirror_roots=["M:\\Music=N:\\Share\\Music"])
    assert backup_mirror_roots(shared)[1] == "genre_restore_mirror_roots"
    assert backup_mirror_roots(UserSettings()) == ([], None)
    assert UserSettings().duplicate_reaudit_use_backup_copies == "exact_and_originals"
    assert {"recovery_missing", "recovery_changed", "recycle_bin"} == reaudit.BACKUP_STATES


def test_past_removals_to_review_says_a_swap_restores_from_a_backup_copy() -> None:
    note = restore_note(r"D:\Backup\Music")
    copy = {
        "path": r"M:\Music\Assorted\Greenfields.mp3",
        "quality": "MP3 192 kbps",
        "restored": True,
        "mirror_root": r"D:\Backup\Music",
        "backup_path": r"D:\Backup\Music\Assorted\Greenfields.mp3",
        "note": note,
    }
    proposal = {
        "verdict": "swap",
        "state": "proposed",
        "keep": [copy],
        "recycle": [{"path": r"M:\Music\Main\Greenfields.mp3", "quality": "MP3 128 kbps"}],
        "reason": f"The removed copy has the higher bit rate. {note}",
        "restore_notes": [note],
    }
    words = flow.row_words(proposal)
    assert "restored from a backup copy" in words[2]
    assert note in words[4]
    tooltip = flow.row_tooltip(proposal)
    assert note in tooltip and r"Backup copy: D:\Backup\Music\Assorted" in tooltip
    spec = flow.confirmation(
        {
            "items": [proposal],
            "files_restored": 1,
            "files_from_backup_copies": 1,
            "files_removed": 1,
        }
    )
    assert spec.rows[0].field == "Copied from a backup copy"
    assert spec.rows[0].before == r"In the backup copies at D:\Backup\Music"
    assert "copied from backup copies" in spec.summary
    assert "Undo moves the copies it copied from backup copies" in spec.reversibility


def test_an_approved_backup_swap_whose_backup_copy_changed_is_not_carried_out(
    mirrored: tuple[AutomationService, Path, Path, Path],
) -> None:
    service, music, _drive, share = mirrored
    better, worse, _recovery, original = _cleared_removal(service, music)
    copy = _place(share, music, better, original)
    service.propose_duplicates_reaudit(require_analysis=False)
    (proposal,) = service.duplicates_reaudit_proposals()["proposals"]
    service.decide_duplicates_reaudit(keys=[proposal["key"]], decision="approve")
    approved = service.preview_duplicates_reaudit(approved=True, require_analysis=False)
    # The backup copy is touched after the approval: the approved plan no longer matches.
    stamp = copy.stat().st_mtime_ns + 5_000_000_000
    os.utime(copy, ns=(stamp, stamp))

    with pytest.raises(ValueError, match="approved proposal for the current plan"):
        service.execute_duplicates_reaudit(
            confirmation_id=str(approved["confirmation_id"]),
            group_keys=approved["group_keys"],
            require_analysis=False,
            synchronize_plex=False,
        )
    assert not better.exists() and worse.exists()
    assert copy.read_bytes() == original


def test_the_past_removals_analysis_follows_a_kept_copy_renamed_since(
    mirrored: tuple[AutomationService, Path, Path, Path],
) -> None:
    from sqlalchemy import select

    from beatneat.db.inventory_path_history import record_path_left
    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.repositories import normalize_path

    service, music, _drive, _share = mirrored
    better, worse = _greenfields(service, music)
    _remove(service, [better, worse])
    # The copy kept then is renamed afterwards (its record follows it).
    renamed = worse.with_name("13 - Greenfields.mp3")
    os.replace(worse, renamed)
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(worse)
            )
        )
        assert record is not None
        record_path_left(
            session, inventory_record_id=record.id, path=str(worse), reason="filename_rename"
        )
        record.path = str(renamed)
        record.normalized_path = normalize_path(renamed)
        record.filename = renamed.name

    counted = service.invoke(
        "library.audio_quality.missing", {"scope": "past_removals", "count_only": True}
    )

    assert str(renamed) in counted["sample"], counted
    assert counted["kept_copies_in_scope"] == 1
