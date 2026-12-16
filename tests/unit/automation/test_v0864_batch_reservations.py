"""0.8.64: a confirmed removal owns one room in the recovery folder (T1009 findings 4 and 5).

Its check reserves the room once, each copy it keeps is counted against it, and what it did not use
goes back when it ends: a confirmation that no longer matches, a Cancel, an error, a file that made
no copy. A removal inside another (the copies of Auto Deduplicate, of a duplicate removal, of the
unreadable files) takes its share of that room instead of counting the same copy twice. Synthetic
data only; nothing is timed.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0761_duplicate_copies as copies_tests
from tests.unit.automation import test_v08xy_unreadable_operations as unreadable_tests
from tests.unit.automation.test_v0743_folder_art_operations import _club
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded
from tests.unit.automation.test_v0864_preview_reservations import _counted, _reserved

import beatneat.application.recovery_capacity as capacity
from beatneat.application.recovery_reservation import BatchReservation
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository

copies_library = copies_tests.library
unreadable_library = unreadable_tests.library


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    capacity.clear_recovery_usage_cache()
    yield
    capacity.clear_recovery_usage_cache()


def _held(service: AutomationService) -> tuple[int, int]:
    reserved = _reserved(service)
    return sum(files for _o, files, _s in reserved), sum(size for _o, _f, size in reserved)


def _managed(service: AutomationService) -> None:
    service.update_settings({"local_removal_destination": "managed_recovery"})
    _counted(service)


def _library(tmp_path: Path, name: str, count: int) -> tuple[AutomationService, list[Path]]:
    seeded, service = _seeded(tmp_path, name)
    paths = [seeded.source_path]
    for number in range(1, count):
        paths.append(
            _second_track(service, seeded, f"Synthetic {number}.mp3", f"Synthetic {number}")[0]
        )
    _managed(service)
    return service, paths


# ---- the review's probes -------------------------------------------------------------------------


def test_mismatched_library_removal_confirmation_leaves_capacity_available(
    tmp_path: Path,
) -> None:
    seeded, service = _seeded(tmp_path, "review-refused-removal")
    source = seeded.source_path
    with closing(service):
        _counted(service)
        service.update_settings({"local_removal_destination": "managed_recovery"})
        preview = service.preview_library_delete([source])
        assert preview["recovery_capacity"]["allowed"] is True
        reserved_before = _reserved(service)
        with pytest.raises(ValueError, match="confirmation does not match"):
            service.execute_library_delete([source], confirmation_id="stale", rescan_plex=False)
        assert source.is_file()
        assert _reserved(service) == reserved_before


def test_service_auto_deduplicate_reserves_only_the_copies_moved(tmp_path: Path) -> None:
    with closing(duplicates_service(tmp_path, groups=1)) as service:
        preview = service.preview_auto_deduplicate()
        assert preview["plan"]["removal_count"] == 1
        assert _reserved(service) == []
        result = service.execute_auto_deduplicate(confirmation_id=preview["confirmation_id"])
        assert result["removal_count"] == 1
        assert sum(files for _order, files, _size in _reserved(service)) == 1


def duplicates_service(tmp_path: Path, *, groups: int) -> AutomationService:
    """A service on ``groups`` pairs of byte-identical copies, verified (the review's setup)."""

    from datetime import UTC, datetime

    from beatneat.config import AppPaths
    from beatneat.db.identification_repository import IdentificationWorkRepository

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "recovery"),
            "local_removal_destination": "managed_recovery",
        }
    )
    _counted(service)
    with service.session_factory.begin() as session:
        for group in range(groups):
            for folder in ("a", "b"):
                source = tmp_path / folder / f"copy {group}.mp3"
                source.parent.mkdir(exist_ok=True)
                source.write_bytes(b"same synthetic recording %d" % group)
                record = InventoryRepository(session).upsert_discovered_file(
                    path=source,
                    size_bytes=source.stat().st_size,
                    modified_time_ns=source.stat().st_mtime_ns,
                    status="ok",
                )
                IdentificationWorkRepository(session).attach_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_payload=f"synthetic-fingerprint-{group}",
                    duration_seconds=180.0,
                    generated_at=datetime.now(UTC),
                    algorithm_version="2",
                )
    for item in service.list_duplicates()["items"]:
        assert service.verify_duplicates(item["fingerprint_digest"])["hashed_members"] == 2
    return service


# ---- a confirmation that no longer matches -------------------------------------------------------


def test_a_stale_duplicate_confirmation_gives_the_room_back(tmp_path: Path) -> None:
    with closing(duplicates_service(tmp_path, groups=1)) as service:
        (group,) = service.list_duplicates()["items"]
        copy = tmp_path / "b" / "copy 0.mp3"
        with pytest.raises(ValueError, match="confirmation does not match"):
            service.execute_duplicate_recycle(
                group["fingerprint_digest"], copy, confirmation_id="stale"
            )
        assert copy.is_file()
        assert _held(service) == (0, 0)


def test_a_stale_auto_deduplicate_confirmation_gives_the_room_back(tmp_path: Path) -> None:
    with closing(duplicates_service(tmp_path, groups=2)) as service:
        with pytest.raises(ValueError, match="does not match the current plan"):
            service.execute_auto_deduplicate(confirmation_id="stale")
        assert _held(service) == (0, 0)


def test_a_stale_folder_image_confirmation_gives_the_room_back(tmp_path: Path) -> None:
    service, _library_root, folder = _club(tmp_path)
    with closing(service):
        _managed(service)
        with pytest.raises(ValueError, match="does not match"):
            service.execute_folder_art_quarantine([folder], confirmation_id="stale")
        assert _held(service) == (0, 0)


def test_a_stale_unreadable_confirmation_gives_the_room_back(unreadable_library: Any) -> None:
    service, _music, files = unreadable_library
    _managed(service)
    with pytest.raises(ValueError, match="confirmation does not match"):
        service.execute_unreadable_recycle([files["unreadable"]], confirmation_id="stale")
    assert files["unreadable"].is_file()
    assert _held(service) == (0, 0)


# ---- Library removal -----------------------------------------------------------------------------


def test_a_library_removal_keeps_exactly_its_copies(tmp_path: Path) -> None:
    service, paths = _library(tmp_path, "removal-exact", 3)
    with closing(service):
        sizes = sum(path.stat().st_size for path in paths)
        preview = service.preview_library_delete(paths)
        result = service.execute_library_delete(
            paths, confirmation_id=preview["confirmation_id"], rescan_plex=False
        )
        assert result["completed_count"] == 3
        assert _held(service) == (3, sizes)


def test_a_cancelled_library_removal_gives_the_rest_back(tmp_path: Path) -> None:
    service, paths = _library(tmp_path, "removal-cancelled", 3)
    with closing(service):
        first = paths[0].stat().st_size
        asked: list[int] = []

        def cancelled() -> bool:
            asked.append(1)
            return len(asked) > 1

        preview = service.preview_library_delete(paths)
        result = service.execute_library_delete(
            paths,
            confirmation_id=preview["confirmation_id"],
            rescan_plex=False,
            is_cancelled=cancelled,
        )
        assert result["completed_count"] == 1 and result["remaining_count"] == 2
        assert _held(service) == (1, first)


def test_a_file_that_made_no_copy_is_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.duplicate_recycle import RecoverableFileRemovalService

    service, paths = _library(tmp_path, "removal-refused-file", 3)
    with closing(service):
        kept = paths[0].stat().st_size + paths[2].stat().st_size
        remove = RecoverableFileRemovalService.remove

        def refuse_second(self: Any, *, path: Path, **options: Any) -> Any:
            if path == paths[1]:
                raise OSError("synthetic: refused before any copy")
            return remove(self, path=path, **options)

        monkeypatch.setattr(RecoverableFileRemovalService, "remove", refuse_second)
        preview = service.preview_library_delete(paths)
        result = service.execute_library_delete(
            paths, confirmation_id=preview["confirmation_id"], rescan_plex=False
        )
        assert (result["completed_count"], result["failed_count"]) == (2, 1)
        assert _held(service) == (2, kept)


def test_a_companion_is_counted_once(tmp_path: Path) -> None:
    service, paths = _library(tmp_path, "removal-companion", 1)
    with closing(service):
        companion = paths[0].with_suffix(".lrc")
        companion.write_text("[00:01.00]synthetic", encoding="utf-8")
        expected = paths[0].stat().st_size + companion.stat().st_size
        preview = service.preview_library_delete(paths)
        assert len(preview["companions"]) == 1
        result = service.execute_library_delete(
            paths, confirmation_id=preview["confirmation_id"], rescan_plex=False
        )
        assert len(result["companion_completed"]) == 1
        assert _held(service) == (2, expected)


# ---- duplicates ----------------------------------------------------------------------------------


def test_one_duplicate_keeps_exactly_its_copy(tmp_path: Path) -> None:
    with closing(duplicates_service(tmp_path, groups=1)) as service:
        (group,) = service.list_duplicates()["items"]
        copy = tmp_path / "b" / "copy 0.mp3"
        size = copy.stat().st_size
        preview = service.preview_duplicate_recycle(group["fingerprint_digest"], copy)
        service.execute_duplicate_recycle(
            group["fingerprint_digest"], copy, confirmation_id=preview["confirmation_id"]
        )
        assert _held(service) == (1, size)


def test_a_cancelled_auto_deduplicate_gives_the_rest_back(tmp_path: Path) -> None:
    with closing(duplicates_service(tmp_path, groups=3)) as service:
        asked: list[int] = []

        def cancelled() -> bool:
            asked.append(1)
            return len(asked) > 1

        preview = service.preview_auto_deduplicate()
        assert preview["plan"]["removal_count"] == 3
        result = service.execute_auto_deduplicate(
            confirmation_id=preview["confirmation_id"], is_cancelled=cancelled
        )
        assert result["cancelled"] is True and result["removal_count"] == 1
        assert _held(service)[0] == 1


def test_auto_deduplicate_fits_its_limit_exactly_without_counting_the_folder_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closing(duplicates_service(tmp_path, groups=3)) as service:
        service.update_settings(
            {
                "recovery_limit_mode": "file_count",
                "recovery_max_file_count": 3,
                "recovery_usage_check": "walk_when_stale",
            }
        )
        preview = service.preview_auto_deduplicate()
        walks: list[int] = []
        walk = capacity._walk

        def counted(root: Path, cancelled: Any) -> Any:
            walks.append(1)
            return walk(root, cancelled)

        monkeypatch.setattr(capacity, "_walk", counted)
        result = service.execute_auto_deduplicate(confirmation_id=preview["confirmation_id"])
        assert result["removal_count"] == 3
        assert walks == []
        assert _held(service)[0] == 3


def test_an_auto_deduplicate_that_fails_keeps_only_what_it_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closing(duplicates_service(tmp_path, groups=3)) as service:
        preview = service.preview_auto_deduplicate()
        recycle = service._recycle_duplicate
        calls: list[Path] = []

        def second_fails(digest: str, source: Path, *args: Any, **options: Any) -> Any:
            calls.append(source)
            if len(calls) == 2:
                raise ValueError("synthetic: refused before any copy")
            return recycle(digest, source, *args, **options)

        monkeypatch.setattr(service, "_recycle_duplicate", second_fails)
        with pytest.raises(ValueError, match="synthetic"):
            service.execute_auto_deduplicate(confirmation_id=preview["confirmation_id"])
        assert _held(service)[0] == 1


def test_a_duplicate_copies_removal_counts_its_copy_once(
    copies_library: tuple[AutomationService, Path],
) -> None:
    import shutil

    service, music = copies_library
    kept = copies_tests._mp3(music / "Main Library" / "Song.mp3", title="Song")
    copy = music / "Device Copies" / "Song.mp3"
    copy.parent.mkdir()
    shutil.copy2(kept, copy)
    copies_tests._scan(service, music)
    _managed(service)
    size = copy.stat().st_size
    plan = service.preview_duplicate_copies_removal(paths=[kept, copy])
    result = service.execute_duplicate_copies_removal(
        paths=[kept, copy], confirmation_id=plan["confirmation_id"]
    )
    assert result["status"] == "completed" and not copy.exists()
    assert _held(service) == (1, size)


# ---- the unreadable files and folder images ------------------------------------------------------


def test_an_unreadable_removal_counts_its_copy_once(unreadable_library: Any) -> None:
    service, _music, files = unreadable_library
    _managed(service)
    source = files["unreadable"]
    size = source.stat().st_size
    preview = service.preview_unreadable_recycle([source])
    result = service.execute_unreadable_recycle(
        [source], confirmation_id=preview["confirmation_id"]
    )
    assert result["removed_count"] == 1 and not source.exists()
    assert _held(service) == (1, size)


def test_folder_images_keep_exactly_their_copies(tmp_path: Path) -> None:
    service, _library_root, folder = _club(tmp_path)
    with closing(service):
        _managed(service)
        preview = service.preview_folder_art_quarantine([folder])
        sizes = sum(int(member["size_bytes"]) for member in preview["members"])
        result = service.execute_folder_art_quarantine(
            [folder], confirmation_id=preview["confirmation_id"]
        )
        assert result["moved_count"] == 3
        assert _held(service) == (3, sizes)


# ---- the owner itself ----------------------------------------------------------------------------


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "recovery"
    root.mkdir()
    capacity.measure_recovery_usage(root)
    return root


def _entries(root: Path) -> list[tuple[int, int]]:
    with capacity._USAGE_CACHE_LOCK:
        cached = capacity._USAGE_CACHE[capacity.recovery_root_key(root)]
        return [(files, size) for _order, files, size in cached.reservations]


def _reserve(room: BatchReservation, root: Path, files: int, size: int) -> None:
    order = capacity._reserve(root, files, size)
    assert order is not None
    room.holder(root, files, size)(order)


def test_the_owner_gives_back_what_no_copy_used_and_only_once(tmp_path: Path) -> None:
    root = _root(tmp_path)
    with BatchReservation() as room:
        _reserve(room, root, 4, 400)
        room.kept(1, 90)
        room.kept(1, 110)
        assert _entries(root) == [(4, 400)]
    assert _entries(root) == [(2, 200)]
    room.close()
    assert _entries(root) == [(2, 200)]


def test_the_owner_lends_a_share_to_the_check_of_one_copy(tmp_path: Path) -> None:
    root = _root(tmp_path)
    with BatchReservation() as room:
        _reserve(room, root, 3, 300)
        room.lend(1, 100)
        assert _entries(root) == [(2, 200)]
        _reserve(room, root, 1, 100)  # that copy's own check, allowed
        room.kept(1, 100)
    assert sum(files for files, _size in _entries(root)) == 1


def test_copies_beyond_the_reservation_are_counted_and_a_late_check_holds_nothing(
    tmp_path: Path,
) -> None:
    root = _root(tmp_path)
    with BatchReservation() as room:
        _reserve(room, root, 1, 10)
        room.kept(2, 50)
    assert sum(files for files, _size in _entries(root)) == 2
    assert sum(size for _files, size in _entries(root)) == 50
    _reserve(room, root, 5, 500)  # a check that ends after its batch
    assert sum(files for files, _size in _entries(root)) == 2
    with BatchReservation() as nothing:  # a check that reserved nothing (no count yet)
        nothing.kept(3, 30)
    assert sum(files for files, _size in _entries(root)) == 2
