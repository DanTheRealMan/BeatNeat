"""A synthetic Linux mount namespace, including on a Windows test host."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace as Row

import pytest

from beatneat.application import move_without_copy as moves
from beatneat.application import program_activity, scan_service, sound_estimate, stale_inventory
from beatneat.application import volume_reachability as volumes
from beatneat.application.filename_rename import (
    FilenameRenameMember,
    FilenameRenamePlan,
    FilenameRenamePreview,
)
from beatneat.automation import batched_operations as batches
from beatneat.automation import plex_playlist_tag_reads as tags
from beatneat.automation import tranche_operations as tranches
from beatneat.automation import whole_rename
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.scope import OperationScope
from beatneat.filesystem import file_identity

_ROOT = b"1 0 8:1 / / rw - ext4 /dev/root rw\n"
_DISK = b"2 1 8:2 / /songs rw - xfs /dev/disk rw\n"
_SONGS = [Path("/songs", f"{index}.mp3") for index in range(1000)]


@dataclass
class Drives:
    mounted: bool = True
    reads: int = 0
    disk: bytes = _DISK

    def read(self) -> bytes:
        self.reads += 1
        return _ROOT + (self.disk if self.mounted else b"")


@pytest.fixture
def drives(monkeypatch: pytest.MonkeyPatch) -> Drives:
    drives = Drives()
    monkeypatch.setattr(volumes, "_PLATFORM", "linux")
    monkeypatch.setattr(volumes, "_read_linux_mountinfo", drives.read)
    # Give the actual parser and mount walker POSIX spelling on both test hosts.
    resolve = volumes._volume_root
    monkeypatch.setattr(
        volumes, "_volume_root", lambda path, table: resolve(Path(path).as_posix(), table)
    )
    return drives


def test_room_groups_a_thousand_folders_once_and_checks_again_before_writing(drives) -> None:
    places = [(path.with_suffix(""), 1) for path in _SONGS]
    places.append((Path("/copies"), 1))

    def free(_folder):
        return 1000

    assert sound_estimate.no_room_now(places, free) is None
    assert drives.reads == 1
    drives.mounted = False
    assert sound_estimate.no_room_now(places, free) is not None
    drives.mounted = True
    assert sound_estimate.no_room_now(places, free) is None
    assert drives.reads == 3


def test_estimate_uses_one_table_for_replacement_and_warning(drives) -> None:
    assert sound_estimate.no_room(
        30, replaced_bytes=10, target=_SONGS[0], recovery=Path("/copies"), free=5
    )
    assert drives.reads == 1


def test_finder_reads_only_when_a_path_needs_it(drives) -> None:
    root_of = volumes.volume_root_finder()
    assert drives.reads == 0
    drives.mounted = False
    assert root_of(_SONGS[0]) == Path("/")
    assert root_of(_SONGS[1]) == Path("/")
    assert drives.reads == 1


def test_recheck_shares_the_table_across_both_kinds_of_failure(drives, monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(stale_inventory, "volume_answers_cached", lambda root: asked.append(root))
    rows = [
        Row(path=path, status="error", error_message="[WinError 1231] Network unreachable")
        if index % 2
        else Row(
            path=path,
            audio_integrity_state="fail",
            audio_integrity_findings=[{"severity": "fail", "code": "read_failed"}],
        )
        for index, path in enumerate(_SONGS)
    ]
    assert not stale_inventory.recheck_unreachable_reads(None, rows).changed
    assert asked == [Path("/songs")] * 1000
    assert drives.reads == 1


def test_activity_takes_one_table_per_read_and_sees_a_returning_drive(drives, monkeypatch) -> None:
    now = datetime.now(UTC)
    rows = [
        program_activity.ProgramChange(
            "playlist_file", str(i), "done", now, now, recovery_copy=(path, 5)
        )
        for i, path in enumerate(_SONGS)
    ]
    asked = []
    monkeypatch.setattr(program_activity, "_journal_changes", lambda *_: rows)
    monkeypatch.setattr(program_activity, "recovery_copy_facts", lambda *_: object())
    monkeypatch.setattr(
        volumes, "volume_answers", lambda root, **_: asked.append(root) or root == Path("/songs")
    )
    drives.mounted = False
    assert all(
        row.copy_unavailable for row in program_activity.read_program_changes(None, limit=1000)
    )
    drives.mounted = True
    assert all(row.undoable for row in program_activity.read_program_changes(None, limit=1000))
    assert asked == [Path("/"), Path("/songs")]
    assert drives.reads == 2


def test_scan_inspection_errors_share_a_table(drives, monkeypatch, tmp_path) -> None:
    factory = create_session_factory(create_database(tmp_path / "scan.sqlite3"))
    service = scan_service.ScanService(factory, inspector=lambda _: None)
    asked = []
    monkeypatch.setattr(scan_service, "volume_answers_cached", lambda root: asked.append(root))
    info = Row(st_size=10, st_mtime_ns=10)
    entries = [
        scan_service._Prepared(
            path, info, None, False, lambda: {"status": "error", "error_message": "bad frame"}
        )
        for path in _SONGS
    ]
    monkeypatch.setattr(service, "_prepared", lambda *args, **kwargs: iter(entries))
    result = service.scan(OperationScope(roots=(), selected_files=(tmp_path / "sample.mp3",)))
    assert result.errors == 1000
    assert asked == [Path("/songs")] * 1000
    assert drives.reads == 1


def test_missing_playlist_tags_group_fallback_drives_once_per_check(drives, monkeypatch) -> None:
    monkeypatch.setattr(tags, "volume_answers_cached", lambda root: False)
    paths = [path.as_posix() for path in _SONGS]
    assert tags._away(paths, []) == [str(Path("/songs"))]
    assert drives.reads == 1
    drives.mounted = False
    assert tags._away(paths, []) == [str(Path("/"))]
    assert drives.reads == 2


def test_no_table_needed_for_songs_under_saved_folders(drives, monkeypatch) -> None:
    monkeypatch.setattr(tags, "volume_answers_cached", lambda root: True)
    assert tags._away(list(map(str, _SONGS)), [Path("/songs")]) == []
    assert drives.reads == 0


def test_full_auto_refusals_share_only_within_preview_or_execution(
    drives, monkeypatch, tmp_path
) -> None:
    settings = UserSettings(full_auto_batch_size=100)
    paths = [tmp_path / path.name for path in _SONGS]
    recorded = []
    asked = []

    def refuse(group, **kwargs):
        refusals = [{"path": str(path), "outcome": "write_refused"} for path in group]
        return {"confirmation_id": group[0].stem, "write_refusals": refusals, "items": refusals}

    def execute(group, **kwargs):
        drives.mounted = False
        return refuse(group)

    service = Row(
        session_factory=None,
        _settings=lambda: settings,
        _recovery_forecast=lambda _: None,
        preview_full_auto=refuse,
        execute_full_auto=execute,
    )
    operations = batches.BatchedOperations(service)
    monkeypatch.setattr(
        operations,
        "_inventory",
        lambda group: {
            normalize_path(path): {"path": str(path), "size_bytes": 1, "modified_time_ns": 1}
            for path in group
        },
    )
    monkeypatch.setattr(operations.memory, "record", lambda _, rows, **kw: recorded.extend(rows))
    monkeypatch.setattr(batches, "FullAutoRecordingNotice", lambda *_: Row(finish=lambda: None))
    monkeypatch.setattr(
        batches, "volume_answers_cached", lambda root: asked.append(root) or drives.mounted
    )
    # Translate the synthetic absolute inventory paths to the test namespace.
    resolve = volumes._volume_root
    monkeypatch.setattr(
        volumes, "_volume_root", lambda path, table: resolve("/songs/" + Path(path).name, table)
    )
    plan = operations.preview_full_auto(paths, retry_refused=True)
    assert len(recorded) == 1000
    assert asked == [Path("/songs")] * 1000
    preview_reads = drives.reads
    recorded.clear()
    asked.clear()
    result = operations.execute_full_auto(plan["batches"], confirmation_id=plan["confirmation_id"])
    assert result["count"] == 1000 and not recorded
    assert asked == [Path("/")] * 1000
    assert (preview_reads, drives.reads - preview_reads) == (1, 1)


def test_tranche_checks_the_result_then_gets_new_roots_for_an_outage(drives, monkeypatch) -> None:
    items = [
        Row(index=i, current_path=path, decision_document={}, detail={"storage_rechecks": 1})
        for i, path in enumerate(_SONGS)
    ]
    paths = list(map(str, _SONGS))
    service = Row(
        preview_full_auto_batches=lambda *a, **kw: {
            "batches": [{"paths": paths}],
            "confirmation_id": "plan",
        },
        execute_full_auto_batches=lambda *a, **kw: {
            "items": [{"path": path, "outcome": "source_recovery_required"} for path in paths]
        },
    )
    job = tranches.TrancheOperations(service)
    context = tranches._Context("job", {}, False, False, None, None)
    monkeypatch.setattr(job, "_current", lambda item: item.current_path)
    monkeypatch.setattr(job, "_update_item", lambda *args, **kwargs: None)
    monkeypatch.setattr(job, "_deferral", lambda *_: None)
    monkeypatch.setattr(job, "_store_written", lambda *_: "checked")
    monkeypatch.setattr(job, "_recovery_root", lambda: None)
    asked = []
    monkeypatch.setattr(tranches, "volume_answers_cached", lambda root: asked.append(root) or True)
    assert job._write_planned(context, items, phase="rest") == {"checked": 1000}
    assert asked == [Path("/songs")] * 1000
    assert drives.reads == 1

    def away(root):
        drives.mounted = False
        return False

    def wait(roots, **kwargs):
        assert roots == [Path("/")]
        return volumes.OutageWait(list(map(str, roots)), unreachable=list(map(str, roots)))

    monkeypatch.setattr(tranches, "volume_answers_cached", away)
    monkeypatch.setattr(tranches, "wait_for_volumes", wait)
    monkeypatch.setattr(job, "_outage_wait_seconds", lambda: 0)
    with pytest.raises(tranches._Stop, match=tranches.SOURCE_UNREACHABLE):
        job._write_planned(context, items[:1], phase="rest")
    assert drives.reads == 3


def test_rename_preview_shares_mounts_across_albums_but_a_move_looks_again(
    drives, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(file_identity, "sys", Row(platform="linux"))
    monkeypatch.setattr(file_identity, "os", Row(path=Row(abspath=Path.as_posix)))
    settings = UserSettings()
    job = whole_rename.WholeRename(Row(session_factory=None, _settings=lambda: settings))
    albums = []
    for start in range(0, 1000, 100):
        members = tuple(
            FilenameRenameMember(Row(path=path, size_bytes=1), path.with_suffix(".new"), tmp_path)
            for path in _SONGS[start : start + 100]
        )
        plan = FilenameRenamePlan("plan", "", False, tmp_path, members)
        preview = FilenameRenamePreview(plan, len(members), 0, ())
        albums.append(whole_rename.LibraryAlbum(str(start), (), "move", "", preview, str(start)))
    seen = []

    def capture(preview, *args, **kwargs):
        for member in preview.plan.members:
            seen.append(file_identity._linux_mount(member.source.path))
        if len(seen) == 1000:
            # Interrupt during capture to check that even this exit releases the table.
            raise whole_rename._Stop
        return None, ""

    monkeypatch.setattr(whole_rename.rename_route, "capture", capture)
    controls = Row(should_stop=lambda: False, position_progress=lambda *_: None, run_id="run")
    with pytest.raises(whole_rename._Stop):
        job.seal(albums, controls, {})
    assert seen == [("/songs", "xfs", False)] * 1000
    preview_reads = drives.reads
    drives.mounted = False
    assert file_identity._linux_mount(_SONGS[0]) == ("/", "ext4", False)
    drives.mounted = True
    assert file_identity._linux_mount(_SONGS[0]) == ("/songs", "xfs", False)
    assert (preview_reads, drives.reads) == (1, 3)


def test_move_refuses_a_share_that_replaces_a_local_disk_at_the_same_name(
    drives, monkeypatch, tmp_path
) -> None:
    # A drive can change after the table was read but before the preview saw the inode.
    # Keep even the same device and file numbers to isolate this case.
    info = tmp_path / "sample.mp3"
    info.write_bytes(b"sample")
    observed = info.stat()
    monkeypatch.setattr(file_identity, "sys", Row(platform="linux"))
    monkeypatch.setattr(file_identity, "os", Row(path=Row(abspath=Path.as_posix)))
    before = file_identity._posix_facts(observed, _SONGS[0])
    approved = moves._identity(before, "")
    assert moves._identity_differs(before, approved) is None
    drives.disk = _DISK.replace(b"xfs", b"nfs")
    now = file_identity._posix_facts(observed, _SONGS[0])
    assert now.volume.remote
    assert moves._identity_differs(now, approved) is not None
