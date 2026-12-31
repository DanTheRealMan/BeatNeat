"""0.7.88 part B: the duplicates audit, removal preview and execute with the detailed quality model.

Two copies of one recording (the same stored fingerprint), the same inventory bit rate: under the
0.7.87 ranking the copy in the preferred folder is kept; with cached audio-quality profiles the
detailed model keeps the clean LAME -V 0 copy and removes the copy whose decode reports errors,
and says so in the group's reason, each copy's profile, the preview, the confirmation, the
receipt and the journal. Real MPEG frames (a scan reads them), profiles written to the cache.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (
    _copies,
    _fingerprint,
    _integrity,
    _mp3,
    _network,
    _scan,
)

from beatneat.application.audio_quality import clear_memo
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.audio_quality_repository import AudioQualityStore, ProfileEntry
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.domain import audio_quality as aq


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    clear_memo()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "duplicate_copies_location_priority": [
                str(music / "Main Library"),
                "*",
                str(music / "Device Copies"),
            ],
        }
    )
    service.add_root(music)
    try:
        yield service, music
    finally:
        service.close()
        clear_memo()


def _profile(*, mode: str = "cbr", preset: str | None = None, errors: int = 0) -> aq.QualityProfile:
    return aq.QualityProfile(
        header=aq.HeaderFacts(
            codec="mp3",
            bitrate_kbps=192.0,
            bitrate_mode=mode,
            sample_rate=44_100,
            channels=2,
            encoder="LAME 3.99.5",
            encoder_settings=preset,
        ),
        decoded=aq.DecodedFacts(
            seconds=10.0,
            decoded_seconds=10.4,
            cutoff_hz=19_500.0,
            cutoff_sharpness_db=50.0,
            decode_errors=errors,
            dynamic_range_db=9.0,
            loudness_lufs=-11.0,
        ),
        status="analysed",
    )


def _store(service: AutomationService, path: Path, profile: aq.QualityProfile) -> None:
    identity = path.stat()
    AudioQualityStore(service.session_factory).put_many(
        [ProfileEntry(str(path), identity.st_size, identity.st_mtime_ns, profile)]
    )


def _pair(service: AutomationService, music: Path) -> tuple[Path, Path]:
    filed = _mp3(music / "Main Library" / "B-52s" / "Roam.mp3", title="Roam", kbps=192)
    backup = _mp3(
        music / "Device Copies" / "F01" / "Roam.mp3", title="Roam", kbps=192, marker=b"BBBB"
    )
    _scan(service, music)
    _fingerprint(service, [filed, backup], "e" * 64)
    return filed, backup


def _audit(service: AutomationService) -> dict[str, Any]:
    result = service.audit_duplicate_copies(statuses=["copies"])
    (group,) = _copies(list(result["items"]))
    return {"result": result, "group": group}


def test_the_detailed_model_keeps_the_clean_vbr_copy_and_says_why(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    filed, backup = _pair(service, music)
    _store(service, filed, _profile(errors=30))
    _store(service, backup, _profile(mode="vbr", preset="-V 0"))

    service.update_settings({"duplicate_copies_quality_model": "basic"})
    basic = _audit(service)["group"]
    assert basic["kept_path"] == str(backup) and basic["quality_model"] == "basic"
    assert basic["members"][0]["quality"]["analysed"]
    assert "30 errors while playing" in basic["members"][1]["quality_reason"]

    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    audit = _audit(service)
    group = audit["group"]
    assert group["kept_path"] == str(backup) and group["quality_model"] == "detailed"
    assert group["remove_paths"] == [str(filed)]
    assert group["kept_because"].startswith("Kept MP3 LAME 3.99.5 -V 0 VBR 192 kbps")
    assert "30 decoder error(s)" in group["kept_because"]
    kept, removed = group["members"]
    assert kept["quality"]["analysed"] and kept["quality"]["bitrate_mode"] == "vbr"
    assert kept["quality"]["encoder_tier"] == 3 and kept["quality"]["equivalent_kbps"] == 240.0
    assert removed["decided_by"] == "integrity"
    assert "fewer decoder errors" in removed["quality_reason"]
    assert audit["result"]["quality_profiles"]["cached"] == 2
    assert audit["result"]["settings"]["quality"]["model"] == "detailed"

    _network(monkeypatch)
    paths = [filed, backup]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    assert plan["group_count"] == 1 and plan["files_removed"] == 1
    assert plan["quality_profiles"]["cached"] == 2
    (planned,) = plan["groups"]
    assert planned["members"][1]["quality_reason"] == removed["quality_reason"]
    # The model is bound into the confirmation.
    service.update_settings({"duplicate_copies_quality_model": "basic"})
    other = service.preview_duplicate_copies_removal(paths=paths)
    assert other["confirmation_id"] != plan["confirmation_id"]
    service.update_settings({"duplicate_copies_quality_model": "detailed"})

    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )
    assert result["status"] == "completed", result
    (outcome,) = result["groups"]
    assert outcome["quality_model"] == "detailed"
    assert outcome["kept_quality"].startswith("MP3 LAME 3.99.5 -V 0 VBR")
    (entry,) = outcome["removed"]
    assert entry["path"] == str(filed) and "decoder errors" in entry["quality_reason"]
    events = DuplicateRecoveryEventStore(service.session_factory).load_operation(
        str(entry["operation_id"])
    )
    details = events[-1].payload["details"]
    assert isinstance(details, dict)
    assert details["duplicate_quality_model"] == "detailed"
    assert "decoder errors" in str(details["duplicate_quality_reason"])
    assert str(details["duplicate_quality_summary"]).startswith("MP3 LAME 3.99.5 CBR 192 kbps")


def test_a_damaged_copy_loses_and_waits_for_the_other_decode(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    kept = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack", kbps=320)
    copy = _mp3(
        music / "Device Copies" / "Love Shack.mp3", title="Love Shack", kbps=128, marker=b"FF"
    )
    _scan(service, music)
    _fingerprint(service, [kept, copy], "d" * 64)
    _integrity(service, kept, "fail", "mpeg_frame_sync_lost")
    service.update_settings({"duplicate_copies_analysis_on_preview": "off"})
    group = _audit(service)["group"]
    assert group["kept_path"] == str(copy) and not group["removable"]
    assert group["not_removable"] == ["kept_copy_unmeasured"]
    assert group["members"][1]["decided_by"] == "integrity"
    assert group["members"][0]["quality"]["status"] == "not_read"
    _store(service, copy, _profile())
    assert _audit(service)["group"]["removable"]


def test_preview_modes_read_headers_or_nothing(library: tuple[AutomationService, Path]) -> None:
    service, music = library
    _pair(service, music)
    audit = _audit(service)
    assert audit["result"]["quality_profiles"]["headers_read"] == 2
    assert audit["group"]["members"][0]["quality"]["status"] == "header_only"
    assert not audit["group"]["members"][0]["quality"]["analysed"]
    clear_memo()
    service.update_settings({"duplicate_copies_analysis_on_preview": "off"})
    audit = _audit(service)
    assert audit["result"]["quality_profiles"]["headers_read"] == 0
    assert audit["group"]["members"][0]["quality"]["status"] == "not_read"
    # Without a decoded profile the location decides, as before.
    assert audit["group"]["kept_path"].endswith(str(Path("Main Library") / "B-52s" / "Roam.mp3"))
