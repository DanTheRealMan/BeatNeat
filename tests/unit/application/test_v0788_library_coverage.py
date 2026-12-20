"""0.7.88 part A: the library coverage audit and the rescan after a scan-rule change.

Example: 21,107 of 166,881 supported files on M:\\Music were never in the Library
(FLAC, WMA and APE arrived in 0.7.41 and no scan of the whole roots ran afterwards). The audit
walks the roots by the scan's own rules and lists what is missing; every completed scan records
the rules it walked by, so a rule change marks the roots as needing a rescan.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.library_coverage import (
    ScanRules,
    audit_library_coverage,
    canonical_roots,
    current_scan_rules,
    record_completed_scan,
    rescan_status,
)
from beatneat.application.scan_service import ScanService
from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.media import inspect_media
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.library_coverage_repository import LibraryCoverageRepository
from beatneat.db.models import InventoryRecordModel, ScanJobModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.scope import OperationScope, ScanRoot


def _file(path: Path, size: int = 64) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


@pytest.fixture
def factory(tmp_path: Path) -> Callable[[], Any]:
    return create_session_factory(create_database(tmp_path / "library.sqlite3"))


def _scan(factory: Callable[[], Any], scope: OperationScope) -> None:
    ScanService(factory, inspector=inspect_media, batch_size=50).scan(scope)


def _music(tmp_path: Path) -> Path:
    music = tmp_path / "Music"
    _file(music / "Main Library" / "Cracker" / "Kerosene Hat" / "01 Low.mp3")
    _file(music / "Main Library" / "Cracker" / "Kerosene Hat" / "02 Movie Star.mp3")
    return music


_LEGACY_RULES = ScanRules((".ape", ".flac", ".m4a", ".mp2", ".mp3", ".mp4", ".ogg", ".wma"), 2)


def test_the_rules_signature_follows_the_supported_formats() -> None:
    rules = current_scan_rules()
    assert rules.suffixes == tuple(sorted(SUPPORTED_MEDIA_SUFFIXES))
    # The new recorded rule signature must differ from the pre-0.7.88 history rule.
    legacy = _LEGACY_RULES
    assert ".opus" in rules.suffixes
    assert rules.known_since is None and rules.signature != legacy.signature
    assert legacy.known_since is not None and legacy.known_since[0] == "0.7.41"
    older = ScanRules((".mp3",), rules.discovery_version)
    assert older.signature != rules.signature and older.known_since is None
    assert ScanRules(rules.suffixes, rules.discovery_version + 1).known_since is None


def test_canonical_roots_drop_roots_inside_recursive_roots(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    roots = canonical_roots(
        [
            ScanRoot(music / "Main Library" / "Cracker"),
            ScanRoot(music),
            ScanRoot(music, recursive=False),
            ScanRoot(tmp_path / "Other", recursive=False),
            ScanRoot(tmp_path / "Other" / "Inside"),
        ]
    )
    assert [(root.path, root.recursive) for root in roots] == [
        (music, True),
        (tmp_path / "Other", False),
        (tmp_path / "Other" / "Inside", True),
    ]


def test_the_audit_lists_missing_files_by_folder_and_extension(
    tmp_path: Path, factory: Callable[[], Any]
) -> None:
    music = _music(tmp_path)
    _scan(factory, OperationScope(roots=(ScanRoot(music),)))
    # Files a 0.7.40 scan could not see: FLAC copies beside the inventoried MP3s, bootlegs.
    flac = [
        _file(music / "Main Library" / "Cracker" / "Kerosene Hat" / "01 Low.flac"),
        _file(music / "Main Library" / "Cracker" / "Kerosene Hat" / "02 Movie Star.flac"),
    ]
    _file(music / "DMB" / "2021-07-23" / "d1t01.flac")
    _file(music / "DMB" / "2021-07-23" / "d1t02.wma")
    _file(music / "Grateful Dead" / "Dick's Picks 1" / "01.ape")
    # Not library files: hidden folders, staging copies, other extensions.
    _file(music / ".hidden" / "skip.flac")
    _file(music / "Main Library" / ".01 Low.0123456789abcdef.stage.mp3")
    _file(music / "Main Library" / "cover.jpg")
    progress: list[str] = []

    result = audit_library_coverage(
        factory, None, progress=lambda _d, _t, text: progress.append(text)
    )

    assert result["read_only"] and result["complete"] and result["status"] == "completed"
    assert result["roots"] == [{"path": str(music), "recursive": True}]
    assert result["supported_files"] == 7
    missing = result["missing"]
    assert missing["count"] == result["missing_count"] == 5
    assert missing["by_extension"] == {".flac": 3, ".ape": 1, ".wma": 1}
    # Most missing first (ties by path): the two FLAC copies and the two DMB files.
    assert {"folder": str(flac[0].parent), "count": 2} in missing["folders"][:2]
    assert missing["folders"][2]["count"] == 1
    assert missing["folder_count"] == 3
    assert str(flac[0]) in missing["samples"]
    assert result["gone"]["count"] == 0
    (step,) = result["next_steps"]
    assert step["operation"] == "library.scan"
    assert step["arguments"]["recursive"] is False
    assert sorted(step["arguments"]["roots"]) == sorted(result["scan_folders"])
    assert len(result["scan_folders"]) == 3
    assert "5 never in the Library" in result["summary"]
    assert "3 .flac" in result["summary"]

    # The proposed scan closes the gap.
    _scan(
        factory,
        OperationScope(
            roots=tuple(
                ScanRoot(Path(folder), recursive=False) for folder in result["scan_folders"]
            )
        ),
    )
    after = audit_library_coverage(factory, [ScanRoot(music)])
    assert after["missing_count"] == 0 and after["next_steps"] == []


def test_the_audit_reports_gone_rows_and_files_marked_unavailable(
    tmp_path: Path, factory: Callable[[], Any]
) -> None:
    music = _music(tmp_path)
    extra = _file(music / "Unfiled" / "Back.mp3")
    gone_folder_file = _file(music / "Old" / "Gone.mp3")
    _scan(factory, OperationScope(roots=(ScanRoot(music),)))
    extra.unlink()
    for item in (gone_folder_file, gone_folder_file.parent):
        item.unlink() if item.is_file() else item.rmdir()
    returned = music / "Main Library" / "Cracker" / "Kerosene Hat" / "01 Low.mp3"
    with factory() as session:
        model = (
            session.query(InventoryRecordModel)
            .filter_by(normalized_path=normalize_path(returned))
            .one()
        )
        model.status = "unavailable"
        session.commit()

    result = audit_library_coverage(factory, [ScanRoot(music)])

    assert result["marked_unavailable"]["count"] == 1
    assert result["marked_unavailable"]["samples"] == [str(returned)]
    gone = result["gone"]
    assert gone["count"] == 2
    assert set(gone["samples"]) == {str(extra), str(gone_folder_file)}
    assert result["missing_count"] == 1
    assert str(extra.parent) in result["scan_folders"]


def test_an_offline_root_proves_nothing_gone(tmp_path: Path, factory: Callable[[], Any]) -> None:
    music = _music(tmp_path)
    _scan(factory, OperationScope(roots=(ScanRoot(music),)))
    offline = tmp_path / "Offline"
    result = audit_library_coverage(factory, [ScanRoot(music), ScanRoot(offline)])
    assert result["unavailable_roots"] == [str(offline)]
    assert result["gone"]["count"] == 0


def test_the_audit_stops_when_cancelled_and_at_its_bound(
    tmp_path: Path, factory: Callable[[], Any]
) -> None:
    music = _music(tmp_path)
    for index in range(30):
        _file(music / f"Folder {index:02d}" / "a.flac")
    _scan(factory, OperationScope(roots=(ScanRoot(music / "Main Library"),)))
    calls = {"n": 0}

    def cancelled() -> bool:
        calls["n"] += 1
        return calls["n"] > 3

    stopped = audit_library_coverage(factory, [ScanRoot(music)], is_cancelled=cancelled)
    assert stopped["status"] == "cancelled" and not stopped["complete"]
    assert "Stopped (cancelled)" in stopped["summary"]
    bounded = audit_library_coverage(factory, [ScanRoot(music)], max_entries=10)
    assert bounded["status"] == "bound" and bounded["entries_listed"] == 10
    # A stopped walk proves nothing gone.
    assert bounded["gone"]["count"] == 0


def test_many_folders_suggest_the_whole_roots(tmp_path: Path, factory: Callable[[], Any]) -> None:
    music = tmp_path / "Music"
    for index in range(205):
        _file(music / f"Album {index:03d}" / "01.flac")
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
        session.commit()
    result = audit_library_coverage(factory, None, folder_limit=10, sample_limit=5)
    assert result["missing_count"] == 205
    assert result["missing"]["folders_truncated"] and len(result["missing"]["folders"]) == 10
    assert len(result["missing"]["samples"]) == 5
    (step,) = result["next_steps"]
    assert step["arguments"] == {"roots": [str(music)], "recursive": True}
    assert "205 folders" in step["note"]


def test_the_audit_needs_roots(factory: Callable[[], Any]) -> None:
    with pytest.raises(ValueError, match="No library roots"):
        audit_library_coverage(factory, None)
    with pytest.raises(ValueError, match="sample_limit"):
        audit_library_coverage(factory, [ScanRoot(Path("."))], sample_limit=0)


# -- the rescan status ---------------------------------------------------------------------


def _status(factory: Callable[[], Any], **options: Any) -> dict[str, Any]:
    with factory() as session:
        return rescan_status(session, **options)


def test_a_completed_whole_scan_records_its_rules(
    tmp_path: Path, factory: Callable[[], Any]
) -> None:
    music = _music(tmp_path)
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
        session.commit()
    before = _status(factory)
    assert before["needed"] and before["roots_to_scan"] == [{"path": str(music), "recursive": True}]
    assert before["next_steps"] == [
        {"operation": "library.scan", "arguments": {"roots": [str(music)], "recursive": True}}
    ]
    assert "scan their folders" in before["message"]

    _scan(factory, OperationScope(roots=(ScanRoot(music),)))

    with factory() as session:
        (entry,) = LibraryCoverageRepository(session).load().values()
    assert entry.rules_signature == current_scan_rules().signature and entry.recursive
    after = _status(factory)
    assert not after["needed"] and after["roots"][0]["basis"] == "recorded"
    # The same history under rules a later release changed: the roots need a rescan again.
    changed = ScanRules((*current_scan_rules().suffixes, ".tta"), 2)
    with factory() as session:
        stale = rescan_status(session, rules=changed)
    assert stale["needed"]
    assert "other scan rules" in stale["roots"][0]["reason"]


def test_a_subfolder_scan_does_not_cover_its_root_but_a_cancelled_scan_records_nothing(
    tmp_path: Path, factory: Callable[[], Any]
) -> None:
    music = _music(tmp_path)
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
        session.commit()
    _scan(factory, OperationScope(roots=(ScanRoot(music / "Main Library"),)))
    status = _status(factory)
    # The scanned subfolder became a saved root inside the recursive root: the root is what counts.
    assert [item["path"] for item in status["roots"]] == [str(music)]
    assert status["needed"]

    class Cancelled:
        def is_cancelled(self) -> bool:
            return True

    ScanService(factory, inspector=inspect_media, batch_size=50).scan(
        OperationScope(roots=(ScanRoot(music),)), cancellation_token=Cancelled()
    )
    assert _status(factory)["needed"]


def test_scans_of_releases_before_the_record_count_since_the_rules_arrived(
    tmp_path: Path, factory: Callable[[], Any]
) -> None:
    music = _music(tmp_path)
    legacy = _LEGACY_RULES
    since = legacy.known_since
    assert since is not None
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
        snapshot = f'{{"roots":[{{"path":{str(music)!r},"recursive":true}}],"selected_files":[]}}'
        snapshot = snapshot.replace("'", '"').replace("\\", "\\\\")
        for job_id, created in (
            ("old", since[1] - timedelta(days=1)),
            ("new", since[1] + timedelta(days=20)),
        ):
            session.add(
                ScanJobModel(
                    id=job_id,
                    scope_snapshot=snapshot,
                    status="completed",
                    files_seen=2,
                    files_completed=2,
                    error_count=0,
                    created_at=created,
                    updated_at=created,
                    finished_at=created,
                )
            )
        session.commit()
    assert _status(factory)["needed"]
    status = _status(factory, rules=legacy)
    assert not status["needed"]
    assert status["roots"][0]["basis"] == "scan_history"
    with factory() as session:
        session.query(ScanJobModel).filter_by(id="new").delete()
        session.commit()
    assert _status(factory, rules=legacy)["needed"]


def test_the_coverage_check_is_due_after_its_days(
    tmp_path: Path, factory: Callable[[], Any]
) -> None:
    music = _music(tmp_path)
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
        record_completed_scan(
            session,
            OperationScope(roots=(ScanRoot(music),)),
            job_id=None,
            completed_at=datetime.now(UTC) - timedelta(days=40),
        )
        session.commit()
    off = _status(factory)
    assert not off["needed"] and off["coverage_check"]["due"] is False
    assert off["coverage_check"]["message"] == "Off."
    due = _status(factory, coverage_check_days=30)
    assert (
        due["coverage_check"]["due"]
        and "Library coverage check" in due["coverage_check"]["message"]
    )
    assert not _status(factory, coverage_check_days=60)["coverage_check"]["due"]


def test_no_roots_need_nothing(factory: Callable[[], Any]) -> None:
    status = _status(factory, policy="automatic", coverage_check_days=7)
    assert not status["needed"] and status["roots"] == []
    assert not status["coverage_check"]["due"]


def test_the_recorded_document_tolerates_damage(tmp_path: Path, factory: Callable[[], Any]) -> None:
    from beatneat.db.models import AppSettingModel

    with factory() as session:
        session.add(
            AppSettingModel(
                key="library-scan-coverage-v1", value="{not json", updated_at=datetime.now(UTC)
            )
        )
        session.commit()
    with factory() as session:
        assert LibraryCoverageRepository(session).load() == {}
        record_completed_scan(session, OperationScope(roots=(ScanRoot(tmp_path),)), job_id="j")
        session.commit()
    with factory() as session:
        (entry,) = LibraryCoverageRepository(session).load().values()
    assert entry.normalized_path == os.path.normcase(os.path.abspath(tmp_path))
