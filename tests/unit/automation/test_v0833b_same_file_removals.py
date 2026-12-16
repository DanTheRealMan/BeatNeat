"""0.8.33 part RB: a duplicate removal never removes another name of the kept copy's file.

The look-alikes' member key is the case-normalized path built from the text (no ``realpath`` of
network paths), so two catalog rows naming one file (a link or a junction and its target, two
hard links, a mapped drive and its network name) are two members. Every removal plan compares
each copy to remove with the copies kept (the device and file index ``os.stat`` gives each name)
at preview, refuses a match with a plain reason, and checks again just before the move. These
tests use a hard link (and a symbolic link where the system allows one) on synthetic files.
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _mp3

from beatneat.application.duplicate_recycle import (
    SAME_FILE_AS_ANOTHER,
    SAME_FILE_AS_KEPT,
    DuplicateRecycleError,
    DuplicateRecycleService,
    same_physical_file,
)
from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.automation.duplicate_copy_operations import SAME_FILE_CODE
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository


def _hard_link(target: Path, name: Path) -> Path:
    try:
        os.link(target, name)
    except OSError as exc:  # pragma: no cover - every supported file system has hard links
        pytest.skip(f"hard links unavailable: {exc}")
    return name


def _fingerprinted(session_factory: SessionFactory, paths: tuple[Path, ...]) -> None:
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for path in paths:
            identity = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="one-recording",
                duration_seconds=180.0,
                generated_at=datetime.now(UTC),
                algorithm_version="2",
            )


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "application"))
    try:
        yield opened
    finally:
        opened.close()


def test_two_names_of_one_file_are_one_physical_file(tmp_path: Path) -> None:
    original = tmp_path / "Love Shack.mp3"
    original.write_bytes(b"same audio")
    copy = tmp_path / "Love Shack (copy).mp3"
    shutil.copy2(original, copy)
    linked = _hard_link(original, tmp_path / "Love Shack - linked.mp3")

    assert same_physical_file(original, linked)
    assert not same_physical_file(original, copy)  # identical bytes, another file
    assert not same_physical_file(original, tmp_path / "missing.mp3")
    symbolic = tmp_path / "Love Shack - symlink.mp3"
    try:
        symbolic.symlink_to(original)
    except OSError:
        return  # symbolic links need a privilege on Windows; the hard link proves the rule
    assert same_physical_file(symbolic, original)


def test_the_recycle_move_refuses_another_name_of_a_group_copy(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = tmp_path / "one.mp3"
    original.write_bytes(b"same audio")
    linked = _hard_link(original, tmp_path / "two.mp3")
    _fingerprinted(service.session_factory, (original, linked))
    digest = DuplicateAnalysisService(service.session_factory).list_groups()[0].fingerprint_digest
    moved: list[str] = []
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash", lambda value: moved.append(value)
    )

    # The preview refuses it with the plain reason...
    with pytest.raises(ValueError, match="same file as another copy"):
        service.preview_duplicate_recycle(digest, linked)
    # ...and the move itself checks again, whatever a preview said.
    with pytest.raises(DuplicateRecycleError, match="same file as another copy"):
        DuplicateRecycleService(service.session_factory).recycle(
            fingerprint_digest=digest, path=linked
        )

    assert moved == []
    assert original.read_bytes() == b"same audio" and linked.exists()


def test_auto_deduplicate_refuses_the_kept_copys_other_name(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    original = tmp_path / "copy-a.mp3"
    original.write_bytes(b"same audio")
    linked = _hard_link(original, tmp_path / "copy-b.mp3")
    other = tmp_path / "copy-c.mp3"
    shutil.copy2(original, other)
    _fingerprinted(service.session_factory, (original, linked, other))
    moved: list[Path] = []

    def trash(value: str) -> None:
        moved.append(Path(value))
        Path(value).unlink()

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", trash)

    preview = service.preview_auto_deduplicate()
    (group,) = preview["plan"]["groups"]
    keep = Path(group["keep_path"])
    refused = {Path(entry["path"]): entry["reason"] for entry in group["refused"]}
    for path in group["remove_paths"]:
        assert not same_physical_file(path, keep)
        assert not any(same_physical_file(path, alias) for alias in refused)
    if keep == other:
        assert refused == {original: SAME_FILE_AS_ANOTHER, linked: SAME_FILE_AS_ANOTHER}
    else:
        assert set(refused.values()) == {SAME_FILE_AS_KEPT}
        assert set(refused) == {original, linked} - {keep}
    assert all("another name for it" in entry["message"] for entry in group["refused"])

    result = service.execute_auto_deduplicate(confirmation_id=str(preview["confirmation_id"]))

    assert result["completed"] is True
    assert keep.exists()
    assert original.read_bytes() == b"same audio"  # the hard-linked file was never moved
    assert all(not same_physical_file(path, keep) for path in moved if path.exists())


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    opened.update_settings({"backup_directory": str(tmp_path / "backups")})
    opened.add_root(music)
    try:
        yield opened, music
    finally:
        opened.close()


def test_explicit_fingerprint_recycle_previews_and_undoes_its_retained_playlist_copy(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    kept = _mp3(music / "Aleph.mp3", title="Song")
    source = music / "Zoe.mp3"
    shutil.copy2(kept, source)
    original = b"#EXTM3U\r\nAleph.mp3\r\nZoe.mp3\r\n"
    playlist = music / "Local.m3u8"
    playlist.write_bytes(original)
    _fingerprinted(service.session_factory, (kept, source))
    digest = DuplicateAnalysisService(service.session_factory).list_groups()[0].fingerprint_digest
    service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: False
    )
    with pytest.raises(ValueError, match="affect local playlists"):
        service.preview_auto_deduplicate()
    args = {"fingerprint_digest": digest, "path": str(source)}
    first = service.invoke("duplicates.recycle.preview", args)
    assert first["playlist_choice_required"] and first["confirmation_id"] is None
    args["playlist_removal_choice"] = "use_recovery"
    plan = service.invoke("duplicates.recycle.preview", args)
    assert plan["plan"]["destination"] == "managed_recovery"
    assert plan["playlist_edits"][0]["entries"] == [
        {"line": 3, "before": "Zoe.mp3", "after": "Aleph.mp3"}
    ]
    result = service.invoke(
        "duplicates.recycle.execute", {**args, "confirmation_id": plan["confirmation_id"]}
    )
    assert not source.exists() and kept.is_file()
    assert playlist.read_bytes() == b"#EXTM3U\r\nAleph.mp3\r\nAleph.mp3\r\n"
    service.restore_duplicate(result["operation_id"])
    assert source.read_bytes() == kept.read_bytes() and playlist.read_bytes() == original


def test_a_copies_removal_refuses_the_kept_copys_other_name_at_preview(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    folder = music / "B-52s" / "Cosmic Thing"
    kept = _mp3(folder / "Love Shack.mp3", title="Love Shack")
    linked = _hard_link(kept, folder / "Love Shack-Copy(1).mp3")
    service.scan(roots=[music])

    plan = service.preview_duplicate_copies_removal(paths=[kept, linked])

    assert plan["group_count"] == 0 and plan["confirmation_id"] is None
    (refused,) = plan["refused"]
    assert [item["code"] for item in refused["refused"]] == [SAME_FILE_CODE]
    assert "same file as the kept copy (another name for it" in refused["refused"][0]["message"]
    assert refused["refusal_detail"]["same_file"]
    assert plan["refused_by_reason"].get(SAME_FILE_CODE) == 1
    assert kept.exists() and linked.exists()


def test_a_copies_removal_checks_again_just_before_the_move(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    folder = music / "B-52s" / "Cosmic Thing"
    kept = _mp3(folder / "Love Shack.mp3", title="Love Shack")
    copy = folder / "Love Shack-Copy(1).mp3"
    shutil.copy2(kept, copy)
    service.scan(roots=[music])
    operations = service._duplicate_copies()
    planned = operations._plan(paths=[kept, copy], group_ids=None, synchronize_plex=False)
    (group,) = planned["removable"]
    assert [member.row.path for member in group.item.removed] == [str(copy)]

    # Between the preview and the move the copy became another name of the kept file.
    stamp = os.stat(copy)
    copy.unlink()
    _hard_link(kept, copy)
    os.utime(copy, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    result = operations._remove(
        [(group, member) for member in group.item.removed],
        run_id=uuid.uuid4().hex,
        destinations=planned["authority"]["removal_destinations"],
        backup_root=planned["backup_root"],
        progress=None,
    )

    assert result["completed"] == []
    assert [entry["reason"] for entry in result["failed"]] == [SAME_FILE_CODE]
    assert kept.exists() and copy.exists()
