"""0.8.59: the re-audit judges past removals by your backup's originals.
Restore only the copies approved for recovery.

When the recovery folder no longer has a removed copy and the mirror folders hold a file at its
place that isn't proven identical (the original before BeatNeat retagged it), that file stands
in for the removed copy's audio. A synthetic library (real MPEG frames, temporary folders) shows:

* a clearly better original is a swap labelled "From your backup ..., with its older tags; tags
  researched after restore": once approved it is copied in (not byte-identical, no tag written
  or carried, its identification reset), and Undo moves it to the recovery folder;
* an original of another recording is restored and both copies stay;
* equal audio makes no proposal, and a tie-break win is skipped even with that setting off;
* an original of another length, or whose fingerprint isn't the removed copy's, doesn't look
  like the removed file; one whose print isn't measured yet waits;
* an approval is bound to the original's size, time and SHA-256;
* the three choices of the setting, and what the re-audit measured is remembered.
"""

from __future__ import annotations

import hashlib
import os
import random
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TCON, TIT2, TPE1
from sqlalchemy import select, text
from tests.unit.automation.test_v0761_duplicate_copies import (
    RECORDING,
    _integrity,
    _mp3,
    _record_id,
    _recording,
    _scan,
)
from tests.unit.automation.test_v0836dq_reaudit import (
    _identification_run,
    _remove,
    _store_print,
    _today,
)
from tests.unit.automation.test_v0859_reaudit_backup_copies import (
    _cleared_removal,
    mirrored,  # noqa: F401 - the shared fixture
)

from beatneat.application import duplicate_copies as dc
from beatneat.application.backup_copies import original_note
from beatneat.audio import media
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.db.models import FingerprintModel, IdentificationRunModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.chromaprint import compress_fingerprint
from beatneat.ui import duplicate_swaps_flow as flow

type Mirrored = tuple[AutomationService, Path, Path, Path]
# The backup was made long before the removal.
BACKED_UP_NS = 1_500_000_000_000_000_000


def _original(
    root: Path,
    music: Path,
    removed: Path,
    *,
    kbps: int = 192,
    frames: int = 400,
    marker: bytes = b"G192",
    title: str = "Greenfields",
    artist: str = "The Brothers Four",
    album: str = "Billboard Top 100 of 1960",
) -> Path:
    """The backup's original of ``removed``: its audio with the tags it had before a retag (a
    genre the retag dropped), at the same relative path under ``root``."""

    target = root / removed.relative_to(music)
    target.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.add(TCON(encoding=3, text=["Folk Pop (from the old rip)"]))
    tags.save(target, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=frames, kbps=kbps))
    audio[200 : 200 + len(marker)] = marker
    with target.open("ab") as stream:
        stream.write(bytes(audio))
    os.utime(target, ns=(BACKED_UP_NS, BACKED_UP_NS))
    return target


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _approve_all(service: AutomationService) -> dict[str, Any]:
    service.propose_duplicates_reaudit(require_analysis=False)
    keys = [proposal["key"] for proposal in service.duplicates_reaudit_proposals()["proposals"]]
    service.decide_duplicates_reaudit(keys=keys, decision="approve")
    return service.preview_duplicates_reaudit(approved=True, require_analysis=False)


def _execute(service: AutomationService, approved: dict[str, Any]) -> dict[str, Any]:
    return service.execute_duplicates_reaudit(
        confirmation_id=str(approved["confirmation_id"]),
        group_keys=approved["group_keys"],
        require_analysis=False,
        synchronize_plex=False,
    )


def _record(service: AutomationService, path: Path) -> InventoryRecordModel:
    with service.session_factory() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        assert model is not None
        session.expunge(model)
        return model


def _identified_print(service: AutomationService, path: Path, items: list[int]) -> None:
    """The print an identification run of ``path``'s record used (a removed copy's record
    forgets its own fingerprint; its identification keeps the print)."""

    record = _record_id(service, path)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, record)
        assert model is not None
        fingerprint = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=120_000,
            fingerprint_payload=compress_fingerprint(items),
            fingerprint_digest=uuid.uuid4().hex,
            generated_at=datetime.now(UTC),
        )
        session.add(fingerprint)
        session.flush()
        session.add(
            IdentificationRunModel(
                id=str(uuid.uuid4()),
                inventory_record_id=record,
                fingerprint_id=fingerprint.id,
                source_size_bytes=model.size_bytes,
                source_modified_time_ns=model.modified_time_ns,
                resolver_version="test",
                scoring_policy_version="test",
                status="completed",
                created_at=datetime.now(UTC),
            )
        )


def _measuring(monkeypatch: pytest.MonkeyPatch, prints: dict[Path, list[int]]) -> list[str]:
    """fpcalc measuring the named files' prints (others: none); returns the files measured."""

    measured: list[str] = []

    def measure(_self: Any, path: str) -> str | None:
        measured.append(path)
        found = prints.get(Path(path))
        return None if found is None else compress_fingerprint(found)

    monkeypatch.setattr(dc.FileReader, "measured_fingerprint", measure)
    return measured


def _preview(service: AutomationService, **arguments: Any) -> dict[str, Any]:
    return service.invoke(
        "library.duplicates.reaudit.preview", {"require_analysis": False, **arguments}
    )


def _checks(preview: dict[str, Any]) -> dict[str, Any]:
    """The one removal's backup lookup in the preview's only item (listed or not)."""

    (item,) = preview["items"]
    (found,) = item["album"]["backup_copies"].values()
    return dict(found)


def test_a_clearly_better_original_is_swapped_in_with_its_older_tags_and_undone(
    mirrored: Mirrored,  # noqa: F811
) -> None:
    service, music, drive, _share = mirrored
    better, worse, _recovery, removed_bytes = _cleared_removal(service, music)
    # The backup drive holds the 192 kbps copy as it was before it was retagged.
    standin = _original(drive, music, better)
    standin_bytes, standin_sha = standin.read_bytes(), _sha(standin)
    assert standin_bytes != removed_bytes

    # Measured like a recovery copy: without its decoded profile the item waits for analysis.
    waiting = service.invoke("library.duplicates.reaudit.preview", {"require_analysis": True})
    assert waiting["by_verdict"] == {"needs_analysis": 1}, waiting
    assert str(standin) in waiting["items"][0]["album"]["without_profile"]
    counted = service.invoke(
        "library.audio_quality.missing", {"scope": "past_removals", "count_only": True}
    )
    assert str(standin) in counted["sample"], counted

    preview = _preview(service)

    assert preview["by_verdict"] == {"swap": 1}, preview
    assert preview["files_from_backup_originals"] == 1
    assert preview["backup_copies"]["mode"] == "exact_and_originals"
    (item,) = preview["items"]
    note = original_note(str(drive))
    assert note.startswith(f"From your backup in {drive}, with its older tags; tags researched")
    assert item["restore_notes"] == [note]
    assert note in item["reason"]
    (restore,) = item["restore"]
    copy = restore["backup_copy"]
    assert copy["path"] == str(standin) and copy["proof"] == "original"
    assert copy["byte_identical"] is False and copy["older_tags"] is True
    assert copy["sha256"] == standin_sha
    assert _checks(preview)["original"]["outcome"] == "judged"
    (kept,) = item["keep"]
    assert kept["path"] == str(better) and kept["original"] is True
    assert "from your backup, with its older tags" in flow.copy_words(kept)
    assert [entry["path"] for entry in item["recycle"]] == [str(worse)]

    approved = _approve_all(service)
    spec = flow.confirmation(approved)
    assert spec.rows[0].field == "Copied from your backup's original, with its older tags"
    assert "not byte-identical to the removed copy" in spec.summary
    done = _execute(service, approved)

    assert done["files_restored"] == 1 and done["files_from_backup_originals"] == 1, done
    assert done["files_removed"] == 1 and not worse.exists()
    (outcome,) = done["items"]
    (restored,) = outcome["restored"]
    assert restored["original"] is True and restored["byte_identical"] is False
    # The backup's original byte for byte, with its older tags: no tag was written or carried.
    assert better.read_bytes() == standin_bytes != removed_bytes
    assert str(ID3(better)["TCON"]) == "Folk Pop (from the old rip)"
    assert done["duplicates_removal"]["metadata_carry"].startswith("off")
    assert not any(
        group.get("carry_operation_id") for group in done["duplicates_removal"]["groups"]
    )
    # Read again and queued for identification and research like any changed file.
    record = _record(service, better)
    assert record.status != "unavailable"
    assert record.size_bytes == len(standin_bytes)
    assert record.identification_state == "not_started"
    assert record.genre == "Folk Pop (from the old rip)"
    assert done["needs_research"]["backup_originals"] == [str(better)]
    assert str(better) in done["needs_research"]["paths"]
    events = service.history(limit=50)["duplicate_recovery"]
    (completed,) = [
        event
        for event in events
        if event["transaction_kind"] == "duplicate_restore" and event["event_type"] == "COMPLETED"
    ]
    details = completed["payload"]["details"]
    assert details["original"] is True and details["byte_identical"] is False
    assert details["sha256"] == standin_sha
    assert (standin.read_bytes(), standin.stat().st_mtime_ns) == (standin_bytes, BACKED_UP_NS)

    # Undo: the copy the swap removed comes back and the restored original goes to recovery.
    undone = service.invoke("library.duplicates.restore", {"run_id": done["run_id"]})
    assert worse.exists() and not better.exists()
    moved = undone["backup_restores_undone"]
    assert moved["count"] == 1 and moved["moved_to_recovery"][0]["original"] is True, undone
    assert Path(moved["moved_to_recovery"][0]["recovery_path"]).read_bytes() == standin_bytes
    assert standin.read_bytes() == standin_bytes


def test_an_original_of_another_recording_is_restored_and_both_copies_stay(
    mirrored: Mirrored,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music, drive, _share = mirrored
    kept = _mp3(music / "Main Library" / "Mark Dinning" / "Teen Angel.mp3", title="Teen Angel")
    other = _mp3(
        music / "Assorted" / "Billboard 1960" / "Teen Angel.mp3",
        title="Teen Angel",
        kbps=192,
        marker=b"TTTT",
    )
    _scan(service, music)
    for path in (kept, other):
        _recording(service, path, RECORDING)
    noise = random.Random(7)
    song = [noise.getrandbits(32) for _ in range(948)]
    another = [noise.getrandbits(32) for _ in range(948)]
    _identification_run(service, kept, _store_print(service, kept, song))
    _identification_run(service, other, _store_print(service, other, another))
    # The recording id alone proved them copies; the bit rate kept the 192 kbps copy.
    (group,) = _remove(service, [kept, other])["groups"]
    removed = Path(group["removed"][0]["path"])
    assert removed == kept
    recovery = Path(group["removed"][0]["recovery_path"])
    recovery.unlink()
    _today(service)
    standin = _original(
        drive,
        music,
        removed,
        kbps=128,
        marker=b"AAAA",
        title="Teen Angel",
        artist="Mark Dinning",
        album="Cosmic Thing",
    )
    standin_bytes = standin.read_bytes()
    # The original's own print is the removed copy's recording, not the copy kept for it.
    _measuring(monkeypatch, {standin: song})

    preview = _preview(service)

    assert preview["by_verdict"] == {"different_recording": 1}, preview
    (item,) = preview["items"]
    assert _checks(preview)["original"]["fingerprint"]["verdict"] == "same"
    (check,) = item["proof_checks"].values()
    assert check["verdict"] == "different" and check["backup_original"] is True
    assert item["remove"] == [] and item["restore_notes"] == [original_note(str(drive))]
    assert flow.row_words({**item, "state": "proposed"})[1] == (
        "Restore another recording, keep both"
    )

    done = _execute(service, _approve_all(service))

    assert done["files_restored"] == 1 and done["files_removed"] == 0, done
    assert removed.read_bytes() == standin_bytes and other.exists()
    assert _record(service, removed).identification_state == "not_started"
    assert standin.read_bytes() == standin_bytes


def test_equal_audio_makes_no_proposal_and_a_tie_break_win_is_skipped(
    mirrored: Mirrored,  # noqa: F811
) -> None:
    service, music, drive, _share = mirrored
    main = _mp3(
        music / "Main Library" / "Bobby Vee" / "Devil or Angel.mp3",
        title="Devil or Angel",
        artist="Bobby Vee",
        marker=b"DV01",
    )
    loose = _mp3(
        music / "Assorted" / "One" / "Devil or Angel.mp3",
        title="Devil or Angel",
        artist="Bobby Vee",
        marker=b"DV02",
    )
    _scan(service, music)
    service.fingerprint([main, loose])
    _integrity(service, main, "pass", "none")
    _integrity(service, loose, "pass", "none")
    (group,) = _remove(service, [main, loose])["groups"]
    assert Path(group["removed"][0]["path"]) == loose
    Path(group["removed"][0]["recovery_path"]).unlink()
    _today(service)
    _original(
        drive, music, loose, kbps=128, marker=b"DV02", title="Devil or Angel", artist="Bobby Vee"
    )

    equal = _preview(service)
    assert equal["by_verdict"] == {"kept": 1}, equal
    assert equal["confirmation_id"] is None and equal["items"] == []

    # Even when the place of the original would now win, and tie-break swaps are allowed, the
    # same audio of the same recording never brings it back.
    service.update_settings(
        {
            "duplicate_copies_location_priority": [str(music / "Assorted"), "*"],
            "duplicate_reaudit_skip_tie_break_swaps": False,
        }
    )
    tie = _preview(service)
    assert tie["by_verdict"] == {"tie_break_only": 1}, tie
    assert tie["confirmation_id"] is None


def test_an_original_of_another_length_does_not_look_like_the_removed_file(
    mirrored: Mirrored,  # noqa: F811
) -> None:
    service, music, drive, _share = mirrored
    better, worse, _recovery, _removed = _cleared_removal(service, music)
    _original(drive, music, better, frames=120)

    preview = _preview(service)

    assert preview["by_verdict"] == {"backup_original_mismatch": 1}, preview
    assert preview["not_listed"] == {"backup_original_mismatch": 1}
    assert preview["confirmation_id"] is None and preview["items"] == []
    message = preview["verdict_messages"]["backup_original_mismatch"]
    assert message.startswith("The backup copy doesn't look like the removed file")
    assert preview["backup_copies"]["originals_length_differs"] == 1
    assert worse.exists() and not better.exists()


def test_an_original_whose_print_contradicts_the_removed_copys_is_not_judged(
    mirrored: Mirrored,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music, drive, _share = mirrored
    better, _worse, _recovery, _removed = _cleared_removal(service, music)
    noise = random.Random(11)
    song = [noise.getrandbits(32) for _ in range(948)]
    another = [noise.getrandbits(32) for _ in range(948)]
    _identified_print(service, better, song)
    standin = _original(drive, music, better)

    _measuring(monkeypatch, {standin: another})
    contradicted = _preview(service)
    assert contradicted["by_verdict"] == {"backup_original_mismatch": 1}, contradicted
    assert contradicted["backup_copies"]["originals_fingerprint_differs"] == 1

    # Without its print measured (no fpcalc), the original waits instead.
    os.utime(standin, ns=(BACKED_UP_NS + 1_000_000_000,) * 2)
    _measuring(monkeypatch, {})
    waiting = _preview(service)
    assert waiting["by_verdict"] == {"backup_original_unchecked": 1}, waiting

    # The same recording's print: judged (a swap of the better audio).
    os.utime(standin, ns=(BACKED_UP_NS + 2_000_000_000,) * 2)
    _measuring(monkeypatch, {standin: song})
    judged = _preview(service)
    assert judged["by_verdict"] == {"swap": 1}, judged


@pytest.mark.parametrize("change", ["time", "bytes"])
def test_an_approved_original_that_changed_since_is_refused(
    mirrored: Mirrored,  # noqa: F811
    change: str,
) -> None:
    service, music, drive, _share = mirrored
    better, worse, _recovery, _removed = _cleared_removal(service, music)
    standin = _original(drive, music, better)
    approved = _approve_all(service)
    assert approved["files_from_backup_originals"] == 1
    data = bytearray(standin.read_bytes())
    if change == "time":
        # A new modification time: the approved plan no longer matches.
        os.utime(standin, ns=(BACKED_UP_NS + 5_000_000_000,) * 2)
        with pytest.raises(ValueError, match="approved proposal for the current plan"):
            _execute(service, approved)
    else:
        # Other bytes behind the same size and time: the SHA-256 checked at the restore refuses.
        data[-300] ^= 0xFF
        standin.write_bytes(bytes(data))
        os.utime(standin, ns=(BACKED_UP_NS, BACKED_UP_NS))
        done = _execute(service, approved)
        assert done["files_restored"] == 0 and done["restore_failed"] == 1, done
        (failed,) = done["items"][0]["restore_failed"]
        assert "changed since it was compared" in failed["message"]
    assert not better.exists() and worse.exists()


def test_the_three_choices_of_the_backup_copies_setting(
    mirrored: Mirrored,  # noqa: F811
) -> None:
    service, music, drive, _share = mirrored
    better, _worse, _recovery, _removed = _cleared_removal(service, music)
    standin = _original(drive, music, better)

    service.update_settings({"duplicate_reaudit_use_backup_copies": "off"})
    assert _preview(service)["by_verdict"] == {"recovery_missing": 1}
    off = service.invoke(
        "library.audio_quality.missing", {"scope": "past_removals", "count_only": True}
    )
    assert str(standin) not in off["sample"]

    service.update_settings({"duplicate_reaudit_use_backup_copies": "exact_only"})
    exact = _preview(service)
    assert exact["by_verdict"] == {"backup_copy_unproven": 1}, exact
    assert exact["backup_copies"]["mode"] == "exact_only"
    counted = service.invoke(
        "library.audio_quality.missing", {"scope": "past_removals", "count_only": True}
    )
    assert str(standin) not in counted["sample"]

    service.update_settings({"duplicate_reaudit_use_backup_copies": "exact_and_originals"})
    assert _preview(service)["by_verdict"] == {"swap": 1}


def test_what_the_re_audit_measures_of_an_original_is_remembered(
    mirrored: Mirrored,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music, drive, _share = mirrored
    better, _worse, _recovery, _removed = _cleared_removal(service, music)
    standin = _original(drive, music, better)
    reads: list[Path] = []
    inspect: Callable[..., Any] = media.inspect_media

    def counted(path: Any, **kwargs: Any) -> Any:
        reads.append(Path(path))
        return inspect(path, **kwargs)

    monkeypatch.setattr(media, "inspect_media", counted)

    first = _preview(service)
    assert first["by_verdict"] == {"swap": 1}, first
    assert reads == [standin]
    assert _checks(first)["original"]["facts"]["remembered"] is False
    with service.session_factory() as session:
        stored = session.execute(
            text("SELECT check_kind FROM file_check_memory WHERE normalized_path = :path"),
            {"path": normalize_path(standin)},
        ).all()
    assert ("integrity",) in stored and ("file_sha256",) in stored

    reads.clear()
    second = _preview(service)
    assert reads == []
    assert _checks(second)["original"]["facts"]["remembered"] is True
    assert second["confirmation_id"] == first["confirmation_id"]
