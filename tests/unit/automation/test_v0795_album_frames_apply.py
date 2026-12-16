"""0.7.95, ruling (cl): Apply aligns a written album's compilation frames, keeps the
frames before the write in its preview and receipt, Undo restores every byte, and the read-only
``library.stale_frames.audit`` lists the written files that still carry such frames (a write under
``album_write_original_frames = preserve``, as before 0.7.95). Synthetic seed only.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from mutagen.id3 import ID3, TCMP, TDOR, TSO2, TXXX

from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.album_frames import read_album_frames
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.automation.service import AutomationService


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _copy(service: AutomationService, seeded: UatSeedResult, name: str) -> tuple[Path, str]:
    """A researched copy of the seeded source ripped from a compilation."""

    copy = seeded.media_directory / name / "Synthetic Source.mp3"
    copy.parent.mkdir()
    shutil.copyfile(seeded.source_path, copy)
    tags = ID3(copy)
    tags.add(cast(Any, TDOR)(encoding=1, text=["1990-05-01"]))
    tags.add(cast(Any, TXXX)(encoding=1, desc="originalyear", text=["1990"]))
    tags.add(cast(Any, TCMP)(encoding=1, text=["1"]))
    tags.add(cast(Any, TSO2)(encoding=1, text=["Various Artists"]))
    tags.save(copy, v2_version=3)
    service.scan(selected_files=[copy])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(copy)
    candidates = service.list_candidates(copy)["items"]
    return copy, str(candidates[0]["id"])


def _apply(service: AutomationService, path: Path, candidate_id: str) -> dict[str, Any]:
    service.approve(path, candidate_id)
    preview = service.preview_review_apply(path, candidate_id)
    result = service.execute_review_apply(
        path,
        candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
    )
    return {"preview": preview, "result": result}


def test_apply_aligns_the_frames_keeps_them_in_the_receipt_and_undo_restores_them(
    tmp_path: Path,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cl")
    service = AutomationService.open(seeded.app_paths)
    try:
        kept, kept_candidate = _copy(service, seeded, "preserved")
        aligned, aligned_candidate = _copy(service, seeded, "aligned")

        service.update_settings({"album_write_original_frames": "preserve"})
        preserved = _apply(service, kept, kept_candidate)
        service.update_settings({"album_write_original_frames": "align"})
        written = _apply(service, aligned, aligned_candidate)
        kept_path = Path(preserved["result"]["target_path"])
        aligned_path = Path(written["result"]["target_path"])
        kept_frames = read_album_frames(kept_path)
        aligned_frames = read_album_frames(aligned_path)

        audit = service.audit_stale_frames()
        everything = service.audit_stale_frames(statuses=["stale", "aligned"])
        by_paths = service.invoke(
            "library.stale_frames.audit", {"paths": [str(aligned_path)], "statuses": ["aligned"]}
        )
        aligned_bytes = aligned_path.read_bytes()
        undone = service.undo_review_apply(written["result"]["operation_id"])
        restored = read_album_frames(Path(written["result"]["source_path"]))
    finally:
        service.close()

    assert preserved["preview"]["album_frames"] is None
    assert preserved["result"]["album_frames"] is None
    plan = written["preview"]["album_frames"]
    assert plan["setting"] == "album_write_original_frames"
    date = plan["plan"]["original_date"]
    assert date[:4].isdigit() and date[:4] != "1990"
    managed = dict(written["preview"]["manifest"]["managed_values"]["album_frames"])
    # 0.7.99 (unreleased): the plan's dataclass also says it aligns the original-date frames.
    assert managed.pop("align_original_date") is True
    assert managed == plan["plan"]
    before = written["result"]["album_frames"]["before"]
    assert before["compilation"] == ["TCMP=1"]
    assert before["album_artist_sort"] == ["TSO2=Various Artists"]
    assert "TDOR=1990-05-01" in before["original_date"]

    assert aligned_frames is not None and kept_frames is not None
    assert aligned_frames["compilation"] == [] and aligned_frames["album_artist_sort"] == []
    assert all(
        text.split("=", 1)[1] in {date, date[:4]} for text in aligned_frames["original_date"]
    )
    assert kept_frames["compilation"] == ["TCMP=1"]

    assert audit["read_only"] is True
    assert [item["path"] for item in audit["items"]] == [str(kept_path)]
    assert audit["items"][0]["stale_kinds"] == ["album_artist_sort", "compilation", "original_date"]
    assert audit["next_action"]
    statuses = {item["path"]: item["status"] for item in everything["items"]}
    assert statuses[str(kept_path)] == "stale" and statuses[str(aligned_path)] == "aligned"
    assert [item["path"] for item in by_paths["items"]] == [str(aligned_path)]

    assert undone["operation_id"]
    assert aligned_bytes != b""
    assert restored is not None and restored["compilation"] == ["TCMP=1"]
