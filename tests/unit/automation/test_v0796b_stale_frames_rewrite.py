"""0.7.96 part B: ``library.stale_frames.rewrite`` rewrites written albums whose (cl)
frames stayed stale (in one library 15,704 of 23,470 on 0.7.95) so only those frames change, keeps
each backup for Undo, and refuses any other change; Full Auto counts stale frames as a write.
Synthetic seed only (Abraxas-like original dates on the synthetic candidate's album)."""

from __future__ import annotations

import hashlib
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TCMP, TDOR, TSO2, TXXX

from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.album_frames import read_album_frames, stale_kinds
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import IdentificationReviewRepository


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _written_stale_copy(
    service: AutomationService, seeded: UatSeedResult, name: str, original: str
) -> Path:
    """A compilation rip (original date, TCMP, TSO2) whose album a 0.7.94-style write kept."""

    copy = seeded.media_directory / name / "Synthetic Source.mp3"
    copy.parent.mkdir()
    shutil.copyfile(seeded.source_path, copy)
    tags = ID3(copy)
    tags.add(cast(Any, TDOR)(encoding=1, text=[original]))
    tags.add(cast(Any, TXXX)(encoding=1, desc="originalyear", text=[original[:4]]))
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
    candidate = str(service.list_candidates(copy)["items"][0]["id"])
    service.update_settings({"album_write_original_frames": "preserve"})
    service.approve(copy, candidate)
    preview = service.preview_review_apply(copy, candidate)
    result = service.execute_review_apply(
        copy,
        candidate,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
    )
    service.update_settings({"album_write_original_frames": "align"})
    return Path(result["target_path"])


def test_the_rewrite_aligns_only_the_frames_and_undo_restores_them(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-rewrite")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_strategy": "database_history"})
        written = [
            _written_stale_copy(service, seeded, f"Abraxas {index}", original)
            for index, original in enumerate(("1990-03", "2001", "2004"))
        ]
        before_tags = {path: inspect_media(path).to_record() for path in written}
        before_bytes = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in written}
        preview = service.invoke(
            "library.stale_frames.rewrite.preview", {"paths": [str(path) for path in written]}
        )
        result = service.invoke(
            "library.stale_frames.rewrite.execute",
            {
                "paths": [str(path) for path in written],
                "confirmation_id": preview["confirmation_id"],
                "synchronize_plex": False,
            },
        )
        after = {path: read_album_frames(path) for path in written}
        after_tags = {path: inspect_media(path).to_record() for path in written}
        again = service.invoke(
            "library.stale_frames.rewrite.preview", {"paths": [str(path) for path in written]}
        )
        undone = service.invoke(
            "library.stale_frames.rewrite.undo",
            {"operation_ids": [item["operation_id"] for item in result["written"]]},
        )
        restored = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in written}
    finally:
        service.close()

    assert preview["count"] == 3 and preview["executable"] is True
    assert {row["decision"] for row in preview["tranche_rows"]} == {"frames_only"}
    assert set(preview["items"][0]["stale_kinds"]) == {
        "original_date",
        "compilation",
        "album_artist_sort",
    }
    assert result["counts"] == {"written": 3, "skipped": 0, "total": 3}
    assert all(item["verified"] and not item["backup_retained"] for item in result["written"])
    for path in written:
        frames = after[path] or {}
        assert (
            stale_kinds(
                frames,
                date=str(after_tags[path].get("date")),
                album_artist=str(after_tags[path].get("album_artist")),
            )
            == {}
        )
        for field in ("title", "artist", "album", "album_artist", "date", "genre"):
            assert after_tags[path].get(field) == before_tags[path].get(field), field
    assert again["count"] == 0
    assert undone["counts"] == {"undone": 3, "failed": 0}
    assert restored == before_bytes


def test_full_auto_counts_stale_frames_as_a_write(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-full-auto")
    service = AutomationService.open(seeded.app_paths)
    try:
        path = _written_stale_copy(service, seeded, "Secrets", "1991")
        record = inspect_media(path).to_record()
        service.approve_values(
            path,
            evidence_note="the file's own values; only the (cl) frames are stale",
            title=str(record["title"]),
            artist=str(record["artist"]),
            album=str(record["album"]),
            lock_filename=True,
        )
        with service.session_factory() as session:
            item = next(
                entry
                for entry in IdentificationReviewRepository(session).list_full_queue()
                if Path(entry.path) == path
            )
        change = service._approval_frame_change(path, item, record.get("album_artist"))
        writes = service._approval_writes(path, item, record.get("album_artist"))
        service.update_settings({"album_write_original_frames": "preserve"})
        preserved = service._approval_frame_change(path, item, record.get("album_artist"))
    finally:
        service.close()

    assert change is not None and set(change["album_frames"]) == {
        "album_artist_sort",
        "compilation",
        "original_date",
    }
    assert writes is True
    assert preserved is None


def _written_stale_m4a(service: AutomationService, seeded: UatSeedResult) -> Path:
    """The .m4a case (an audit found 430 'unreadable'): mutagen reads ``cpil`` as
    a bool; ``soaa`` names Various Artists; freeform original year and date."""

    from mutagen.mp4 import MP4

    from beatneat.audio.synthetic_media import write_m4a

    copy = write_m4a(seeded.media_directory / "Abraxas m4a" / "Synthetic Source.m4a", seconds=30.0)
    source_tags = inspect_media(seeded.source_path).to_record()
    audio = MP4(copy)
    if audio.tags is None:
        audio.add_tags()
    tags = cast(Any, audio.tags)
    tags["\xa9nam"] = [str(source_tags.get("title") or "Synthetic Source")]
    tags["\xa9ART"] = [str(source_tags.get("artist") or "Synthetic Artist")]
    tags["\xa9alb"] = [str(source_tags.get("album") or "Synthetic Album")]
    tags["cpil"] = True
    tags["soaa"] = ["Various Artists"]
    tags["----:com.apple.iTunes:originalyear"] = [b"1990"]
    tags["----:com.apple.iTunes:originaldate"] = [b"1990-03"]
    audio.save()
    service.scan(selected_files=[copy])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(copy)
    candidate = str(service.list_candidates(copy)["items"][0]["id"])
    service.update_settings({"album_write_original_frames": "preserve"})
    service.approve(copy, candidate)
    preview = service.preview_review_apply(copy, candidate)
    result = service.execute_review_apply(
        copy,
        candidate,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
    )
    service.update_settings({"album_write_original_frames": "align"})
    return Path(result["target_path"])


def test_an_m4a_with_a_bool_cpil_is_audited_rewritten_and_verified(tmp_path: Path) -> None:
    from mutagen.mp4 import MP4

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-m4a")
    service = AutomationService.open(seeded.app_paths)
    try:
        written = _written_stale_m4a(service, seeded)
        assert isinstance(cast(Any, MP4(written).tags)["cpil"], bool)
        audit = service.invoke("library.stale_frames.audit", {"paths": [str(written)]})
        preview = service.invoke("library.stale_frames.rewrite.preview", {"paths": [str(written)]})
        result = service.invoke(
            "library.stale_frames.rewrite.execute",
            {
                "paths": [str(written)],
                "confirmation_id": preview["confirmation_id"],
                "synchronize_plex": False,
            },
        )
        tags = cast(Any, MP4(written).tags)
        after = inspect_media(written).to_record()
    finally:
        service.close()

    (item,) = audit["items"]
    assert item["status"] == "stale"
    assert set(item["stale_kinds"]) == {"original_date", "compilation", "album_artist_sort"}
    assert result["counts"] == {"written": 1, "skipped": 0, "total": 1}
    assert result["written"][0]["verified"] is True
    assert "cpil" not in tags and "soaa" not in tags
    assert list(tags["----:com.apple.iTunes:originalyear"]) == [str(after["date"])[:4].encode()]


def test_a_tranche_frames_only_row_aligns_the_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """About 16,000 such files run as tranche rows ``{"decision": "frames_only"}``: the
    file's own values are approved with its name locked, Full Auto writes the frames (a frame
    change counts as a write) and the read-back checks they are no longer stale."""

    from tests.unit.automation.test_v0782_full_auto_plan import enable

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-tranche")
    service = AutomationService.open(seeded.app_paths)
    try:
        written = _written_stale_copy(service, seeded, "Abraxas tranche", "1990-03")
        enable(service, seeded, monkeypatch)
        service.update_settings({"tranche_pilot_size": 1})
        before = inspect_media(written).to_record()
        items = [{"path": str(written), "decision": "frames_only"}]
        preview = service.preview_tranche(items, name="frames")
        assert preview["problems"] == [], preview["problems"]
        result = service.execute_tranche(
            items, confirmation_id=preview["confirmation_id"], name=preview["name"]
        )
        after = inspect_media(written).to_record()
        frames = read_album_frames(written) or {}
    finally:
        service.close()

    assert result["status"] == "completed", result
    (item,) = result["items"]
    assert item["state"] == "written", item
    assert item["verification"] == "passed"
    assert (
        stale_kinds(frames, date=str(after["date"]), album_artist=str(after["album_artist"])) == {}
    )
    for field in ("title", "artist", "album", "album_artist", "date"):
        assert after.get(field) == before.get(field), field
