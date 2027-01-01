"""0.7.61: duplicate copies of one recording: the audit, the confirmed removal and the restore.

The duplicate-copies rule: for duplicate copies of the same track keep the copy with the best
audio (lossless, higher bit rate, integrity), on a tie prefer the earliest folder of the location
priority (here ``Main Library``, then other folders, then ``Device Copies``); the other copies go
to managed recovery (never permanently deleted), with their Plex playlist entries carried to
the kept copy. These tests build synthetic libraries (real
MPEG Layer III frames, so durations and bit rates are what a scan reads) and check every proof
kind, the versions kept separate, the ranking, the metadata carry through the metadata
transaction, the removal through ``library.delete`` with its journal and restore, the refusals
and every interface. Synthetic fixtures only.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TRCK
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from beatneat.application import uat_seed
from beatneat.application.duplicate_copies import (
    AuditSettings,
    DuplicateCopiesAuditor,
    FileReader,
    HashBudget,
    candidate_clusters,
    load_rows,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import mpeg_frames, write_flac
from beatneat.automation.duplicate_audit_memory import forget_audit_pages
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.identification import (
    DUPLICATE_COPIES_PROVIDER,
    TRANSACTION_ONLY_PROVIDERS,
)

RECORDING = "0a553e05-9642-4b58-9dbf-040d718ecc90"
OTHER_RECORDING = "1b553e05-9642-4b58-9dbf-040d718ecc91"


def _mp3(
    path: Path,
    *,
    title: str,
    artist: str = "The B-52's",
    album: str = "Cosmic Thing",
    track: int | None = None,
    kbps: int = 128,
    frames: int = 400,
    marker: bytes = b"AAAA",
) -> Path:
    """An MP3 of real Layer III frames: ``frames`` x 1152 samples at 44.1 kHz."""

    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=[album]))
    if track is not None:
        tags.add(TRCK(encoding=3, text=[str(track)]))
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=frames, kbps=kbps))
    audio[200 : 200 + len(marker)] = marker
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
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


def _scan(service: AutomationService, music: Path) -> None:
    service.scan(roots=[music])


def _audit(service: AutomationService, **options: Any) -> list[dict[str, Any]]:
    result = service.audit_duplicate_copies(
        statuses=["copies", "keep_separate", "unproven"], **options
    )
    return list(result["items"])


def _record_id(service: AutomationService, path: Path) -> int:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record.id


def _fingerprint(service: AutomationService, paths: list[Path], digest: str) -> None:
    with service.session_factory.begin() as session:
        fingerprint = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=10_000,
            fingerprint_payload="AQAD-synthetic",
            fingerprint_digest=digest,
            generated_at=datetime.now(UTC),
        )
        session.add(fingerprint)
        session.flush()
        for path in paths:
            model = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(path)
                )
            )
            assert model is not None
            model.current_fingerprint_id = fingerprint.id
            model.fingerprint_state = "ready"


def _recording(service: AutomationService, path: Path, recording_id: str) -> None:
    record_id = _record_id(service, path)
    with service.session_factory.begin() as session:
        session.add(
            IdentificationCandidateModel(
                id=str(uuid.uuid4()),
                inventory_record_id=record_id,
                provider="musicbrainz-deep-research",
                provider_recording_id=recording_id,
                title="t",
                artist="a",
                confidence_score=0.99,
                rank=1,
                status="applied",
                query_summary="synthetic",
                retrieved_at=datetime.now(UTC),
            )
        )


def _integrity(service: AutomationService, path: Path, state: str, code: str) -> None:
    with service.session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        assert model is not None
        model.audio_integrity_state = state
        model.audio_integrity_findings = json.dumps(
            [{"code": code, "severity": state, "summary": "synthetic finding"}]
        )
        model.audio_integrity_version = AUDIT_VERSION


def _copies(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in items if item["status"] == "copies"]


# -- the audit ------------------------------------------------------------------------------


def test_identical_files_in_one_folder_keep_the_standard_name(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    folder = music / "Main Library" / "B-52s" / "Cosmic Thing"
    kept = _mp3(folder / "Love Shack.mp3", title="Love Shack")
    shutil.copy2(kept, folder / "Love Shack-Copy(1).mp3")
    _scan(service, music)

    (group,) = _copies(_audit(service))

    assert group["proof_kind"] == "identical_file"
    assert group["folder_relation"] == "same_folder" and group["album_relation"] == "same_album"
    assert group["kept_path"] == str(kept)
    assert group["remove_paths"] == [str(folder / "Love Shack-Copy(1).mp3")]
    assert group["removable"] and group["bytes_freed"] == kept.stat().st_size
    assert "standard file name" in group["kept_because"]
    assert group["members"][0]["integrity_source"] == "checked_in_memory"


def test_a_target_collision_pair_keeps_the_name_the_template_renders(
    library: tuple[AutomationService, Path],
) -> None:
    """The artist-name unification refused such pairs (target_collision): two names one folder
    holds standardize to one name."""

    service, music = library
    service.update_settings({"naming_template": "{artist} - {title}.mp3"})
    folder = music / "Main Library" / "AC-DC" / "Back in Black"
    short = _mp3(folder / "01 Hells Bells.mp3", title="Hells Bells", artist="AC/DC")
    standard = folder / "01 AC-DC - Hells Bells.mp3"
    shutil.copy2(short, standard)
    _scan(service, music)

    (group,) = _copies(_audit(service))

    assert group["kept_path"] == str(standard)
    assert group["members"][0]["decided_by"] == "standard_name"
    assert group["members"][0]["rendered_name"] == "AC_DC - Hells Bells.mp3"
    assert group["members"][0]["standard_name"] == 3
    assert group["members"][1]["standard_name"] == 2


def test_identical_audio_across_folders_keeps_organized_then_other_then_ipod(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    ipod = _mp3(music / "Device Copies" / "iPod-1" / "Love Shack.mp3", title="Love Shack")
    other = _mp3(
        music / "Assorted" / "The B\u201052\u2019s - Love Shack.mp3",
        title="Love Shack",
        artist="The B\u201052\u2019s",
    )
    filed = _mp3(
        music / "Main Library" / "B-52s" / "Cosmic Thing" / "08 Love Shack.mp3",
        title="LOVE SHACK",
        artist="B-52's, The",
    )
    _scan(service, music)

    (group,) = _copies(_audit(service))

    assert group["proof_kind"] == "identical_audio"
    assert group["folder_relation"] == "cross_folder"
    assert [member["path"] for member in group["members"]] == [
        str(filed),
        str(other),
        str(ipod),
    ]
    assert group["members"][0]["decided_by"] == "location"
    assert group["members"][0]["audio_sha256"] == group["members"][2]["audio_sha256"]


def test_higher_bit_rate_outranks_the_location_by_fingerprint(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    low = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack", kbps=128)
    high = _mp3(
        music / "Device Copies" / "iPod-1" / "Love Shack.mp3",
        title="Love Shack",
        kbps=320,
        frames=400,
        marker=b"BBBB",
    )
    _scan(service, music)
    _fingerprint(service, [low, high], "f" * 64)

    (group,) = _copies(_audit(service))

    assert group["proof_kind"] == "same_fingerprint"
    assert group["kept_path"] == str(high)
    assert group["members"][0]["decided_by"] == "bitrate"


def test_versions_album_positions_and_durations_are_never_grouped(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    studio = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack")
    live = _mp3(
        music / "Assorted" / "Love Shack (Live).mp3", title="Love Shack (Live)", marker=b"LL"
    )
    edit = _mp3(music / "Other" / "Love Shack.mp3", title="Love Shack", frames=520, marker=b"EEEE")
    silent = [
        _mp3(
            music
            / "Main Library"
            / "Cracker"
            / "Kerosene Hat"
            / f"{number} Cracker - [Silence].mp3",
            title="[Silence]",
            artist="Cracker",
            album="Kerosene Hat",
            track=number,
            frames=150,
            marker=b"\x00",
        )
        for number in (13, 14)
    ]
    _scan(service, music)
    # The same fingerprint (the first 120 s) for the album cut and the longer edit; the same
    # reviewed recording for the studio and the live take; the silent tracks are one audio.
    _fingerprint(service, [studio, edit], "e" * 64)
    _recording(service, studio, RECORDING)
    _recording(service, live, RECORDING)

    items = _audit(service)

    assert _copies(items) == []
    reasons = {
        reason["code"]
        for item in items
        if item["status"] == "keep_separate"
        for reason in item["reasons"]
    }
    assert {"duration_differs", "version_differs", "different_album_tracks"} <= reasons
    separate = [item for item in items if item["status"] == "keep_separate"]
    silence = next(item for item in separate if "Cracker" in item["members"][0]["path"])
    assert {member["path"] for member in silence["members"]} == {str(path) for path in silent}


def test_same_recording_needs_names_duration_and_the_required_proof(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    first = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack", kbps=192)
    second = _mp3(
        music / "Device Copies" / "Love Shack.mp3",
        title="Love Shack",
        kbps=128,
        frames=440,
        marker=b"CCCC",
    )
    other = _mp3(
        music / "Assorted" / "Roam.mp3", title="Roam", frames=400, marker=b"DDDD", album="Other"
    )
    _scan(service, music)
    for path in (first, second):
        _recording(service, path, RECORDING)
    _recording(service, other, OTHER_RECORDING)

    # 0.8.36 part DQ: by default a recording id needs agreeing fingerprints too
    # (tests/unit/automation/test_v0836dq_duplicate_proof.py); recording_id is the 0.8.35 proof.
    service.update_settings({"duplicate_copies_recording_proof": "recording_id"})
    (group,) = _copies(_audit(service))
    assert group["proof_kind"] == "same_recording" and group["removable"]
    assert group["kept_path"] == str(first)

    service.update_settings({"duplicate_copies_required_proof": "fingerprint"})
    (group,) = _copies(_audit(service))
    assert not group["removable"] and group["not_removable"] == ["proof_below_required"]


def test_a_damaged_kept_copy_and_different_albums_are_not_removable(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    kept = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack", kbps=320)
    copy = _mp3(
        music / "Device Copies" / "Love Shack.mp3",
        title="Love Shack",
        album="Party Hits",
        kbps=128,
        marker=b"FFFF",
    )
    _scan(service, music)
    _fingerprint(service, [kept, copy], "d" * 64)

    # 0.8.0 (unreleased): the audit applies the album scope as the removal does
    # (kept_by_album_scope, with the albums and no remove_paths); "copies" is 0.7.99's report.
    (scoped,) = service.audit_duplicate_copies()["items"]
    assert scoped["status"] == "kept_by_album_scope" and scoped["removable"] is False
    assert scoped["remove_paths"] == [] and scoped["album_scope_paths"] == [str(copy)]
    assert {entry["album"] for entry in scoped["albums"]} == {"Cosmic Thing", "Party Hits"}
    service.update_settings({"duplicates_audit_album_scope": "copies"})
    (group,) = _copies(_audit(service))
    assert group["album_relation"] == "different_albums"
    assert group["not_removable"] == ["different_albums"]
    assert group["remove_paths"] == [str(copy)]

    # Basic also holds the group until the alternative to a damaged copy is measured.
    service.update_settings(
        {"duplicate_copies_album_scope": "any_album", "duplicate_copies_quality_model": "basic"}
    )
    _integrity(service, kept, "fail", "mpeg_frame_sync_lost")
    (group,) = _copies(_audit(service))
    assert group["kept_path"] == str(copy)
    assert group["not_removable"] == ["kept_copy_unmeasured"]


def test_hashing_is_bounded_and_a_page_reads_only_its_clusters(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    (music / "Device Copies").mkdir()
    for frames, name in ((400, "A"), (500, "B"), (600, "C")):
        source = _mp3(
            music / "Main Library" / f"{name}.mp3",
            title=name,
            frames=frames,
            marker=name.encode() * 4,
        )
        shutil.copy2(source, music / "Device Copies" / f"{name}.mp3")
    _scan(service, music)
    factory = service.session_factory
    settings = AuditSettings(
        location_priority=(str(music / "Main Library"), "*"), max_hashed_bytes=1
    )
    rows = load_rows(factory)
    clusters = candidate_clusters(rows, tolerance=settings.tolerance)
    auditor = DuplicateCopiesAuditor(factory, settings, budget=HashBudget(1))
    items = [item for cluster in clusters for item in auditor.audit_cluster(cluster)]

    assert {item.status for item in items} == {"unproven"}
    assert {reason["code"] for item in items for reason in item.reasons} == {
        "hash_budget_exhausted"
    }
    page = service.audit_duplicate_copies(limit=1)
    assert page["scanned"] == 1 and page["next_offset"] == 1 and page["clusters_total"] == 3
    assert page["hashing"]["files_hashed"] == 2


def test_report_streams_every_group_and_the_summary(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    source = _mp3(music / "Main Library" / "Love Shack.mp3", title="Love Shack")
    shutil.copy2(source, music / "Main Library" / "Love Shack - Copy.mp3")
    _scan(service, music)

    result = service.audit_duplicate_copies(report=True)

    report = Path(result["report"]["path"])
    lines = [json.loads(line) for line in report.read_text(encoding="utf-8").splitlines()]
    assert [line["kind"] for line in lines] == ["header", "group", "summary"]
    assert lines[1]["proof_kind"] == "identical_file"
    assert result["summary"]["copies_by_proof"]["identical_file"] == 1
    assert result["summary"]["removable_files"] == 1
    assert result["summary_scope"] == "library" and result["read_only"] is True


def test_a_file_reader_hashes_the_file_and_its_payload_in_one_read(tmp_path: Path) -> None:
    path = _mp3(tmp_path / "x.mp3", title="X")
    reader = FileReader()
    span = reader.mpeg_span(str(path))
    whole, part = reader.hash_file(str(path), span)
    data = path.read_bytes()
    import hashlib

    assert whole == hashlib.sha256(data).hexdigest()
    assert part == hashlib.sha256(data[span[0] : span[1]]).hexdigest()


# -- the removal ------------------------------------------------------------------------------


def _network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every path is a network path: removals go to verified managed recovery."""

    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )
    monkeypatch.setattr("beatneat.automation.service.is_network_path", lambda _path: True)


def test_removal_counts_only_proposals_on_copies_that_leave(library):
    from tests.integration.test_file_projection import _candidate

    from beatneat.db.review_repository import IdentificationReviewRepository

    service, music = library
    kept = _mp3(music / "Main Library" / "Song.mp3", title="Song")
    copy = music / "Device Copies" / "Song.mp3"
    copy.parent.mkdir()
    shutil.copy2(kept, copy)
    _scan(service, music)
    service.update_settings({"local_removal_destination": "managed_recovery"})
    paths = [kept, copy]
    before = service.preview_duplicate_copies_removal(paths=paths)
    with service.session_factory.begin() as session:
        for path in paths:
            IdentificationReviewRepository(session).replace_candidates(path, (_candidate(),))
    plan = service.preview_duplicate_copies_removal(paths=paths)
    assert plan["files_removed"] == 1
    assert plan["proposals_removed"] == 1
    assert before["confirmation_id"] != plan["confirmation_id"]
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=plan["confirmation_id"]
    )
    assert result["proposals_removed"] == 1
    assert service.restore_duplicate_copies(result["run_id"])["restored_count"] == 1
    with service.session_factory() as session:
        assert all(IdentificationReviewRepository(session).get_queue_item(path) for path in paths)


def test_removal_preview_binds_each_destination_and_counts_only_recovery_writes(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    kept = _mp3(music / "Main Library" / "Song.mp3", title="Song")
    local = music / "Local Copy" / "Song.mp3"
    network = music / "Remote Copy" / "Song.mp3"
    for copy in (local, network):
        copy.parent.mkdir()
        shutil.copy2(kept, copy)
    _scan(service, music)
    service.update_settings(
        {
            "local_removal_destination": "windows_recycle_bin",
            "recovery_limit_mode": "file_count",
            "recovery_max_file_count": 1,
            "recovery_usage_check": "walk_every_check",
        }
    )
    remote_paths = {network}
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path",
        lambda path: path in remote_paths,
    )
    monkeypatch.setattr(
        "beatneat.automation.service.is_network_path", lambda path: path in remote_paths
    )
    recycled: list[str] = []

    def recycle(raw: str) -> None:
        bin_dir = music.parent / "$Recycle.Bin"
        bin_dir.mkdir()
        Path(raw).rename(bin_dir / "song.mp3")
        recycled.append(raw)

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", recycle)
    paths = [kept, local, network]

    plan = service.preview_duplicate_copies_removal(paths=paths)

    assert plan["removal_destinations"] == {
        str(local): "windows_recycle_bin",
        str(network): "managed_recovery",
    }
    assert plan["recovery_need"] == {"files": 1, "bytes": network.stat().st_size}
    assert plan["recovery_capacity"]["planned_file_count"] == 1
    assert plan["recovery_capacity"]["allowed"] is True

    remote_paths.clear()
    remote_paths.add(local)
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_duplicate_copies_removal(
            paths=paths, confirmation_id=plan["confirmation_id"]
        )
    assert not recycled
    assert all(path.is_file() for path in paths)

    remote_paths.clear()
    remote_paths.add(network)
    backup = Path(service.get_settings()["backup_directory"])
    backup.mkdir(exist_ok=True)
    used_space = backup / "synthetic-backup.mp3"
    used_space.write_bytes(b"a recovery file arrived after the preview")
    with pytest.raises(ValueError, match="limit"):
        service.execute_duplicate_copies_removal(
            paths=paths, confirmation_id=plan["confirmation_id"]
        )
    assert not recycled
    assert all(path.is_file() for path in paths)

    used_space.unlink()
    completed = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=plan["confirmation_id"]
    )
    assert completed["status"] == "completed"
    assert {entry["path"]: entry["destination"] for entry in completed["groups"][0]["removed"]} == (
        plan["removal_destinations"]
    )
    assert recycled == [str(local)]
    assert kept.is_file()


@pytest.mark.parametrize("choice", ["use_recovery", "leave_playlists"])
def test_duplicate_removal_binds_explicit_playlist_choice(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    service, music = library
    kept = _mp3(music / "Main Library" / "Song.mp3", title="Song")
    source = music / "Device Copies" / "Song.mp3"
    source.parent.mkdir()
    shutil.copy2(kept, source)
    _scan(service, music)
    service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: False
    )
    recycled: list[str] = []

    def recycle(raw: str) -> None:
        bin_dir = music.parent / "$Recycle.Bin"
        bin_dir.mkdir()
        Path(raw).rename(bin_dir / "song.mp3")
        recycled.append(raw)

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", recycle)
    playlist = music / "Review.m3u"
    header = b"#EXTM3U\r\n"
    original = header + str(source).encode() + b"\r\n"
    playlist.write_bytes(original)
    args = {"paths": [str(kept), str(source)]}
    planned_batch = service.preview_duplicate_copies_batches(paths=[kept, source])
    assert not planned_batch["batches"]
    assert "would affect local playlists" in str(planned_batch["oversized"])
    preview = service.invoke("library.duplicates.remove.preview", args)
    assert preview["playlist_choice_required"] and preview["confirmation_id"] is None
    chosen_args = {**args, "playlist_removal_choice": choice}
    plan = service.invoke("library.duplicates.remove.preview", chosen_args)
    assert bool(plan["playlist_edits"]) is (choice == "use_recovery")
    if choice == "use_recovery":
        assert plan["playlist_edits"][0]["entries"][0]["after"] == str(kept)
    other_choice = "leave_playlists" if choice == "use_recovery" else "use_recovery"
    with pytest.raises(ValueError, match=r"confirmation|preview"):
        service.invoke(
            "library.duplicates.remove.execute",
            {
                **args,
                "playlist_removal_choice": other_choice,
                "confirmation_id": plan["confirmation_id"],
            },
        )
    assert source.is_file() and not recycled
    result = service.invoke(
        "library.duplicates.remove.execute",
        {**chosen_args, "confirmation_id": plan["confirmation_id"]},
    )
    assert result["status"] == "completed"
    assert kept.is_file() and not source.exists()
    if choice == "use_recovery":
        assert playlist.read_bytes() == header + str(kept).encode() + b"\r\n" and not recycled
        restore = service.preview_recovery_restore(run_ids=[result["run_id"]])
        service.execute_recovery_restore(
            run_ids=[result["run_id"]], confirmation_id=restore["confirmation_id"]
        )
        assert source.is_file() and playlist.read_bytes() == original
    else:
        assert playlist.read_bytes() == original and recycled == [str(source)]


def test_duplicate_undo_restores_shared_playlist_in_reverse_order(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    kept = _mp3(music / "Main Library" / "Longer album folder" / "Song.mp3", title="Song")
    removed = [music / folder / "Song.mp3" for folder in ("Device Copies", "Another copy")]
    for source in removed:
        source.parent.mkdir()
        shutil.copy2(kept, source)
    _scan(service, music)
    service.update_settings({"local_removal_destination": "managed_recovery"})
    playlist = music / "Review.m3u8"
    header = b"#EXTM3U\r\nKeep/Other.mp3\r\n"
    original = header + b"".join(str(source).encode() + b"\r\n" for source in removed)
    playlist.write_bytes(original)
    paths = [kept, *removed]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    audio_bytes = sum(source.stat().st_size for source in removed)
    growth = max(len(str(kept).encode()) - len(str(source).encode()) for source in removed)
    assert growth > 0
    assert plan["recovery_need"]["bytes"] >= audio_bytes + 2 * len(original) + growth
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=plan["confirmation_id"]
    )
    assert result["files_removed"] == 2
    assert playlist.read_bytes() == header + (str(kept).encode() + b"\r\n") * 2
    restore = service.restore_duplicate_copies(result["run_id"])
    assert restore["restored_count"] == 2
    assert all(source.is_file() for source in removed)
    assert playlist.read_bytes() == original


def test_duplicate_playlist_recovery_requires_the_reviewed_retained_audio(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import removal_playlists
    from beatneat.application.transaction_recovery import recover_media_transactions

    service, music = library
    kept = _mp3(music / "Main Library" / "Song.mp3", title="Song")
    source = music / "Device Copies" / "Song.mp3"
    source.parent.mkdir()
    shutil.copy2(kept, source)
    _scan(service, music)
    service.update_settings({"local_removal_destination": "managed_recovery"})
    playlist = music / "Review.m3u8"
    original = f"#EXTM3U\r\n{source.relative_to(music)}\r\n".encode()
    expected = f"#EXTM3U\r\n{kept.relative_to(music)}\r\n".encode()
    playlist.write_bytes(original)
    audio = kept.read_bytes()
    paths = [kept, source]
    plan = service.preview_duplicate_copies_removal(paths=paths)

    class PowerLoss(BaseException):
        pass

    def interrupt(*_args: object) -> None:
        raise PowerLoss

    with monkeypatch.context() as scoped:
        scoped.setattr(removal_playlists, "publish_removal_playlists", interrupt)
        with pytest.raises(PowerLoss):
            service.execute_duplicate_copies_removal(
                paths=paths, confirmation_id=plan["confirmation_id"]
            )
    assert not source.exists() and playlist.read_bytes() == original
    store = DuplicateRecoveryEventStore(service.session_factory)
    (pending,) = store.pending_playlist_changes()
    with kept.open("ab") as stream:
        stream.write(b"unreviewed payload")
    recover_media_transactions(service.session_factory)
    assert store.pending_playlist_changes() == (pending,)
    assert playlist.read_bytes() == original and not source.exists()

    kept.write_bytes(audio)
    recover_media_transactions(service.session_factory)
    assert playlist.read_bytes() == expected
    assert not store.pending_playlist_changes()
    terminal = store.load_operation(pending.operation_id)[-1]
    details = terminal.payload["details"]
    assert isinstance(details, dict)
    with pytest.raises(IntegrityError, match="exact authority"):
        store.append(
            operation_id=uuid.uuid4().hex,
            transaction_kind="duplicate_restore",
            event_type="STARTED",
            source_path=source,
            message="Forged retained audio proof",
            details={
                **details,
                "parent_operation_id": pending.operation_id,
                "playlist_successor": {**details["playlist_successor"], "audio_sha256": "f" * 64},
            },
        )
    service.restore_duplicate(pending.operation_id)
    assert playlist.read_bytes() == original and source.read_bytes() == audio


@pytest.mark.parametrize("network", [False, True])
def test_removal_carries_reviewed_metadata_removes_the_copy_and_restore_returns_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, network: bool
) -> None:
    original_writer = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        # The seed's tags over real Layer III frames, so a scan reads a duration and bit rate.
        original_writer(path)
        tags = ID3(path)
        path.unlink()
        tags.save(path, v2_version=3)
        with path.open("ab") as stream:
            stream.write(mpeg_frames(layer=3, frames=400, kbps=128))

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-duplicates")
    service = AutomationService.open(seeded.app_paths)
    try:
        filed = seeded.media_directory / "Main Library" / seeded.source_path.name
        filed.parent.mkdir()
        shutil.copy2(seeded.source_path, filed)
        service.update_settings(
            {
                "backup_strategy": "full_file",
                "local_removal_destination": "windows_recycle_bin",
                "duplicate_copies_location_priority": [
                    str(seeded.media_directory / "Main Library"),
                    "*",
                ],
            }
        )
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        written = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        )
        reviewed = Path(str(written.get("target_path") or seeded.source_path))
        service.scan(selected_files=[filed, reviewed])
        reviewed_title = inspect_media(reviewed).metadata.title
        assert reviewed_title != inspect_media(filed).metadata.title

        (group,) = _copies(_audit(service))
        assert group["proof_kind"] == "identical_audio"
        assert group["kept_path"] == str(filed)
        assert group["carry"]["kind"] == "written" and group["carry"]["source_path"] == str(
            reviewed
        )
        kept_member = group["members"][0]
        removed_member = group["members"][1]
        assert kept_member["tag_status"] == "none" and removed_member["tag_status"] == "written"

        bin_path = tmp_path / "$Recycle.Bin"
        if network:
            _network(monkeypatch)
        else:
            bin_path.mkdir()

            def send_to_bin(raw: str) -> None:
                Path(raw).rename(bin_path / str(len(list(bin_path.iterdir()))))

            monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", send_to_bin)
            monkeypatch.setattr("beatneat.application.companion_removal.send2trash", send_to_bin)
        paths = [filed, reviewed]
        original_check = service.preview_duplicate_copies_removal(paths=paths)["confirmation_id"]
        companion = reviewed.with_suffix(".lrc")
        companion.write_bytes(b"[00:00.00]Synthetic lyrics")
        plan = service.preview_duplicate_copies_removal(paths=paths)
        assert plan["group_count"] == 1 and plan["carry_count"] == 1
        assert plan["files_removed"] == 1 and plan["confirmation_id"]
        assert plan["confirmation_id"] != original_check
        members = plan["groups"][0]["members"]
        removed_member = next(member for member in members if member["path"] == str(reviewed))
        assert removed_member["companion_paths"] == [str(companion)]
        late_image = reviewed.with_suffix(".png")
        late_image.write_bytes(b"synthetic image")
        with pytest.raises(ValueError, match="changed since the preview"):
            service.execute_duplicate_copies_removal(
                paths=paths, confirmation_id=str(plan["confirmation_id"])
            )
        assert reviewed.is_file() and companion.is_file() and late_image.is_file()
        plan = service.preview_duplicate_copies_removal(paths=paths)
        result = service.execute_duplicate_copies_removal(
            paths=paths, confirmation_id=str(plan["confirmation_id"])
        )

        assert result["status"] == "completed", result
        assert result["files_removed"] == 1 and result["metadata_carry"]["file_count"] == 1
        (outcome,) = result["groups"]
        assert outcome["kept_path"] == str(filed) and outcome["carry_operation_id"]
        (removed,) = outcome["removed"]
        assert removed["companion_paths"] == [str(companion), str(late_image)]
        assert [entry["path"] for entry in result["companion_completed"]] == [
            str(companion),
            str(late_image),
        ]
        assert not companion.exists() and not late_image.exists()
        if network:
            assert removed["destination"] == "managed_recovery"
            assert Path(removed["recovery_path"]).is_file()
        else:
            assert removed["destination"] == "windows_recycle_bin"
            assert len(list(bin_path.iterdir())) == 3
        assert not reviewed.exists()
        assert inspect_media(filed).metadata.title == reviewed_title
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(reviewed)
            decision = session.scalar(
                select(ReviewDecisionModel).where(
                    ReviewDecisionModel.provider == DUPLICATE_COPIES_PROVIDER
                )
            )
        assert record is not None and record.status == "unavailable"
        assert decision is not None and decision.path == str(filed)
        assert DUPLICATE_COPIES_PROVIDER in TRANSACTION_ONLY_PROVIDERS
        events = DuplicateRecoveryEventStore(service.session_factory).load_operation(
            str(removed["operation_id"])
        )
        details = events[-1].payload["details"]
        assert isinstance(details, dict)
        assert details["duplicate_run_id"] == result["run_id"]
        assert details["duplicate_group_id"] == group["group_id"]
        assert details["duplicate_kept_path"] == str(filed)
        assert details["duplicate_removed_song"][0]
        assert details["duplicate_kept_song"][0]

        restored = service.restore_duplicate_copies(str(result["run_id"]))

        if network:
            assert restored["restored_count"] == 3 and reviewed.is_file()
        else:
            assert restored["restored_count"] == 2 and not reviewed.exists()
            assert [entry["path"] for entry in restored["recycle_bin"]] == [str(reviewed)]
        assert companion.read_bytes() == b"[00:00.00]Synthetic lyrics"
        assert late_image.read_bytes() == b"synthetic image"
        (undo,) = restored["metadata_carry_undo"]
        assert undo["status"] == "undone", undo
        assert inspect_media(filed).metadata.title != reviewed_title
        with pytest.raises(ValueError, match="run_id"):
            service.restore_duplicate_copies("not-a-run")
    finally:
        service.close()


def test_any_change_since_the_audit_refuses_and_the_carry_setting_off_skips_it(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    kept = _mp3(music / "Main Library" / "Love Shack.mp3", title="Love Shack")
    copy = music / "Main Library" / "Love Shack-Copy(1).mp3"
    shutil.copy2(kept, copy)
    _scan(service, music)
    _network(monkeypatch)
    plan = service.preview_duplicate_copies_removal(paths=[kept, copy])
    assert plan["group_count"] == 1 and plan["carry_count"] == 0

    with copy.open("ab") as stream:
        stream.write(b"\x00")
    changed = service.preview_duplicate_copies_removal(paths=[kept, copy])
    assert changed["group_count"] == 0 and changed["confirmation_id"] is None
    with pytest.raises(ValueError):
        service.execute_duplicate_copies_removal(
            paths=[kept, copy], confirmation_id=str(plan["confirmation_id"])
        )
    assert copy.is_file()


def test_group_ids_select_and_a_vanished_group_is_named(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    first = _mp3(music / "Main Library" / "A.mp3", title="A", marker=b"AAAA")
    shutil.copy2(first, music / "Main Library" / "A-Copy(1).mp3")
    second = _mp3(music / "Main Library" / "B.mp3", title="B", marker=b"BBBB")
    shutil.copy2(second, music / "Main Library" / "B-Copy(1).mp3")
    _scan(service, music)
    _network(monkeypatch)
    groups = _copies(_audit(service))
    assert len(groups) == 2
    paths = [Path(member["path"]) for group in groups for member in group["members"]]

    plan = service.preview_duplicate_copies_removal(
        paths=paths, group_ids=[groups[0]["group_id"], "dup-00000000000000000000"]
    )

    assert [group["group_id"] for group in plan["groups"]] == [groups[0]["group_id"]]
    assert plan["not_selected"][0]["group_id"] == groups[1]["group_id"]
    assert plan["missing_group_ids"] == ["dup-00000000000000000000"]
    with pytest.raises(ValueError, match="2-1024"):
        service.preview_duplicate_copies_removal(paths=[first])


def test_plex_playlists_the_carry_cannot_follow_refuse_and_the_rest_carry(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0745_plex_playlist_carry import FakePlex, Mapper

    from beatneat.application.plex_integration import PlexClient

    service, music = library
    kept = _mp3(music / "Main Library" / "Love Shack.mp3", title="Love Shack")
    copy = music / "Device Copies" / "Love Shack.mp3"
    copy.parent.mkdir()
    shutil.copy2(kept, copy)
    _scan(service, music)
    plex = FakePlex()
    plex.add_track("100", "/music/Main Library/Love Shack.mp3")
    plex.add_track("200", "/music/Device Copies/Love Shack.mp3")
    plex.add_track("p", "/music/p.mp3")
    plex.add_playlist("9", "Party", ["p", "200"])
    client = PlexClient("http://127.0.0.1:32400", transport=plex)

    def configured(**_kwargs: object) -> tuple[UserSettings, PlexClient, Mapper]:
        return service._settings(), client, Mapper(music)

    monkeypatch.setattr(service, "_configured_plex", configured)
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash", lambda raw: Path(raw).unlink()
    )
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_playlist_carry": False,
            "local_removal_destination": "windows_recycle_bin",
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
        }
    )

    refused = service.preview_duplicate_copies_removal(paths=[kept, copy])
    assert refused["group_count"] == 0
    assert refused["refused"][0]["refused"][0]["code"] == "playlist_carry_off"
    assert refused["refused"][0]["playlists"] == {str(copy): ["Party"]}

    plex.unavailable = True
    service.update_settings({"plex_playlist_carry": True})
    unreadable = service.preview_duplicate_copies_removal(paths=[kept, copy])
    assert unreadable["refused_by_reason"] == {"playlists_unreadable": 1}

    plex.unavailable = False
    plan = service.preview_duplicate_copies_removal(paths=[kept, copy], synchronize_plex=False)
    assert plan["group_count"] == 1 and plan["playlists"]["removed_copies_in_playlists"] == 1
    result = service.execute_duplicate_copies_removal(
        paths=[kept, copy], confirmation_id=str(plan["confirmation_id"]), synchronize_plex=False
    )

    assert result["files_removed"] == 1 and result["plex_sync"] is None
    assert result["playlist_carry"]["carried_count"] == 1
    assert plex.keys("9") == ["p", "100"]
    (outcome,) = result["groups"]
    assert outcome["removed"][0]["destination"] == "windows_recycle_bin"
    restore = service.restore_duplicate_copies(str(result["run_id"]))
    assert restore["restored_count"] == 0 and len(restore["recycle_bin"]) == 1


def test_the_kept_copies_are_synchronized_with_plex_and_a_failure_names_the_retry(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.plex_integration import PlexUnavailableError

    service, music = library
    folder = music / "Main Library"
    calls: list[dict[str, Any]] = []

    def sync_preview(paths: list[Path], **options: Any) -> dict[str, Any]:
        calls.append({"paths": paths, **options})
        return {"confirmation_id": "sync"}

    def sync_execute(paths: list[Path], **options: Any) -> dict[str, Any]:
        calls.append({"paths": paths, **options})
        return {"operation_id": "op", "status": "completed", "targeted_scan_count": 1}

    monkeypatch.setattr(service, "preview_plex_sync", sync_preview)
    monkeypatch.setattr(service, "execute_plex_sync", sync_execute)
    monkeypatch.setattr(
        service._plex_playlists().__class__,
        "memberships",
        lambda _self, _paths: {},
    )
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), None, None)
    )
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash", lambda raw: Path(raw).unlink()
    )
    service.update_settings({"plex_enabled": True})
    for name in ("A", "B"):
        source = _mp3(folder / f"{name}.mp3", title=name, marker=name.encode() * 4)
        shutil.copy2(source, folder / f"{name} (2).mp3")
    _scan(service, music)
    paths = [folder / "A.mp3", folder / "A (2).mp3"]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )

    assert result["plex_sync"]["status"] == "completed"
    assert calls[0]["paths"] == [folder / "A.mp3"] and calls[0]["scan_required"] is True
    assert calls[0]["scan_roots"] == [folder]

    def unavailable(paths: list[Path], **options: Any) -> dict[str, Any]:
        raise PlexUnavailableError("Plex did not answer.", cause="timeout", attempts=3)

    monkeypatch.setattr(service, "preview_plex_sync", unavailable)
    paths = [folder / "B.mp3", folder / "B (2).mp3"]
    plan = service.preview_duplicate_copies_removal(paths=paths)
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )

    assert result["files_removed"] == 1 and result["plex_sync"]["status"] == "unavailable"
    assert result["plex_sync"]["retry"]["operation"] == "plex.sync.preview"
    assert result["plex_sync"]["retry"]["arguments"]["paths"] == [str(folder / "B.mp3")]


def _flac(path: Path, *, album: str = "Cosmic Thing", genre: str = "Rock") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    return write_flac(
        path,
        comments={"TITLE": "Love Shack", "ARTIST": "The B-52's", "ALBUM": album, "GENRE": genre},
        seconds=10.45,
        sample_rate=44_100,
        channels=2,
    )


def test_every_format_kept_has_no_removal_confirmation(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    filed = _flac(music / "Archive" / "Harbor.flac")
    mp3 = _mp3(music / "Travel" / "Harbor.mp3", title="Harbor", kbps=320)
    _scan(service, music)
    _fingerprint(service, [filed, mp3], "a" * 64)
    (group,) = _copies(_audit(service))
    assert group["remove_paths"] == []
    plan = service.preview_duplicate_copies_removal(paths=[filed, mp3])
    assert plan["confirmation_id"] is None
    assert not group["removable"]


def test_lossless_copies_are_identical_audio_and_outrank_an_mp3(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    filed = _flac(music / "Main Library" / "B-52s" / "Love Shack.flac")
    ipod = _flac(music / "Device Copies" / "iPod-1" / "Love Shack.flac", genre="Pop/Rock and more")
    mp3 = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack", kbps=320)
    _scan(service, music)
    _fingerprint(service, [filed, mp3], "a" * 64)

    (group,) = _copies(_audit(service))

    assert group["proof_kind"] == "same_fingerprint"
    assert [member["path"] for member in group["members"]] == [
        str(filed),
        str(ipod),
        str(mp3),
    ]
    assert group["members"][0]["lossless"] and group["members"][0]["decided_by"] == "location"
    # 0.7.85 (one copy per format class): the best lossy copy is kept beside the best
    # lossless one (duplicate_copies_keep_per_format_class = per_format_class).
    assert group["members"][2]["kept"] and group["members"][2]["decided_by"] == "format_class"
    assert group["kept_paths"] == [str(filed), str(mp3)]
    assert group["remove_paths"] == [str(ipod)]
    kinds = {proof["kind"] for proof in group["proofs"]}
    assert {"identical_audio", "same_fingerprint"} <= kinds
    # The 0.7.61-0.7.84 rule keeps one copy: the MP3 loses to the lossless copies.
    service.update_settings({"duplicate_copies_keep_per_format_class": "single_best"})
    (group,) = _copies(_audit(service))
    assert group["members"][2]["decided_by"] == "lossless" and not group["members"][2]["kept"]
    assert group["kept_paths"] == [str(filed)]


def test_verified_tags_are_carried_and_another_version_refuses_the_carry(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.release_policy import VERIFIED_AS_IS_REASON

    service, music = library
    kept = _mp3(music / "Main Library" / "B-52s" / "Love Shack.mp3", title="Love Shack")
    verified = _mp3(
        music / "Device Copies" / "Love Shack.mp3", title="Love Shack", album="Cosmic Thing"
    )
    tags = ID3(verified)
    tags.add(TRCK(encoding=3, text=["8/10"]))
    tags.save(verified, v2_version=3)
    _scan(service, music)
    record_id = _record_id(service, verified)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, record_id)
        assert model is not None
        model.review_state = "rejected"
        session.add(
            ReviewDecisionModel(
                id=str(uuid.uuid4()),
                batch_id=str(uuid.uuid4()),
                inventory_record_id=record_id,
                candidate_id="verified",
                path=str(verified),
                decision="kept_unresolved",
                reason=VERIFIED_AS_IS_REASON + ": the folder names the album.",
                provider="musicbrainz-deep-research",
                proposed_title="Love Shack",
                proposed_artist="The B-52's",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
                origin="manual",
            )
        )

    (group,) = _copies(_audit(service))
    assert group["kept_path"] == str(kept)
    assert group["members"][1]["tag_status"] == "verified"
    assert group["carry"]["kind"] == "verified"
    assert group["carry"]["changes"] == [
        {"field": "track_number", "from": None, "to": 8},
        {"field": "track_total", "from": None, "to": 10},
    ]
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash", lambda raw: Path(raw).unlink()
    )
    plan = service.preview_duplicate_copies_removal(paths=[kept, verified])
    assert plan["carry_count"] == 1, plan["refused"]
    result = service.execute_duplicate_copies_removal(
        paths=[kept, verified], confirmation_id=str(plan["confirmation_id"])
    )
    assert result["status"] == "completed" and not verified.exists()
    assert inspect_media(kept).metadata.track_number == 8

    # The same verified copy titled as another version is never carried.
    live = _mp3(music / "Device Copies" / "Live" / "Roam.mp3", title="Roam (Live)", marker=b"RRRR")
    studio = _mp3(music / "Main Library" / "Roam.mp3", title="Roam", marker=b"RRRR")
    _scan(service, music)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, _record_id(service, live))
        assert model is not None
        model.review_state = "rejected"
        session.add(
            ReviewDecisionModel(
                id=str(uuid.uuid4()),
                batch_id=str(uuid.uuid4()),
                inventory_record_id=model.id,
                candidate_id="verified",
                path=str(live),
                decision="kept_unresolved",
                reason=VERIFIED_AS_IS_REASON,
                provider="musicbrainz-deep-research",
                proposed_title="Roam (Live)",
                proposed_artist="The B-52's",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
                origin="manual",
            )
        )
    roam = next(group for group in _copies(_audit(service)) if str(studio) in group["kept_path"])
    assert roam["carry"]["refused"] == "carry_version_differs"
    assert roam["not_removable"] == ["carry_version_differs"]
    service.update_settings({"duplicate_copies_carry_metadata": False})
    roam = next(group for group in _copies(_audit(service)) if str(studio) in group["kept_path"])
    assert roam["removable"] and roam["carry"]["enabled"] is False


def test_refusals_unknown_files_failures_and_the_restore_of_a_missing_recovery(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import duplicate_copies as engine

    service, music = library
    kept = _mp3(music / "Main Library" / "A.mp3", title="A")
    copy = music / "Main Library" / "A-Copy(1).mp3"
    shutil.copy2(kept, copy)
    _scan(service, music)
    plan = service.preview_duplicate_copies_removal(
        paths=[kept, copy, music / "Main Library" / "not-scanned.mp3"]
    )
    assert plan["refused_files"][0]["reason"] == "not_current_inventory"
    assert plan["group_count"] == 1
    with pytest.raises(ValueError, match="distinct"):
        service.preview_duplicate_copies_removal(paths=[kept, kept])
    with pytest.raises(ValueError, match="statuses"):
        service.audit_duplicate_copies(statuses=["everything"])
    with pytest.raises(ValueError, match="page"):
        service.audit_duplicate_copies(limit=0)

    # One cluster's surprise is that cluster's item, never the end of the audit.
    def broken(self: object, members: object) -> object:
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(engine.DuplicateCopiesAuditor, "_edges", broken)
    forget_audit_pages()  # 0.8.15: changed code, compared again
    (item,) = _audit(service)
    assert item["status"] == "unproven" and item["reasons"][0]["code"] == "audit_failed"
    monkeypatch.undo()
    monkeypatch.setattr(engine, "MAX_CLUSTER_MEMBERS", 1)
    forget_audit_pages()
    (item,) = _audit(service)
    assert item["reasons"][0]["code"] == "too_many_candidates"
    monkeypatch.undo()

    # A managed-recovery copy that vanished is reported, and nothing else is touched.
    _network(monkeypatch)
    service.update_settings({"backup_strategy": "database_history"})
    plan = service.preview_duplicate_copies_removal(paths=[kept, copy])
    result = service.execute_duplicate_copies_removal(
        paths=[kept, copy], confirmation_id=str(plan["confirmation_id"])
    )
    (removed,) = result["groups"][0]["removed"]
    Path(removed["recovery_path"]).unlink()
    restored = service.restore_duplicate_copies(str(result["run_id"]))
    assert restored["restored_count"] == 0 and len(restored["failed"]) == 1
    with pytest.raises(ValueError, match="No removal"):
        service.restore_duplicate_copies("0" * 32)


def test_a_failed_carry_removes_nothing_and_a_changed_file_is_refused(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.release_policy import VERIFIED_AS_IS_REASON
    from beatneat.automation import isolated_writes

    service, music = library
    kept = _mp3(music / "Main Library" / "Love Shack.mp3", title="Love Shack", album="Cosmic Thing")
    verified = _mp3(
        music / "Device Copies" / "Love Shack.mp3", title="Love Shack", album="Cosmic Thing"
    )
    tags = ID3(verified)
    tags.add(TRCK(encoding=3, text=["8"]))
    tags.save(verified, v2_version=3)
    _scan(service, music)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, _record_id(service, verified))
        assert model is not None
        model.review_state = "rejected"
        session.add(
            ReviewDecisionModel(
                id=str(uuid.uuid4()),
                batch_id=str(uuid.uuid4()),
                inventory_record_id=model.id,
                candidate_id="verified",
                path=str(verified),
                decision="kept_unresolved",
                reason=VERIFIED_AS_IS_REASON,
                provider="musicbrainz-deep-research",
                proposed_title="Love Shack",
                proposed_artist="The B-52's",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
                origin="manual",
            )
        )
    plan = service.preview_duplicate_copies_removal(paths=[kept, verified])
    assert plan["carry_count"] == 1

    def nothing_written(self: object, *_args: object, **_kwargs: object) -> object:
        return isolated_writes.WriteOutcome(
            stop={"reason": "write_stopped", "message": "synthetic", "recovery_required": False}
        )

    monkeypatch.setattr(isolated_writes.IsolatedMetadataWriter, "write_isolating", nothing_written)
    result = service.execute_duplicate_copies_removal(
        paths=[kept, verified], confirmation_id=str(plan["confirmation_id"])
    )

    (outcome,) = result["groups"]
    assert outcome["status"] == "carry_failed" and result["files_removed"] == 0
    assert result["status"] == "failed" and verified.is_file() and kept.is_file()

    # Touched after the scan (same bytes, another modification time): refused.
    stat = verified.stat()
    os.utime(verified, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    changed = service.preview_duplicate_copies_removal(paths=[kept, verified])
    assert changed["refused_by_reason"] == {"changed_since_scan": 1}
    assert changed["refused"][0]["refusal_detail"]["changed"] == [str(verified)]


def test_a_kept_copy_outside_the_plex_mapping_refuses_a_playlisted_copy(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0745_plex_playlist_carry import FakePlex

    from beatneat.application.plex_integration import PlexClient, PlexIntegrationError

    service, music = library
    kept = _mp3(music / "Main Library" / "Love Shack.mp3", title="Love Shack")
    copy = music / "Device Copies" / "Love Shack.mp3"
    copy.parent.mkdir()
    shutil.copy2(kept, copy)
    _scan(service, music)
    plex = FakePlex()
    plex.add_track("200", "/music/Device Copies/Love Shack.mp3")
    plex.add_playlist("9", "Party", ["200"])

    class IpodOnlyMapper:
        def to_plex(self, source: Path | str) -> str:
            relative = Path(source).relative_to(music)
            if relative.parts[0] != "Device Copies":
                raise PlexIntegrationError("Outside the Plex mapping.")
            return "/music/" + "/".join(relative.parts)

    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service,
        "_configured_plex",
        lambda **_kwargs: (service._settings(), client, IpodOnlyMapper()),
    )
    service.update_settings({"plex_enabled": True})

    plan = service.preview_duplicate_copies_removal(paths=[kept, copy])

    assert plan["group_count"] == 0
    assert plan["refused_by_reason"] == {"kept_copy_outside_plex": 1}


def test_the_carry_decision_records_only_a_valid_duplicate_carry(tmp_path: Path) -> None:
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.db.duplicate_copies_repository import (
        duplicate_carry_decision_ids,
        record_duplicate_carry_decision,
    )

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        path = _mp3(tmp_path / "Music" / "A.mp3", title="A")
        service.scan(selected_files=[path])
        values = ManagedID3Values(
            title="A",
            artist="B",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        )
        batch = str(uuid.uuid4())
        with service.session_factory.begin() as session:
            with pytest.raises(ValueError, match="is not in the Library"):
                record_duplicate_carry_decision(
                    session, path=tmp_path / "missing.mp3", values=values, batch_id=batch
                )
            with pytest.raises(ValueError, match="starts with"):
                record_duplicate_carry_decision(
                    session, path=path, values=values, batch_id=batch, candidate_id="x:1"
                )
            recorded = record_duplicate_carry_decision(
                session, path=path, values=values, batch_id=batch, recording_id=RECORDING
            )
            assert duplicate_carry_decision_ids(session, [recorded.decision_id, "other"]) == {
                recorded.decision_id
            }
            assert duplicate_carry_decision_ids(session, []) == set()
    finally:
        service.close()


# -- every interface --------------------------------------------------------------------------


@pytest.mark.allow_loopback
def test_every_interface_reaches_the_same_audit(
    library: tuple[AutomationService, Path],
) -> None:
    import anyio
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service, music = library
    kept = _mp3(music / "Main Library" / "Love Shack.mp3", title="Love Shack")
    copy = music / "Main Library" / "Love Shack-Copy(1).mp3"
    shutil.copy2(kept, copy)
    _scan(service, music)
    paths = [str(kept), str(copy)]

    direct = service.audit_duplicate_copies()["items"]
    generic = service.invoke("library.duplicates.audit", {})["items"]
    preview = service.invoke("library.duplicates.remove.preview", {"paths": paths})
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        headers = {"Authorization": "Bearer test-token"}
        http = client.post("/v1/library/duplicates/audit", json={}, headers=headers).json()
        http_preview = client.post(
            "/v1/library/duplicates/remove/preview", json={"paths": paths}, headers=headers
        ).json()
        stale = client.post(
            "/v1/library/duplicates/remove/execute",
            json={"paths": paths, "confirmation_id": "stale"},
            headers=headers,
        )
        missing = client.post(
            "/v1/library/duplicates/remove/execute", json={"paths": paths}, headers=headers
        )
        bad_restore = client.post(
            "/v1/library/duplicates/restore", json={"run_id": "0" * 32}, headers=headers
        )
    server = create_mcp_server(service)

    async def call() -> Any:
        return await server.call_tool("library_duplicates_audit", {})

    mcp = anyio.run(call)
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}

    assert [item["group_id"] for item in direct] == [item["group_id"] for item in generic]
    assert [item["group_id"] for item in http["items"]] == [item["group_id"] for item in direct]
    assert preview["confirmation_id"] == http_preview["confirmation_id"]
    assert stale.status_code == 400 and missing.status_code == 400
    assert bad_restore.status_code == 400
    assert direct[0]["group_id"] in json.dumps(mcp.structured_content or {}, default=str)
    assert catalog["library.duplicates.remove.execute"]["confirmation"] == "preview_id"
    assert catalog["library.duplicates.remove.execute"]["mutates_media"] is True
    assert catalog["library.duplicates.audit"]["mutates_media"] is False
    assert catalog["library.duplicates.restore"]["mutates_media"] is True


def test_copy_patterns_count_every_audited_group_once(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    song = _mp3(music / "Main Library" / "Song.mp3", title="Song")
    second = music / "Device Copies" / "Song.mp3"
    second.parent.mkdir()
    shutil.copyfile(song, second)
    _scan(service, music)

    page = service.audit_duplicate_copies()
    assert [item["pattern"] for item in page["items"]] == ["identical_files"]
    patterns = page["summary"]["patterns"]
    assert sum(entry["groups"] for entry in patterns) == 1
    identical = next(entry for entry in patterns if entry["id"] == "identical_files")
    assert identical["label"] == "Same file twice"
    assert identical["groups"] == 1
    assert identical["removable_groups"] == 1
    assert identical["bytes_freed"] == song.stat().st_size


def test_saved_pattern_pages_keep_full_counts_across_reopen(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    for index, title in enumerate(("First song", "Second song")):
        kept = _mp3(
            music / "Main Library" / (title + ".mp3"),
            title=title,
            frames=380 + 20 * index,
        )
        other = music / "Device Copies" / kept.name
        other.parent.mkdir(exist_ok=True)
        shutil.copyfile(kept, other)
    _scan(service, music)

    assert not service.audit_duplicate_copies(patterns="saved")["compared"]
    page = service.audit_duplicate_copies(patterns="compare", limit=1)
    assert page["compared"] and not page["stale"]
    assert page["summary_scope"] == "library"
    assert page["matching"] == 2
    assert page["count"] == 1 and page["next_offset"] == 1
    first_group = page["items"][0]["group_id"]
    ranking = page["items"][0]["ranking"]
    assert len(ranking["rounds"][0]["steps"]) >= 8
    assert ranking["rounds"][0]["kept"] == page["items"][0]["kept_path"]
    assert {"tie", "decides"} <= {step["state"] for step in ranking["rounds"][0]["steps"]}

    reopened = AutomationService.open(service.paths)
    try:
        saved = reopened.audit_duplicate_copies(
            patterns="saved", pattern="identical_files", limit=1, offset=1
        )
        assert saved["matching"] == 2
        assert saved["items"][0]["group_id"] != first_group
        assert saved["next_offset"] is None
        assert saved["count"] == 1 and not saved["stale"]
        assert saved["summary"] == page["summary"]
        assert not reopened.audit_duplicate_copies(patterns="saved", pattern="bitrate")["items"]
    finally:
        reopened.close()

    service.update_settings({"duplicate_copies_prefer_fitting_folders": False})
    assert service.audit_duplicate_copies(patterns="saved")["stale"]


def test_remembered_pair_blocks_a_transitive_group_and_an_earlier_preview(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    first = _mp3(music / "Main Library" / "Song.mp3", title="Song")
    second = music / "Device Copies" / "Song.mp3"
    third = music / "Other Copies" / "Song.mp3"
    for path in (second, third):
        path.parent.mkdir()
        shutil.copyfile(first, path)
    paths = [first, second, third]
    original = {path: path.read_bytes() for path in paths}
    _scan(service, music)
    assert service.audit_duplicate_copies(patterns="compare")["matching"] == 1
    preview = service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
    assert preview["confirmation_id"]

    marked = service.remember_duplicate_exclusion(paths=[second, first])
    assert marked["created"] is True
    assert marked["bases"] == ["inventory_audio", "inventory_audio"]
    assert service.remember_duplicate_exclusion(paths=[first, second])["created"] is False
    assert service.audit_duplicate_copies(patterns="saved")["stale"]
    assert service.audit_duplicate_copies(patterns="compare")["matching"] == 0
    assert not [item for item in _audit(service) if item["status"] == "copies"]
    with pytest.raises(ValueError, match=r"Nothing to remove|changed since the preview"):
        service.execute_duplicate_copies_removal(
            paths=paths, confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
    assert {path: path.read_bytes() for path in paths} == original

    reopened = AutomationService.open(service.paths)
    try:
        (exclusion,) = reopened.duplicate_exclusions()["exclusions"]
        assert exclusion["id"] == marked["id"]
        assert set(exclusion["paths"]) == {str(first), str(second)}
        assert reopened.forget_duplicate_exclusion(exclusion_id=marked["id"])["forgotten"]
        assert not reopened.forget_duplicate_exclusion(exclusion_id=marked["id"])["forgotten"]
        assert reopened.audit_duplicate_copies(patterns="saved")["stale"]
        assert reopened.audit_duplicate_copies(patterns="compare")["matching"] == 1
        new = reopened.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
        applied = reopened.execute_duplicate_copies_removal(
            paths=paths, confirmation_id=new["confirmation_id"], synchronize_plex=False
        )
        reopened.restore_duplicate_copies(applied["run_id"])
        assert {path: path.read_bytes() for path in paths} == original
    finally:
        reopened.close()


def test_duplicate_exclusion_matches_live_bytes_even_if_path_size_and_time_are_reused(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    first = _mp3(music / "One" / "Song.mp3", title="Song")
    second = music / "Two" / "Song.mp3"
    second.parent.mkdir()
    shutil.copyfile(first, second)
    _scan(service, music)
    _fingerprint(service, [first, second], "same-fingerprint-synthetic")
    service.remember_duplicate_exclusion(paths=[first, second])
    assert not [item for item in _audit(service) if item["status"] == "copies"]

    before = second.stat()
    replacement = bytearray(second.read_bytes())
    replacement[-1] ^= 1
    second.write_bytes(replacement)
    os.utime(second, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert second.stat().st_mtime_ns == before.st_mtime_ns
    assert second.stat().st_size == before.st_size
    assert [item for item in _audit(service) if item["status"] == "copies"]


def test_duplicate_exclusion_follows_a_managed_rename_and_is_idempotent(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    first = _mp3(music / "One" / "Song.mp3", title="Song")
    second = music / "Two" / "Song.mp3"
    second.parent.mkdir()
    shutil.copyfile(first, second)
    _scan(service, music)
    original_id = _record_id(service, first)
    saved = service.remember_duplicate_exclusion(paths=[first, second])

    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{artist}/{title}.mp3"}
    )
    preview = service.preview_filename_rename([first])
    renamed = service.execute_filename_rename([first], confirmation_id=preview["confirmation_id"])
    new_path = Path(renamed["changes"][0]["target"])
    assert not first.exists()
    assert _record_id(service, new_path) == original_id
    assert service.audit_duplicate_copies(patterns="compare")["matching"] == 0
    repeated = service.remember_duplicate_exclusion(paths=[second, new_path])
    assert repeated["id"] == saved["id"] and not repeated["created"]


def test_duplicate_exclusion_falls_back_per_copy_and_does_not_follow_an_external_rename(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    first = _mp3(music / "One" / "Song.mp3", title="Song")
    second = music / "Two" / "Song.mp3"
    second.parent.mkdir()
    shutil.copyfile(first, second)
    _scan(service, music)
    from beatneat.audio import media

    digest = media.media_audio_payload_digest

    def no_audio_proof(path: Path) -> bytes:
        if path == second:
            raise ID3WriteError("This synthetic fixture does not offer an audio digest.")
        return digest(path)

    monkeypatch.setattr(media, "media_audio_payload_digest", no_audio_proof)
    saved = service.remember_duplicate_exclusion(paths=[first, second])
    assert saved["bases"] == ["inventory_audio", "exact_file"]
    assert service.audit_duplicate_copies(patterns="compare")["matching"] == 0
    other = second.with_name("Copy.mp3")
    second.rename(other)
    _scan(service, music)
    assert service.audit_duplicate_copies(patterns="compare")["matching"] == 1
    assert service.duplicate_exclusions()["exclusions"][0]["id"] == saved["id"]


def test_duplicate_exclusion_uses_exact_file_when_no_audio_was_inspected(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    first = _mp3(music / "One" / "Song.mp3", title="Song")
    second = music / "Two" / "Song.mp3"
    second.parent.mkdir()
    shutil.copyfile(first, second)
    _scan(service, music)
    record_id = _record_id(service, second)
    with service.session_factory.begin() as session:
        record = session.get(InventoryRecordModel, record_id)
        assert record is not None
        record.duration_seconds = None
    saved = service.remember_duplicate_exclusion(paths=[first, second])
    assert saved["bases"] == ["inventory_audio", "exact_file"]


def test_cancelled_pattern_compare_leaves_prior_snapshot(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    _scan(service, music)
    assert service.audit_duplicate_copies(patterns="compare")["matching"] == 0

    song = _mp3(music / "Main Library" / "Song.mp3", title="Song")
    other = music / "Device Copies" / "Song.mp3"
    other.parent.mkdir()
    shutil.copyfile(song, other)
    _scan(service, music)

    def cancel(done: int, _total: int | None, _message: str) -> None:
        if done:
            raise RuntimeError("Cancelled comparison")

    with pytest.raises(RuntimeError, match="Cancelled comparison"):
        service.audit_duplicate_copies(patterns="compare", progress=cancel)
    remembered = service.audit_duplicate_copies(patterns="saved")
    assert remembered["compared"] and remembered["stale"]
    assert remembered["matching"] == 0


def test_pattern_pilot_previews_only_the_confirmed_groups(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    removed_paths = []
    for index, title in enumerate(("First pilot song", "Second pilot song")):
        kept = _mp3(
            music / "Main Library" / (title + ".mp3"),
            title=title,
            frames=380 + 20 * index,
        )
        other = music / "Device Copies" / kept.name
        other.parent.mkdir(exist_ok=True)
        shutil.copyfile(kept, other)
        removed_paths.append(other)
    _scan(service, music)
    service.update_settings({"duplicate_copies_pattern_pilot_groups": 1})
    compared = service.audit_duplicate_copies(patterns="compare")

    pilot = service.preview_duplicate_copies_batches(
        pattern="identical_files",
        comparison_id=compared["comparison_id"],
        synchronize_plex=False,
    )
    assert pilot["group_count"] == pilot["pattern_groups"] == 1
    assert pilot["confirmation_id"]
    assert pilot["pattern_pilot"] is True

    all_groups = service.preview_duplicate_copies_batches(
        pattern="identical_files", pilot=False, synchronize_plex=False
    )
    assert all_groups["group_count"] == all_groups["pattern_groups"] == 2
    assert all_groups["confirmation_id"] != pilot["confirmation_id"]

    with pytest.raises(ValueError, match="changed"):
        service.execute_duplicate_copies_batches(
            pilot["batches"],
            confirmation_id=all_groups["confirmation_id"],
            synchronize_plex=False,
        )
    assert all(path.exists() for path in removed_paths)
    result = service.execute_duplicate_copies_batches(
        pilot["batches"],
        confirmation_id=pilot["confirmation_id"],
        synchronize_plex=False,
    )
    assert result["files_removed"] == 1
    assert sum(path.exists() for path in removed_paths) == 1
    restored = service.restore_duplicate_copies(result["batch_run_id"])
    assert restored["restored_count"] == 1
    assert all(path.exists() for path in removed_paths)


def test_one_other_album_group_can_be_previewed_without_changing_policy(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    kept = _mp3(music / "Main Library" / "Song.mp3", title="Song", album="First Album")
    other = _mp3(music / "Device Copies" / "Song.mp3", title="Song", album="Second Album")
    _scan(service, music)
    paths = [kept, other]
    (group,) = service.audit_duplicate_copies()["items"]
    group_id = group["group_id"]
    assert group["pattern"] == "different_albums"
    refused = service.preview_duplicate_copies_removal(
        paths=paths, group_ids=[group_id], synchronize_plex=False
    )
    assert refused["confirmation_id"] is None
    preview = service.preview_duplicate_copies_removal(
        paths=paths, group_ids=[group_id], allow_other_albums=True, synchronize_plex=False
    )
    assert preview["confirmation_id"] and preview["files_removed"] == 1
    with pytest.raises(ValueError):
        service.execute_duplicate_copies_removal(
            paths=paths,
            group_ids=[group_id],
            confirmation_id=preview["confirmation_id"],
            synchronize_plex=False,
        )
    assert other.is_file()
    result = service.execute_duplicate_copies_removal(
        paths=paths,
        group_ids=[group_id],
        confirmation_id=preview["confirmation_id"],
        allow_other_albums=True,
        synchronize_plex=False,
    )
    assert result["files_removed"] == 1 and kept.is_file() and not other.exists()
    assert service._settings().duplicate_copies_album_scope == "same_album"
    assert service.restore_duplicate_copies(result["run_id"])["restored_count"] == 1
    assert other.is_file()
