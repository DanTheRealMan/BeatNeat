"""0.8.36 part DQ: the re-audit of past duplicate removals with the corrected ranking and proof,
its swaps sent to a reviewed list and carried out only after approval.

A synthetic library (real MPEG frames, temporary folders) reproduces the music-loss audit's two
mistakes with the 0.8.35 settings, then re-audits them with today's:

* Brothers Four "Greenfields": the 192 kbps copy with a truncated final frame was removed for a
  clean 128 kbps copy. The re-audit proposes the swap with the repair; ``propose`` records it,
  ``decide`` approves it, and only then does the execute restore the 192 kbps copy, recycle the
  128 kbps one through the duplicates removal and trim the truncated frame.
* Mark Dinning "Teen Angel": a copy removed as "the same recording" whose fingerprints differ in
  44 % of their bits is ``different_recording``: restored, and both copies stay.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0761_duplicate_copies import (
    RECORDING,
    _integrity,
    _mp3,
    _network,
    _record_id,
    _recording,
    _scan,
)
from tests.unit.automation.test_v0788b_duplicate_reaudit import _profile, _store

from beatneat.application import duplicate_copies as dc
from beatneat.application.audio_quality import clear_memo
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.playback import PlaybackError, PlaybackRequest
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import duplicate_reaudit as reaudit
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_swap_repository import SwapProposalStore
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.chromaprint import compress_fingerprint


class _Fpcalc:
    """A fake fpcalc: one fingerprint per song title (copies of a song share it)."""

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def availability(self) -> FingerprintAvailability:
        return FingerprintAvailability(available=True, executable="fpcalc", reason="")

    def fingerprint(self, path: Path) -> FingerprintResult:
        song = path.stem.split(" - ")[-1].split(" ", 1)[-1] if " " in path.stem else path.stem
        return FingerprintResult(fingerprint=f"AQAD-{song.casefold()}", duration_seconds=10.0)


OLD_SETTINGS = {
    "duplicate_copies_repairable_defects": "prefer_no_repair",
    "duplicate_copies_recording_proof": "recording_id",
}


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Path]]:
    clear_memo()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "recovery"),
            "duplicate_copies_location_priority": [
                str(music / "Main Library"),
                "*",
                str(music / "Device Copies"),
            ],
            "duplicate_copies_analysis_on_preview": "off",
            **OLD_SETTINGS,
        }
    )
    service.add_root(music)
    _network(monkeypatch)
    monkeypatch.setattr("beatneat.automation.service.ChromaprintAdapter", _Fpcalc)
    monkeypatch.setattr("beatneat.automation.duplicate_reaudit.ChromaprintAdapter", _Fpcalc)
    # No measured prints (no fpcalc in the tests): the database's prints decide.
    monkeypatch.setattr(dc.FileReader, "measured_fingerprint", lambda _self, _path: None)
    try:
        yield service, music
    finally:
        service.close()
        clear_memo()


def _truncated(path: Path) -> Path:
    """Append a cut-short 192 kbps frame (the audit's truncated final frame)."""

    with path.open("ab") as stream:
        stream.write(mpeg_frames(layer=3, frames=1, kbps=192)[:150])
    return path


def _remove(service: AutomationService, paths: list[Path]) -> dict[str, Any]:
    plan = service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
    assert plan["confirmation_id"], plan
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"]), synchronize_plex=False
    )
    assert result["status"] == "completed", result
    return result


def _greenfields(service: AutomationService, music: Path) -> tuple[Path, Path]:
    better = _truncated(
        _mp3(
            music / "Assorted" / "Billboard 1960" / "Brothers Four - Greenfields.mp3",
            title="Greenfields",
            artist="The Brothers Four",
            album="Billboard Top 100 of 1960",
            kbps=192,
            marker=b"G192",
        )
    )
    worse = _mp3(
        music / "Main Library" / "Brothers Four" / "Singles 1960" / "13 Greenfields.mp3",
        title="Greenfields",
        artist="The Brothers Four",
        album="Billboard Top 100 of 1960",
        kbps=128,
        marker=b"G128",
    )
    _scan(service, music)
    service.fingerprint([better, worse])
    _integrity(service, better, "fail", "truncated_final_frame")
    _integrity(service, worse, "pass", "none")
    return better, worse


def _today(service: AutomationService) -> None:
    service.update_settings(
        {
            "duplicate_copies_repairable_defects": "repair_better_copy",
            "duplicate_copies_recording_proof": "fingerprints_agree",
        }
    )


@pytest.mark.parametrize("swap", [False, True], ids=["removal", "swap"])
def test_kept_copy_with_unusable_vbri_still_needs_manual_repair(
    library: tuple[AutomationService, Path], swap: bool
) -> None:
    from beatneat.audio.mpeg_header_repair import id3v2_end

    service, music = library
    title = "Rivers of Frost"
    better, worse = (
        _mp3(
            music / folder / "01 Rivers of Frost.mp3",
            title=title,
            artist="Violet Satellites",
            album="Synthetic Clouds",
            kbps=rate,
        )
        for folder, rate in (("Assorted", 192), ("Main Library", 128))
    )
    data = better.read_bytes()
    start = id3v2_end(data)
    frame = bytearray(626)
    frame[:4] = data[start : start + 4]
    frame[36:42] = b"VBRI\x00\x01"
    frame[46:50] = (len(data) - start + len(frame)).to_bytes(4, "big")
    frame[50:54] = (400).to_bytes(4, "big")
    original = data[:start] + frame + data[start:]
    better.write_bytes(original)
    _scan(service, music)
    service.fingerprint([better, worse])
    _integrity(service, better, "fail", "duration_header_wrong")
    _integrity(service, worse, "pass", "none")
    if swap:
        _remove(service, [better, worse])
        assert not better.exists()
        _today(service)
        service.propose_duplicates_reaudit(require_analysis=False)
        (proposal,) = service.duplicates_reaudit_proposals()["proposals"]
        service.decide_duplicates_reaudit(keys=[proposal["key"]], decision="approve")
        approved = service.preview_duplicates_reaudit(approved=True, require_analysis=False)
        done = service.execute_duplicates_reaudit(
            confirmation_id=approved["confirmation_id"],
            group_keys=approved["group_keys"],
            require_analysis=False,
            synchronize_plex=False,
        )
        (repair,) = done["repairs"]
    else:
        _today(service)
        (repair,) = _remove(service, [better, worse])["kept_repairs"]
    assert repair["duration_header"] == "refused"
    assert "Repair duration header" in repair["duration_header_error"]
    assert better.read_bytes() == original


def test_a_past_swap_sample_plays_the_then_and_now_files_from_exact_evidence(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    better, worse = _greenfields(service, music)
    removal = _remove(service, [better, worse])
    _today(service)
    service.propose_duplicates_reaudit(require_analysis=False)
    (proposal,) = service.duplicates_reaudit_proposals()["proposals"]
    recovery = Path(removal["groups"][0]["removed"][0]["recovery_path"])
    backup_before, library_before = recovery.read_bytes(), worse.read_bytes()
    operations: list[PlaybackRequest] = []

    class _Player:
        def needs_decoder(self, _path: Path) -> bool:
            return False

        def play(self, request: PlaybackRequest) -> dict[str, Any]:
            operations.append(request)
            return {"state": "playing"}

    monkeypatch.setattr(service, "_playback_engine", lambda: _Player())
    key = proposal["key"]
    service.play_duplicate_swap_sample(key, preferred=False)
    service.play_duplicate_swap_sample(key, preferred=True)
    assert [request.path for request in operations] == [worse, recovery]
    assert all(request.preview_seconds == 30 for request in operations)
    assert worse.read_bytes() == library_before and recovery.read_bytes() == backup_before
    assert not better.exists()
    assert service.duplicates_reaudit_proposals()["proposals"][0]["state"] == "proposed"

    service.play_duplicate_swap_sample(key, preferred=True, is_cancelled=lambda: True)
    assert len(operations) == 2
    recovery.write_bytes(backup_before[:-1] + bytes([backup_before[-1] ^ 1]))
    with pytest.raises(PlaybackError, match="no longer matches its receipt"):
        service.play_duplicate_swap_sample(key, preferred=True)
    assert len(operations) == 2 and not better.exists()


def test_measured_errors_reopen_a_removal_even_under_prefer_no_repair(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    short, kept = _greenfields(service, music)
    (group,) = _remove(service, [short, kept])["groups"]
    (gone,) = group["removed"]
    assert gone["path"] == str(short)
    _store(service, kept, _profile(errors=35))
    _store(service, gone["recovery_path"], _profile())
    preview = service.invoke("library.duplicates.reaudit.preview", {})
    (item,) = preview["items"]
    assert item["verdict"] == "swap" and item["remove"] == [str(kept)]
    assert item["repairs"][0]["path"] == str(short)
    assert "35 errors while playing" in item["reason"]
    assert item["pattern"] == "decoder_errors"
    assert kept.exists() and not short.exists()


def test_the_greenfields_swap_is_proposed_approved_and_carried_out_with_its_repair(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    better, worse = _greenfields(service, music)
    # 0.8.35: the 192 kbps copy is removed for the clean 128 kbps one (the audit's finding).
    result = _remove(service, [better, worse])
    (group,) = result["groups"]
    assert group["kept_path"] == str(worse)
    assert not better.exists()
    _today(service)

    preview = service.invoke("library.duplicates.reaudit.preview", {"require_analysis": False})
    assert preview["by_verdict"] == {"swap": 1}, preview
    (item,) = preview["items"]
    assert item["remove"] == [str(worse)]
    assert [entry["path"] for entry in item["restore"]] == [str(better)]
    assert [entry["path"] for entry in item["repairs"]] == [str(better)]
    assert {copy["path"] for copy in item["keep"]} == {str(better)}
    assert {copy["path"] for copy in item["recycle"]} == {str(worse)}
    assert item["keep"][0]["repair"] is True and item["keep"][0]["restored"] is True
    assert "MP3 192 kbps" in item["keep"][0]["quality"]
    assert "repaired losslessly" in item["reason"]
    assert preview["execute_mode"] == "approved_proposals"
    # Nothing is written without an approval: the execute refuses an unapproved swap.
    with pytest.raises(ValueError, match="approved"):
        service.execute_duplicates_reaudit(
            confirmation_id=str(preview["confirmation_id"]), require_analysis=False
        )
    with pytest.raises(ValueError, match="No swap proposal is approved"):
        service.preview_duplicates_reaudit(approved=True, require_analysis=False)

    proposed = service.invoke("library.duplicates.reaudit.propose", {"require_analysis": False})
    assert proposed["recorded"]["new"] == 1 and proposed["actionable"] == 1
    listing = service.invoke("library.duplicates.reaudit.proposals", {"states": ["proposed"]})
    (proposal,) = listing["proposals"]
    assert proposal["verdict"] == "swap" and proposal["state"] == "proposed"
    assert proposal["keep"][0]["path"] == str(better)
    # Proposing again keeps the decision of an unchanged swap.
    again = service.invoke("library.duplicates.reaudit.propose", {"require_analysis": False})
    assert again["recorded"] == {"new": 0, "unchanged": 1, "reopened": 0, "applied_left": 0}

    decided = service.invoke(
        "library.duplicates.reaudit.decide", {"keys": [proposal["key"]], "decision": "approve"}
    )
    assert decided["decided"] == 1
    approved = service.preview_duplicates_reaudit(approved=True, require_analysis=False)
    assert approved["group_keys"] == [proposal["key"]] and approved["confirmation_id"]
    done = service.execute_duplicates_reaudit(
        confirmation_id=str(approved["confirmation_id"]),
        group_keys=approved["group_keys"],
        require_analysis=False,
        synchronize_plex=False,
    )

    assert done["files_restored"] == 1 and done["files_removed"] == 1, done
    assert better.exists() and not worse.exists()
    assert done["files_repaired"] == 1
    (repair,) = done["repairs"]
    assert repair["path"] == str(better) and repair["truncated_frame"] == "repaired"
    # The swap's own duplicates removal repaired the copy it kept (part of the same step).
    assert done["duplicates_removal"]["kept_repairs"] == [repair]
    assert dc.FileReader(service.session_factory).mpeg_span(str(better))  # still an MP3
    assert service.preview_truncated_frame_repair([better])["repairable_count"] == 0
    state = SwapProposalStore(service.session_factory).get_many([proposal["key"]])
    assert state[proposal["key"]].state == "applied"
    assert state[proposal["key"]].apply_run_id == done["run_id"]
    # Undo: the copy the swap recycled comes back.
    undone = service.invoke("library.duplicates.restore", {"run_id": done["run_id"]})
    assert worse.exists(), undone


def test_a_rejected_swap_is_never_carried_out_and_a_stale_one_is_marked(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    better, worse = _greenfields(service, music)
    _remove(service, [better, worse])
    _today(service)
    service.propose_duplicates_reaudit(require_analysis=False)
    store = SwapProposalStore(service.session_factory)
    ((key, _proposal),) = store.get_many(store.active_keys()).items()
    service.decide_duplicates_reaudit(keys=[key], decision="reject", note="keep the album copy")
    with pytest.raises(ValueError, match="No swap proposal is approved"):
        service.preview_duplicates_reaudit(approved=True, require_analysis=False)
    preview = service.preview_duplicates_reaudit(group_keys=[key], require_analysis=False)
    with pytest.raises(ValueError, match="approved proposal"):
        service.execute_duplicates_reaudit(
            confirmation_id=str(preview["confirmation_id"]),
            group_keys=[key],
            require_analysis=False,
        )
    assert worse.exists() and not better.exists()
    # Decisions: reopen sends it back; an unknown key is refused.
    reopened = service.decide_duplicates_reaudit(keys=[key, "missing"], decision="reopen")
    assert reopened["results"][key]["state"] == "proposed"
    assert reopened["results"]["missing"] == {"outcome": "unknown"}
    with pytest.raises(ValueError, match="Unknown decision"):
        service.decide_duplicates_reaudit(keys=[key], decision="maybe")
    # Back to the 0.8.35 ranking: the swap is no longer actionable, a full propose marks it stale.
    service.update_settings({"duplicate_copies_repairable_defects": "prefer_no_repair"})
    result = service.propose_duplicates_reaudit(require_analysis=False)
    assert result["marked_stale"] == 1
    assert store.get_many([key])[key].state == "stale"
    refused = service.decide_duplicates_reaudit(keys=[key], decision="approve")
    assert refused["results"][key] == {"outcome": "not_allowed", "state": "stale"}


def test_the_confirmed_page_execute_of_0835_needs_no_proposal(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    better, worse = _greenfields(service, music)
    _remove(service, [better, worse])
    _today(service)
    service.update_settings({"duplicate_reaudit_execute": "confirmed_page"})
    preview = service.preview_duplicates_reaudit(require_analysis=False)
    done = service.execute_duplicates_reaudit(
        confirmation_id=str(preview["confirmation_id"]),
        require_analysis=False,
        synchronize_plex=False,
    )
    assert done["execute_mode"] == "confirmed_page" and done["files_restored"] == 1
    assert better.exists() and not worse.exists()


def _store_print(service: AutomationService, path: Path, items: list[int]) -> int:
    """A real (decompressible) Chromaprint print as the file's current fingerprint."""

    payload = compress_fingerprint(items)
    with service.session_factory.begin() as session:
        fingerprint = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=120_000,
            fingerprint_payload=payload,
            fingerprint_digest=uuid.uuid4().hex,
            generated_at=datetime.now(UTC),
        )
        session.add(fingerprint)
        session.flush()
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        assert model is not None
        model.current_fingerprint_id = fingerprint.id
        model.fingerprint_state = "ready"
        model.fingerprint = None
        return int(fingerprint.id)


def _identification_run(service: AutomationService, path: Path, fingerprint_id: int) -> None:
    from beatneat.db.models import IdentificationRunModel

    record = _record_id(service, path)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, record)
        assert model is not None
        session.add(
            IdentificationRunModel(
                id=str(uuid.uuid4()),
                inventory_record_id=record,
                fingerprint_id=fingerprint_id,
                source_size_bytes=model.size_bytes,
                source_modified_time_ns=model.modified_time_ns,
                resolver_version="test",
                scoring_policy_version="test",
                status="completed",
                created_at=datetime.now(UTC),
            )
        )


def test_a_removal_of_another_recording_is_restored_and_both_copies_stay(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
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
    noise = random.Random(4)
    song = [noise.getrandbits(32) for _ in range(948)]
    another = [noise.getrandbits(32) for _ in range(948)]
    # Each copy's print, as its identification run used it (a removal clears the record's own).
    _identification_run(service, kept, _store_print(service, kept, song))
    _identification_run(service, other, _store_print(service, other, another))
    # 0.8.35: the recording id alone proved them copies; the bit rate kept the 192 kbps copy.
    result = _remove(service, [kept, other])
    (group,) = result["groups"]
    assert group["proof_kind"] == "same_recording"
    removed = Path(group["removed"][0]["path"])
    survivor = Path(group["kept_path"])
    assert not removed.exists() and survivor.exists()
    _today(service)

    preview = service.preview_duplicates_reaudit(require_analysis=False)
    assert preview["by_verdict"] == {"different_recording": 1}, preview
    (item,) = preview["items"]
    (check,) = item["proof_checks"].values()
    assert check["verdict"] == "different" and check["bit_error_rate"] > 0.4
    assert item["remove"] == [] and [entry["path"] for entry in item["restore"]] == [str(removed)]
    assert "another recording" in item["reason"]

    service.propose_duplicates_reaudit(require_analysis=False)
    keys = [item["key"]]
    service.decide_duplicates_reaudit(keys=keys, decision="approve")
    approved = service.preview_duplicates_reaudit(approved=True, require_analysis=False)
    done = service.execute_duplicates_reaudit(
        confirmation_id=str(approved["confirmation_id"]),
        group_keys=approved["group_keys"],
        require_analysis=False,
        synchronize_plex=False,
    )
    assert done["files_restored"] == 1 and done["files_removed"] == 0
    assert removed.exists() and survivor.exists()


def test_the_removals_for_one_kept_copy_are_judged_together(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    worse = _mp3(
        music / "Main Library" / "Bobby Vee" / "59 Devil or Angel.mp3",
        title="Devil or Angel",
        artist="Bobby Vee",
        kbps=128,
        marker=b"D128",
    )
    first = _truncated(
        _mp3(
            music / "Assorted" / "One" / "01 Devil or Angel.mp3",
            title="Devil or Angel",
            artist="Bobby Vee",
            kbps=192,
            marker=b"D192",
        )
    )
    second = _truncated(
        _mp3(
            music / "Assorted" / "Two" / "01 Devil or Angel.mp3",
            title="Devil or Angel",
            artist="Bobby Vee",
            kbps=256,
            marker=b"D256",
        )
    )
    _scan(service, music)
    service.fingerprint([worse, first, second])
    for path in (first, second):
        _integrity(service, path, "fail", "truncated_final_frame")
    _integrity(service, worse, "pass", "none")
    # Two runs, each removing one better copy for the 128 kbps one.
    _remove(service, [first, worse])
    _remove(service, [second, worse])
    _today(service)

    preview = service.preview_duplicates_reaudit(require_analysis=False)

    assert preview["groups_total"] == 1 and preview["by_verdict"] == {"swap": 1}
    (item,) = preview["items"]
    assert item["key"].startswith("kept-") and len(item["groups"]) == 2
    # Only the best removed copy comes back.
    assert [entry["path"] for entry in item["restore"]] == [str(second)]
    assert sorted(item["removed_then"]) == sorted([str(first), str(second)])
    assert reaudit.MAX_MEASURED_PRINTS == 256


def test_named_approved_swap_stays_bound_after_the_execute_mode_changes(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    better, worse = _greenfields(service, music)
    _remove(service, [better, worse])
    _today(service)
    service.propose_duplicates_reaudit(require_analysis=False)
    (key,) = SwapProposalStore(service.session_factory).active_keys()
    service.decide_duplicates_reaudit(keys=[key], decision="approve")

    with pytest.raises(ValueError, match=r"named swap.*approved"):
        service.preview_duplicates_reaudit(
            approved=True, group_keys=["unknown"], require_analysis=False
        )
    preview = service.preview_duplicates_reaudit(
        approved=True, group_keys=[key], require_analysis=False
    )
    assert preview["group_keys"] == [key]

    service.update_settings({"duplicate_reaudit_execute": "confirmed_page"})
    service.decide_duplicates_reaudit(keys=[key], decision="reject")
    with pytest.raises(ValueError, match="approved proposal"):
        service.execute_duplicates_reaudit(
            confirmation_id=str(preview["confirmation_id"]),
            group_keys=[key],
            require_analysis=False,
            approved=True,
            synchronize_plex=False,
        )
    assert worse.exists() and not better.exists()
