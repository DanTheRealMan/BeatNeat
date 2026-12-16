"""0.7.96 part B: a values row clears fields (``reviewer_values_clear``): the decision
records the clear, the manifest carries it (bound by migration 0077's guard), Apply removes the
date and genre with the original-date frames (ruling cp with ruling cl), the preview and receipt
list them, the backup is kept under ``database_history`` and Undo restores every byte; the tranche
takes ``clear`` and the ``frames_only`` row kind. Synthetic seed only."""

from __future__ import annotations

import hashlib
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TCON, TDOR, TDRC

from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.album_frames import read_album_frames
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.domain.cleared_fields import normalize_clear


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _dated_copy(service: AutomationService, seeded: UatSeedResult, name: str) -> Path:
    copy = seeded.media_directory / name / "Synthetic Source.mp3"
    copy.parent.mkdir()
    shutil.copyfile(seeded.source_path, copy)
    tags = ID3(copy)
    tags.delall("TDRC")
    tags.add(cast(Any, TDRC)(encoding=1, text=["2012-12-21"]))
    tags.add(cast(Any, TDOR)(encoding=1, text=["2012"]))
    tags.delall("TCON")
    tags.add(cast(Any, TCON)(encoding=1, text=["BadMusic"]))
    tags.save(copy, v2_version=3)
    service.scan(selected_files=[copy])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(copy)
    return copy


def test_normalize_clear_refuses_what_cannot_be_cleared() -> None:
    assert normalize_clear(["genre", "date"]) == ("date", "genre")
    for bad in (["title"], ["album"], ["date", "date"], "date", [3]):
        with pytest.raises(ValueError):
            normalize_clear(bad)


def test_a_cleared_date_and_genre_are_removed_journaled_and_undone(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-clear")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_strategy": "database_history"})
        copy = _dated_copy(service, seeded, "Test Tones")
        original = hashlib.sha256(copy.read_bytes()).hexdigest()
        with pytest.raises(ValueError, match="both supplied and cleared"):
            service.approve_values(
                copy, evidence_note="Test Tones carry no date.", date="1999", clear=["date"]
            )
        approval = service.approve_values(
            copy,
            evidence_note="Test Tones carry no date (ruling cp); the genre is stale.",
            album="Test Tones",
            clear=["date", "genre"],
            lock_filename=True,
        )
        candidate = str(approval["candidate_id"])
        preview = service.preview_review_apply(
            copy, candidate, lock_filename=True, path_update_mode="keep_current"
        )
        result = service.execute_review_apply(
            copy,
            candidate,
            confirmation_id=str(preview["confirmation_id"]),
            lock_filename=True,
            path_update_mode="keep_current",
        )
        written = Path(result["target_path"])
        after = inspect_media(written).to_record()
        frames = read_album_frames(written)
        undone = service.undo_review_apply(result["operation_id"])
        restored = hashlib.sha256(Path(result["source_path"]).read_bytes()).hexdigest()
        service.update_settings({"reviewer_values_clear": "refuse"})
        with pytest.raises(ValueError, match="Clearing fields in values rows"):
            service.approve_values(copy, evidence_note="again", clear=["genre"])
    finally:
        service.close()

    assert approval["cleared_fields"] == ["date", "genre"]
    managed = preview["manifest"]["managed_values"]
    assert managed["cleared"] == ["date", "genre"]
    assert managed["date"] is None and managed["genre"] is None
    assert managed["album_frames"]["original_date"] is None
    assert preview["cleared"]["fields"] == ["date", "genre"]
    assert preview["cleared"]["before"]["date"] == "2012-12-21"
    assert result["cleared"]["before"]["genre"] == "BadMusic"
    assert result["backup_retained"] is True
    assert after.get("date") in (None, "") and after.get("genre") in (None, "")
    assert after.get("album") == "Test Tones"
    assert frames is not None and frames["original_date"] == []
    assert undone["operation_id"]
    assert restored == original


def test_a_frames_only_and_a_clear_row_in_a_tranche_preview(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-clear-tranche")
    service = AutomationService.open(seeded.app_paths)
    try:
        copy = _dated_copy(service, seeded, "Comedy")
        preview = service.invoke(
            "library.tranche.preview",
            {
                "name": "clear",
                "items": [
                    {"path": str(copy), "decision": "frames_only"},
                    {"path": str(seeded.source_path), "decision": "values", "clear": ["date"]},
                ],
            },
        )
        refused = service.invoke(
            "library.tranche.preview",
            {
                "name": "clear-bad",
                "items": [
                    {
                        "path": str(copy),
                        "decision": "values",
                        "values": {"date": "1999"},
                        "clear": ["date"],
                    },
                    {"path": str(seeded.source_path), "decision": "keep", "clear": ["date"]},
                ],
            },
        )
    finally:
        service.close()

    items = {item["path"]: item for item in preview["items"]}
    frames = items[str(copy)]
    assert frames["decision"] == "values" and frames["frames_only"] is True
    assert frames["values"]["album"] and "filename" in frames["locks"]
    assert items[str(seeded.source_path)]["clear"] == ["date"]
    assert not preview.get("problems")
    problems = [problem["problem"] for problem in refused["problems"]]
    assert any("both supplied and cleared" in problem for problem in problems)
    assert any("values only" in problem for problem in problems)
